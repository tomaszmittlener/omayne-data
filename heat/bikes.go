package main

// What kind of bicycle: by the roads of OpenStreetMap under the whole ride, its speed, and the words of its author.

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"io"
	"math/bits"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"sync"
)

const (
	untyped = iota
	road
	gravel
	mtb
)

var Kinds = []string{"untyped", "road", "gravel", "mtb"}

// ---- words

var kindWords = []*regexp.Regexp{
	road:   regexp.MustCompile(`rennrad|road ?-?bik|racing ?-?bike|race ?-?fiets|v[ée]lo de route|bici da corsa|\bszos`),
	gravel: regexp.MustCompile(`gravel|cyclo-?cross|crossrad|querfeldein`),
	mtb:    regexp.MustCompile(`\bmtb|mountain ?-?bik|\bvtt\b|горн\S+ вело`),
}

func kindTold(text string) int {
	text, found := strings.ToLower(text), untyped
	for k, r := range kindWords {
		if r != nil && r.MatchString(text) {
			if found != untyped {
				return untyped
			}
			found = k
		}
	}
	return found
}

// ---- rides wait on the disk until the roads are there: what the author said, then lines with a mode and points

type ride struct {
	told  int
	lines []line
}

type rideFile struct {
	mu sync.Mutex
	w  *bufio.Writer
}

func (f *rideFile) put(r ride) {
	b := binary.AppendUvarint([]byte{byte(r.told)}, uint64(len(r.lines)))
	for _, l := range r.lines {
		b = binary.AppendUvarint(append(b, byte(l.mode)), uint64(len(l.points)))
		var a, o, t int64
		for _, p := range l.points {
			x, y := int64(p.lat*1e7+1e10)-1e10, int64(p.lon*1e7+1e10)-1e10
			b = binary.AppendVarint(binary.AppendVarint(binary.AppendVarint(b, x-a), y-o), p.t-t)
			a, o, t = x, y, p.t
		}
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	must(f.w.Write(b))
}

func rides(path string, each func(ride)) {
	f := must(os.Open(path))
	defer f.Close()
	in, next, wait := bufio.NewReaderSize(f, 1<<20), make(chan ride, 64), sync.WaitGroup{}
	for range runtime.NumCPU() {
		wait.Go(func() {
			for r := range next {
				each(r)
			}
		})
	}
	u := func() uint64 { return must(binary.ReadUvarint(in)) }
	i := func() int64 { return must(binary.ReadVarint(in)) }
	for {
		told, err := in.ReadByte()
		if err == io.EOF {
			break
		}
		ok(err)
		r := ride{told: int(told)}
		for range u() {
			l := line{mode: int(must(in.ReadByte())), points: make([]point, u())}
			var a, o, t int64
			for j := range l.points {
				a, o, t = a+i(), o+i(), t+i()
				l.points[j] = point{(float64(a) + .5) / 1e7, (float64(o) + .5) / 1e7, t}
			}
			r.lines = append(r.lines, l)
		}
		next <- r
	}
	close(next)
	wait.Wait()
}

// ---- roads

// The better known first: where two roads share a cell, the first of these counts.
const (
	sNone = iota
	sPaved
	sPavedGuess
	sGravel
	sGravelGuess
	sRough
	sTrail
	sTrailGuess
	sMtb
	sCount
)

func set(words string) map[string]bool {
	m := map[string]bool{}
	for _, w := range strings.Fields(words) {
		m[w] = true
	}
	return m
}

var (
	hard   = set("asphalt paved concrete paving_stones sett cobblestone unhewn_cobblestone metal wood chipseal")
	fine   = set("gravel fine_gravel compacted pebblestone unpaved")
	rough  = set("ground dirt earth grass sand mud rock stone woodchips")
	narrow = set("path footway bridleway steps pedestrian via_ferrata")
	street = set("motorway motorway_link trunk trunk_link primary primary_link secondary secondary_link tertiary tertiary_link unclassified residential living_street service cycleway road")
)

func surface(t map[string]string) byte {
	h, grade := t["highway"], t["tracktype"]
	s, _, _ := strings.Cut(t["surface"], ";")
	s, _, _ = strings.Cut(s, ":")
	if m := t["mtb:scale"]; m != "" && m[0] >= '1' && m[0] <= '6' {
		return sMtb
	}
	switch {
	case narrow[h]:
		switch {
		case hard[s]:
			return sPaved
		case fine[s]:
			return sGravel
		case rough[s]:
			return sTrail
		case h == "pedestrian" || h == "footway" || t["segregated"] != "" || t["bicycle"] == "designated":
			return sPavedGuess
		}
		return sTrailGuess
	case h == "track":
		switch {
		case hard[s] || grade == "grade1" && s == "":
			return sPaved
		case grade == "grade4" || grade == "grade5" || rough[s]:
			return sRough
		case fine[s] || grade != "":
			return sGravel
		}
		return sGravelGuess
	case street[h]:
		switch {
		case hard[s]:
			return sPaved
		case fine[s]:
			return sGravel
		case rough[s]:
			return sRough
		}
		return sPavedGuess
	}
	return sNone
}

// Blocks of 32 x 32 cells with a ride in or beside them. The roads of all Europe would not fit into the memory.
type blocks []uint64

func (b blocks) at(c uint64) (int, uint64) {
	n := c>>Zoom>>5<<(Zoom-5) | c&(1<<Zoom-1)>>5
	return int(n >> 6), 1 << (n & 63)
}

func (b blocks) has(c uint64) bool { i, bit := b.at(c); return b[i]&bit != 0 }

// Each cell of a line from a to b.
func along(a, b point, each func(uint64)) {
	x0, y0, x, y := column(a.lon), row(a.lat), column(b.lon), row(b.lat)
	n := max(1, int(max(x-x0, x0-x, y-y0, y0-y)+1))
	for s := range n + 1 {
		f := float64(s) / float64(n)
		each(uint64(y0+(y-y0)*f)<<Zoom | uint64(x0+(x-x0)*f))
	}
}

// Ways of osmium's opl format with the places of their nodes, as sorted cells: cell << 4 | surface.
func roads(in io.Reader, want blocks) (all []uint64) {
	work, wait, mu := make(chan []byte, 8), sync.WaitGroup{}, sync.Mutex{}
	for range runtime.NumCPU() {
		wait.Go(func() {
			var mine []uint64
			for text := range work {
				from := len(mine)
				for l := range bytes.Lines(text) {
					mine = way(l, want, mine)
				}
				slices.Sort(mine[from:])
				mine = mine[:from+len(slices.Compact(mine[from:]))]
			}
			mu.Lock()
			all = append(all, mine...)
			mu.Unlock()
		})
	}
	var rest []byte
	for {
		b := make([]byte, len(rest)+4<<20)
		copy(b, rest)
		n, err := io.ReadFull(in, b[len(rest):])
		b = b[:len(rest)+n]
		if err != nil && err != io.EOF && err != io.ErrUnexpectedEOF {
			ok(err)
		}
		end := bytes.LastIndexByte(b, '\n') + 1
		if err != nil {
			end = len(b)
		}
		rest = slices.Clone(b[end:])
		work <- b[:end]
		if err != nil {
			break
		}
	}
	close(work)
	wait.Wait()
	slices.Sort(all)
	return slices.CompactFunc(all, func(a, b uint64) bool { return a>>4 == b>>4 })
}

func way(l []byte, want blocks, cells []uint64) []uint64 {
	if len(l) == 0 || l[0] != 'w' {
		return cells
	}
	tags, nodes := map[string]string{}, []byte(nil)
	for f := range bytes.FieldsSeq(l) {
		switch f[0] {
		case 'T':
			for kv := range bytes.SplitSeq(f[1:], []byte(",")) {
				if k, v, is := bytes.Cut(kv, []byte("=")); is {
					switch string(k) {
					case "highway", "surface", "tracktype", "mtb:scale", "segregated", "bicycle":
						tags[string(k)] = string(v)
					}
				}
			}
		case 'N':
			nodes = f[1:]
		}
	}
	s := surface(tags)
	if s == sNone {
		return cells
	}
	var last point
	have, before := false, uint64(0)
	for n := range bytes.SplitSeq(nodes, []byte(",")) {
		_, place, _ := bytes.Cut(n, []byte("x"))
		x, y, _ := bytes.Cut(place, []byte("y"))
		lon, a := number(x)
		lat, b := number(y)
		if !a || !b {
			have = false
			continue
		}
		p := point{lat, lon, 0}
		if have {
			along(last, p, func(c uint64) {
				if c != before && want.has(c) {
					cells = append(cells, c<<4|uint64(s))
				}
				before = c
			})
		}
		last, have = p, true
	}
	return cells
}

// The cell of a point, then those around it, the nearest first.
var around = func() (its []int64) {
	for d := 0; d <= 8; d++ {
		for dy := -2; dy <= 2; dy++ {
			for dx := -2; dx <= 2; dx++ {
				if dx*dx+dy*dy == d {
					its = append(its, int64(dy)<<Zoom+int64(dx))
				}
			}
		}
	}
	return
}()

func under(c uint64, roads []uint64) byte {
	for _, d := range around {
		at := uint64(int64(c)+d) << 4
		if i, _ := slices.BinarySearch(roads, at); i < len(roads) && roads[i]>>4 == at>>4 {
			return byte(roads[i] & 15)
		}
	}
	return sNone
}

// ---- the kind

// The rule was found on 6,090 rides of 2013 in seven regions, see README.md. It looks at the whole ride: the asphalt to the mountains is a part of it.
func kindOf(r ride, roads []uint64) (kind int, km float64) {
	var share [sCount]float64
	var v []float64
	for _, l := range r.lines {
		if l.mode != bicycle {
			continue
		}
		from, d := 0, 0.0
		for i := 1; i < len(l.points); i++ {
			a, b := l.points[i-1], l.points[i]
			m := metres(a, b)
			d, km = d+m, km+m/1000
			n := max(1, int(m/12))
			for s := range n {
				f := (float64(s) + .5) / float64(n)
				c := uint64(row(a.lat+(b.lat-a.lat)*f))<<Zoom | uint64(column(a.lon+(b.lon-a.lon)*f))
				share[under(c, roads)] += m / 1000 / float64(n)
			}
			if t := b.t - l.points[from].t; b.t > 0 && t >= 30 {
				if s := d / float64(t) * 3.6; s > 1.5 {
					v = append(v, s)
				}
				from, d = i, 0
			}
		}
	}
	known := km - share[sNone]
	if km < 5 || known < .7*km {
		return untyped, km // too little to say
	}
	paved := (share[sPaved] + share[sPavedGuess]) / known
	bumpy := share[sRough] / known
	trail := (share[sTrail] + share[sTrailGuess] + share[sMtb]) / known
	switch {
	case paved >= .95 && km >= 15 && quantile(v, .9) >= 27 && quantile(v, .5) >= 21:
		return road, km
	case paved <= .85 && (trail >= .03 || trail+bumpy >= .03 && paved <= .6):
		return mtb, km
	case paved <= .8:
		return gravel, km
	}
	return untyped, km
}

// Rides to loose cells, now with their kind.
func kindsOf(in io.Reader, work string, want map[string]bool, r *report) {
	path := filepath.Join(work, "rides.bin")
	seen, mu := make(blocks, 1<<(2*(Zoom-5)-6)), sync.Mutex{}
	rides(path, func(r ride) {
		var its []uint64
		for _, l := range r.lines {
			for i := 1; i < len(l.points) && l.mode == bicycle; i++ {
				along(l.points[i-1], l.points[i], func(c uint64) {
					for _, d := range []int64{-2<<Zoom - 2, -2<<Zoom + 2, 2<<Zoom - 2, 2<<Zoom + 2} {
						its = append(its, uint64(int64(c)+d))
					}
				})
			}
		}
		mu.Lock()
		defer mu.Unlock()
		for _, c := range its {
			i, bit := seen.at(c)
			seen[i] |= bit
		}
	})
	n := 0
	for _, w := range seen {
		n += bits.OnesCount64(w)
	}
	all := roads(in, seen)
	seen = nil
	r.Traces["blocks with bicycles"], r.Traces["cells of roads"] = n, len(all)
	b := &buckets{folder: work, want: want, open: map[[2]int][]byte{}}
	rides(path, func(one ride) {
		kind, km := kindOf(one, all)
		mu.Lock()
		if one.told != untyped {
			r.check("bicycle: "+Kinds[one.told], Kinds[kind], int(km*1000))
			kind = one.told
		}
		r.Km["bicycle: "+Kinds[kind]] += km
		mu.Unlock()
		n := b.put(cells(one.lines, kind))
		mu.Lock()
		r.Entries += n
		mu.Unlock()
	})
	b.rest()
	ok(os.Remove(path))
}

// The kind of a place: the one most bicycles had, when at least two of them and a third of all had it.
func most(kinds [4]int) byte {
	all, best := kinds[untyped], road
	for k := road; k <= mtb; k++ {
		all += kinds[k]
		if kinds[k] > kinds[best] {
			best = k
		}
	}
	for k := road; k <= mtb; k++ {
		if k != best && kinds[k] == kinds[best] {
			return untyped
		}
	}
	if kinds[best] < 2 || 3*kinds[best] < all {
		return untyped
	}
	return byte(best)
}
