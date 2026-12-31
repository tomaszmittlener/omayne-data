// Where people walk, ride and drive: counts of different GPS traces from the dump of OpenStreetMap, see README.md beside it.
//
//	lbzip2 -dc dump.gpx.bz2 | heat read identifiable.txt ../v1/latest.json work   traces to loose cells
//	osmium ... -f opl,locations_on_ways=true | heat roads ../v1/latest.json work   the kind of each bicycle ride, by the roads under it
//	heat build work out release source "credit"                                    cells to files
//	heat check out [previous latest.json]
package main

import (
	"bufio"
	"bytes"
	"compress/flate"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync"
	"unicode"
)

const (
	Magic    = "OMH1"
	Zoom     = 21 // a cell is a pixel of a 256 px tile of zoom 13: about 12 m at 50 degrees north
	InFile   = 20 // quarters of a degree along a side of a file, as with the trails
	Least    = 3  // fewer different traces near a cell are not shown: they could be one person
	Trim     = 200.0
	Base     = "https://github.com/tomaszmittlener/omayne-data/releases/download/"
	entryLen = 48
	low      = 10 // bits under a cell: two for the kind of bicycle, four for the modes near it, four for the modes in it
)

// Steps: the smallest count of each step. The exact count is not published.
var Steps = []int{Least, 5, 9, 17, 33, 65, 129}

const (
	foot = iota
	bicycle
	car
	unknown
	modes
	out  = -1 // thrown out
	none = -2
)

// "all" counts a trace once, however many modes it has there.
var Layers = []string{"foot", "bicycle", "car", "unknown", "all"}

type point struct {
	lat, lon float64
	t        int64 // seconds, 0 = not known
}

type trace struct {
	id     int64
	text   string // name, description and tags
	time   string
	pieces [][]point
}

// ---- reading

func between(b []byte, from, to string) []byte {
	i := bytes.Index(b, []byte(from))
	if i < 0 {
		return nil
	}
	b = b[i+len(from):]
	if j := bytes.Index(b, []byte(to)); j >= 0 {
		return b[:j]
	}
	return nil
}

func number(b []byte) (float64, bool) {
	if len(b) == 0 {
		return 0, false
	}
	minus, v, scale := b[0] == '-', 0.0, 0.0
	if minus {
		b = b[1:]
	}
	for _, c := range b {
		switch {
		case c == '.' && scale == 0:
			scale = 1
		case c >= '0' && c <= '9':
			v = v*10 + float64(c-'0')
			scale *= 10
		default:
			return 0, false
		}
	}
	if scale > 0 {
		v /= scale
	}
	if minus {
		v = -v
	}
	return v, len(b) > 0
}

// 2011-05-08T05:34:33Z. A year before 2000 is a clock that was never set.
func seconds(b []byte) int64 {
	if len(b) < 19 {
		return 0
	}
	n := func(i, j int) int64 {
		v := int64(0)
		for _, c := range b[i:j] {
			if c < '0' || c > '9' {
				return -1 << 40
			}
			v = v*10 + int64(c-'0')
		}
		return v
	}
	y, m, d := n(0, 4), n(5, 7), n(8, 10)
	if y < 2000 || m < 1 {
		return 0
	}
	if m < 3 {
		y, m = y-1, m+12
	}
	days := 365*y + y/4 - y/100 + y/400 + (153*(m-3)+2)/5 + d - 719469
	if t := days*86400 + n(11, 13)*3600 + n(14, 16)*60 + n(17, 19); t > 0 {
		return t
	}
	return 0
}

func parse(b []byte) trace {
	var tr trace
	id, _ := number(between(b, "<osm:id>", "<"))
	tr.id, tr.time = int64(id), string(between(b, "<osm:timestamp>", "<"))
	head := b
	if i := bytes.Index(b, []byte("<trkseg>")); i >= 0 {
		head = b[:i]
	}
	words := []string{string(between(head, "<name>", "</name>")), string(between(head, "<desc>", "</desc>"))}
	for rest := head; ; {
		i := bytes.Index(rest, []byte("<osm:tag>"))
		if i < 0 {
			break
		}
		words = append(words, string(between(rest[i:], "<osm:tag>", "<")))
		rest = rest[i+9:]
	}
	tr.text = strings.Join(words, " | ")
	var piece []point
	for rest := b[len(head):]; len(rest) > 0; {
		i := bytes.IndexByte(rest, '\n')
		if i < 0 {
			i = len(rest) - 1
		}
		line := rest[:i+1]
		rest = rest[i+1:]
		if bytes.Contains(line, []byte("<trkpt")) {
			lat, a := number(between(line, `lat="`, `"`))
			lon, c := number(between(line, `lon="`, `"`))
			if a && c && math.Abs(lat) < 85 && math.Abs(lon) <= 180 && (lat != 0 || lon != 0) {
				piece = append(piece, point{lat, lon, seconds(between(line, "<time>", "<"))})
			}
		} else if bytes.Contains(line, []byte("trkseg>")) && len(piece) > 0 {
			tr.pieces, piece = append(tr.pieces, piece), nil
		}
	}
	if len(piece) > 0 {
		tr.pieces = append(tr.pieces, piece)
	}
	return tr
}

// ---- how somebody moved

func metres(a, b point) float64 {
	x := (b.lon - a.lon) * math.Cos((a.lat+b.lat)*math.Pi/360)
	return math.Hypot(x, b.lat-a.lat) * 111195
}

// A new piece where the line would be a guess: a jump, a long way between two points, a long pause, a clock that goes back.
func cut(points []point) (pieces [][]point) {
	from := 0
	for i := 1; i <= len(points); i++ {
		if i < len(points) {
			a, b := points[i-1], points[i]
			d, timed := metres(a, b), a.t > 0 && b.t > 0
			if d <= 500 && (a.t > 0) == (b.t > 0) && (!timed || b.t >= a.t && b.t-a.t <= 300 && d <= 70*float64(max(b.t-a.t, 1))) {
				continue
			}
		}
		if i-from > 1 {
			pieces = append(pieces, points[from:i])
		}
		from = i
	}
	return
}

// The words people put on their traces, in the languages with the most of them.
var said = [][]string{
	foot:    strings.Fields("walk walking walked foot hike hiking hiked trekking trek wandern wanderung wanderweg spaziergang spazieren zu_fuß zu_fuss gehen fußweg randonnée randonnee rando marche pied pieszo pieszy piesza spacer wędrówka wycieczka_piesza sentiero escursione camminata a_piedi senderismo caminata a_pie caminhada пешком пеший пешая поход прогулка pěšky pesky túra gyalog wandeling wandelen lopen vandring jalkaisin kävely run running jog jogging laufen joggen lauf bieg bieganie course_à_pied nordic_walking"),
	bicycle: strings.Fields("bike biking bicycle bicycling cycle cycling cycled cycletour biketour velo vélo vtt mtb mountainbike mountainbiking rennrad radtour radweg fahrrad fahrradtour rad radeln radrunde radfahren radfahrt rower rowerem rowerowa rowerowy rowerowo bici bicicletta bicicleta ciclismo велосипед вело велопоход велосипедный kolo cyklo cyklovýlet kerékpár bicikli bringa fiets fietsen fietstocht cykel cykling cykeltur pyörä pyöräily pedelec ebike"),
	car:     strings.Fields("car auto automobile driving drive drove autofahrt pkw voiture samochód samochod samochodem autem coche carro coche автомобиль авто машина автомобильный autó autóval bil bilen motorway autobahn motorcycle motorbike motorrad moto motor motocykl motocyklem truck lkw taxi bus autobus vehicle vehicles мотоцикл"),
}

// Not on a way that this map is about.
var other = strings.Fields("train rail railway zug bahn eisenbahn bahnfahrt s-bahn tram tramway straßenbahn strassenbahn metro subway pociąg pociag kolej поезд электричка vlak vonat treno tren flight plane airplane aircraft flug flugzeug samolot glider segelflug paragliding самолет vol avion boat sailing sail ship ferry kayak canoe kajak kajakiem segeln boot schiff fähre bateau voilier barca лодка катер теплоход ski skiing skitour snowboard langlauf narty лыжи")

var word = func() map[string]int {
	m := map[string]int{}
	for mode, its := range said {
		for _, w := range its {
			m[w] = mode
		}
	}
	for _, w := range other {
		m[w] = out
	}
	return m
}()

// What the words say, or none when they say nothing or two things.
func told(text string) int {
	found := none
	its := strings.FieldsFunc(strings.ToLower(text), func(r rune) bool { return !unicode.IsLetter(r) && r != '-' })
	for i := range its {
		m, ok := word[its[i]]
		if !ok && i > 0 {
			m, ok = word[its[i-1]+"_"+its[i]]
		}
		if ok {
			if found != none && found != m {
				return none
			}
			found = m
		}
	}
	return found
}

type leg struct {
	from, to int // points
	mode     int
	slow     bool
	median   float64 // km/h
	high     float64 // km/h, nine of ten pieces are slower
	time     float64
}

func (l leg) short() bool { return l.median > 0 && l.time < 120 }

func quantile(v []float64, q float64) float64 {
	if len(v) == 0 {
		return 0
	}
	s := slices.Clone(v)
	slices.Sort(s)
	return s[int(q*float64(len(s)-1))]
}

// Legs of one piece by speed alone. Nothing is guessed: what does not fit a mode well is unknown.
func legs(p []point) []leg {
	if p[0].t == 0 {
		return []leg{{0, len(p) - 1, unknown, false, 0, 0, 0}}
	}
	type window struct {
		from, to int
		v, t     float64
		fast     bool
	}
	var w []window
	for i, from, d := 1, 0, 0.0; i < len(p); i++ {
		d += metres(p[i-1], p[i])
		if t := float64(p[i].t - p[from].t); t >= 30 || i == len(p)-1 {
			if t > 0 {
				w = append(w, window{from, i, d / t * 3.6, t, false})
			} else if len(w) > 0 {
				w[len(w)-1].to = i
			}
			from, d = i, 0
		}
	}
	if len(w) == 0 {
		return []leg{{0, len(p) - 1, unknown, false, 0, 0, 0}}
	}
	for i := range w {
		var near []float64
		for _, o := range w[max(0, i-2):min(len(w), i+3)] {
			near = append(near, o.v)
		}
		w[i].fast = quantile(near, .5) > 9
	}
	runs := func(yield func(a, b int) bool) {
		for a := 0; a < len(w); {
			b, t := a, 0.0
			for ; b < len(w) && w[b].fast == w[a].fast; b++ {
				t += w[b].t
			}
			if !yield(a, b) {
				return
			}
			a = b
		}
	}
	flip := func(fast bool, least float64) {
		for a, b := range runs {
			t := 0.0
			for _, o := range w[a:b] {
				t += o.t
			}
			if w[a].fast == fast && t < least && (a > 0 || b < len(w)) {
				for i := a; i < b; i++ {
					w[i].fast = !fast
				}
			}
		}
	}
	flip(true, 90)   // a jump of the receiver on a walk
	flip(false, 300) // a crossing, a climb, a jam
	var its []leg
	for a, b := range runs {
		l := leg{from: w[a].from, to: w[b-1].to, slow: !w[a].fast}
		var v []float64
		for _, o := range w[a:b] {
			if o.v > 1.5 {
				v = append(v, o.v)
			}
			l.time += o.t
		}
		l.median, l.high = quantile(v, .5), quantile(v, .9)
		its = append(its, l)
	}
	for i := range its {
		l := &its[i]
		switch {
		case l.high > 170:
			l.mode = out // a plane or a fast train
		case l.short():
			l.mode = unknown
		case l.slow:
			l.mode = foot
		case l.high < 13 && l.median < 12:
			l.mode = foot // a runner
		case l.high > 48:
			l.mode = car
		case l.high <= 36 && l.median <= 27:
			l.mode = bicycle
		default:
			l.mode = unknown
		}
	}
	for i := range its { // up a hill on a bicycle, or a jam
		if l := &its[i]; l.slow {
			for _, j := range []int{i - 1, i + 1} {
				if j >= 0 && j < len(its) && !its[j].slow && (its[j].mode == bicycle && l.median > 5.5 || its[j].mode == car && l.time < 600) {
					l.mode = its[j].mode
				}
			}
		}
	}
	return its
}

// Words win only where the speed does not speak against them.
func agree(word int, l leg) int {
	if l.mode == out || word < 0 {
		return l.mode
	}
	switch {
	case l.median == 0,
		word == foot && l.high < 16,
		word == bicycle && l.high < 60 && l.median < 35,
		word == car && (l.high > 25 || !l.slow):
		return word
	}
	return l.mode
}

// ---- the grid

func column(lon float64) float64 { return (lon + 180) / 360 * (1 << Zoom) }
func row(lat float64) float64 {
	s := math.Sin(lat * math.Pi / 180)
	return (.5 - math.Log((1+s)/(1-s))/(4*math.Pi)) * (1 << Zoom)
}

// The square of a quarter of a degree for each column and row: the one with the middle of the cell.
var quarterX, quarterY = func() ([]int16, []int16) {
	n := 1 << Zoom
	x, y := make([]int16, n), make([]int16, n)
	for i := range n {
		f := (float64(i) + .5) / float64(n)
		x[i] = int16(math.Floor((f*360 - 180) * 4))
		y[i] = int16(math.Floor(math.Atan(math.Sinh(math.Pi*(1-2*f))) * 180 / math.Pi * 4))
	}
	return x, y
}()

func floor(a, b int) int {
	if a < 0 {
		return -((b - 1 - a) / b)
	}
	return a / b
}

func name(x, y int) string {
	part := func(n int, plus, minus string) string {
		if n = floor(n, InFile) * 5; n < 0 {
			return minus + strconv.Itoa(-n)
		}
		return plus + strconv.Itoa(n)
	}
	return part(x, "E", "W") + "_" + part(y, "N", "S")
}

// One trace as cells: row, column, then a bit for each mode near the cell, then a bit for each mode in the cell itself.
// Between them and the cell stands the kind of bicycle of the whole trace.
// "Near" is the cell and the eight around it, because two receivers on one path differ by some metres.
func cells(lines []line, kind int) []uint64 {
	var own []uint64
	for _, l := range lines {
		for i := range l.points {
			x, y := column(l.points[i].lon), row(l.points[i].lat)
			if i == 0 {
				own = append(own, uint64(y)<<Zoom|uint64(x))
				own[len(own)-1] = own[len(own)-1]<<low | 1<<l.mode
				continue
			}
			x0, y0 := column(l.points[i-1].lon), row(l.points[i-1].lat)
			n := math.Ceil(max(math.Abs(x-x0), math.Abs(y-y0)))
			for s := 1.0; s <= n; s++ {
				c := uint64(y0+(y-y0)*s/n)<<Zoom | uint64(x0+(x-x0)*s/n)
				if c = c<<low | 1<<l.mode; own[len(own)-1] != c {
					own = append(own, c)
				}
			}
		}
	}
	slices.Sort(own)
	own = slices.Compact(own)
	all := make([]uint64, 0, 9*len(own))
	for _, c := range own {
		for dy := int64(-1); dy < 2; dy++ {
			for dx := int64(-1); dx < 2; dx++ {
				near := uint64(int64(c>>low)+dy<<Zoom+dx)<<low | uint64(kind)<<8 | c&15<<4
				if dx == 0 && dy == 0 {
					near |= c & 15
				}
				all = append(all, near)
			}
		}
	}
	slices.Sort(all)
	n := 0
	for _, c := range all {
		if n > 0 && all[n-1]>>low == c>>low {
			all[n-1] |= c
		} else {
			all[n] = c
			n++
		}
	}
	return all[:n]
}

type line struct {
	points []point
	mode   int
}

type report struct {
	Traces  map[string]int            `json:"traces"`       // by what became of them
	Km      map[string]float64        `json:"km"`           // by mode, and by why thrown out
	Check   map[string]map[string]int `json:"metres_check"` // what the words say, then what the speed alone says
	First   string                    `json:"first"`
	Last    string                    `json:"last"`
	Points  int64                     `json:"points"`
	Entries int64                     `json:"entries"`
}

func newReport() *report {
	return &report{Traces: map[string]int{}, Km: map[string]float64{}, Check: map[string]map[string]int{}}
}

func (r *report) add(o *report) {
	for k, v := range o.Traces {
		r.Traces[k] += v
	}
	for k, v := range o.Km {
		r.Km[k] += v
	}
	for k, its := range o.Check {
		for m, v := range its {
			r.check(k, m, v)
		}
	}
	for _, d := range []string{o.First, o.Last} {
		if d != "" && (r.First == "" || d < r.First) {
			r.First = d
		}
		r.Last = max(r.Last, d)
	}
	r.Points += o.Points
	r.Entries += o.Entries
}

func (r *report) check(said, speed string, km int) {
	if r.Check[said] == nil {
		r.Check[said] = map[string]int{}
	}
	r.Check[said][speed] += km
}

func modeName(m int) string {
	if m == out {
		return "thrown out"
	}
	return Layers[m]
}

func length(p []point) (km float64) {
	for i := 1; i < len(p); i++ {
		km += metres(p[i-1], p[i]) / 1000
	}
	return
}

// The first and the last 200 m of a trace are not used: there somebody may live.
func trim(pieces [][]point) [][]point {
	for range 2 {
		left := Trim
		for len(pieces) > 0 && left > 0 {
			p := pieces[0]
			for len(p) > 1 && left > 0 {
				left -= metres(p[0], p[1])
				p = p[1:]
			}
			if pieces[0] = p; len(p) < 2 {
				pieces = pieces[1:]
			}
		}
		// Again from the other end. Turning twice puts all back in order.
		turned := make([][]point, 0, len(pieces))
		for i := len(pieces) - 1; i >= 0; i-- {
			p := slices.Clone(pieces[i])
			slices.Reverse(p)
			turned = append(turned, p)
		}
		pieces = turned
	}
	return pieces
}

// The whole way of one trace: what is drawn, and what goes into the report. first says whether a start was not seen before.
func use(tr trace, first func([3]int64) bool, r *report) []line {
	if tr.time != "" {
		r.First, r.Last = tr.time[:min(10, len(tr.time))], tr.time[:min(10, len(tr.time))]
	}
	says := told(tr.text)
	var pieces [][]point
	for _, raw := range tr.pieces {
		r.Points += int64(len(raw))
		whole := 0.0
		for i := 1; i < len(raw); i++ {
			whole += metres(raw[i-1], raw[i]) / 1000
		}
		used := 0.0
		for _, p := range cut(raw) {
			used += length(p)
			a, z := p[0], p[len(p)-1]
			if !first([3]int64{int64(a.lat*1e5)<<32 ^ int64(a.lon*1e5), int64(z.lat*1e5)<<32 ^ int64(z.lon*1e5), a.t<<24 ^ int64(len(p))}) {
				r.Km["twice in the dump"] += length(p)
				continue
			}
			pieces = append(pieces, p)
		}
		r.Km["jumps and gaps"] += min(whole-used, 1000) // one broken point can be on the other side of the world
	}
	if says == out {
		for _, p := range pieces {
			r.Km["train, boat, plane or ski by its words"] += length(p)
		}
		return nil
	}
	type drawn struct {
		leg
		part []point
	}
	var its []drawn
	for _, p := range trim(pieces) {
		for _, l := range legs(p) {
			its = append(its, drawn{l, p[l.from : l.to+1]})
		}
	}
	// Two minutes say little, so a short leg goes with the one beside it, where its speed allows that.
	for i := range its {
		for _, j := range []int{i - 1, i + 1} {
			if its[i].mode != unknown || !its[i].short() || j < 0 || j >= len(its) || its[j].mode == unknown || its[j].mode == out {
				continue
			}
			if most := []float64{foot: 9, bicycle: 40, car: 170}[its[j].mode]; its[i].high <= most {
				its[i].mode = its[j].mode
			}
		}
	}
	var lines []line
	for _, one := range its {
		l, part := one.leg, one.part
		km := length(part)
		mode := agree(says, l)
		if says >= 0 && l.median > 0 {
			r.check(modeName(says), modeName(l.mode), int(km*1000))
		}
		if mode == out {
			r.Km["faster than a car"] += km
			continue
		}
		r.Km[modeName(mode)] += km
		lines = append(lines, line{part, mode})
	}
	return lines
}

type latest struct {
	Release string            `json:"release"`
	Base    string            `json:"base"`
	Source  string            `json:"source"`
	Credit  string            `json:"credit"`
	Licence string            `json:"licence"`
	From    string            `json:"from"`
	To      string            `json:"to"`
	Zoom    int               `json:"zoom"`
	Steps   []int             `json:"steps"`
	Layers  []string          `json:"layers"`
	Cells   map[string]int    `json:"cells"`
	Kinds   []string          `json:"kinds"`
	Ridden  map[string]int    `json:"kind_cells"`
	Files   map[string]fileOf `json:"files"`
}

type fileOf struct {
	Size   int    `json:"size"`
	Header string `json:"header"`
}

func must[T any](v T, err error) T {
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	return v
}

func ok(err error) { must(0, err) }

// Loose cells wait on the disk, a file for each degree. They hold no trace, no name and no time.
type buckets struct {
	folder string
	want   map[string]bool // files of 5 degrees
	mu     sync.Mutex
	open   map[[2]int][]byte
}

func (b *buckets) put(cells []uint64) (n int64) {
	b.mu.Lock()
	defer b.mu.Unlock()
	var at [2]int
	var buf []byte
	have := false
	for _, c := range cells {
		x, y := int(quarterX[c>>low&(1<<Zoom-1)]), int(quarterY[c>>low>>Zoom])
		if key := [2]int{floor(x, 4), floor(y, 4)}; !have || key != at {
			if have {
				b.open[at] = buf
			}
			at, have = key, true
			if buf = b.open[at]; buf == nil {
				buf = []byte{}
				if b.want[name(x, y)] {
					buf = make([]byte, 0, 1<<16)
				}
			}
		}
		if cap(buf) == 0 {
			continue // not in Europe
		}
		n++
		if buf = binary.LittleEndian.AppendUint64(buf, c); len(buf) >= 1<<16 {
			b.flush(at, buf)
			buf = buf[:0]
		}
	}
	if have {
		b.open[at] = buf
	}
	return
}

func (b *buckets) rest() {
	for at, buf := range b.open {
		if len(buf) > 0 {
			b.flush(at, buf)
		}
	}
}

func (b *buckets) flush(at [2]int, buf []byte) {
	f := must(os.OpenFile(filepath.Join(b.folder, fmt.Sprintf("%d_%d.cells", at[0], at[1])), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644))
	must(f.Write(buf))
	ok(f.Close())
}

func read(in io.Reader, ids map[int64]bool, want map[string]bool, folder string) *report {
	b := &buckets{folder: folder, want: want, open: map[[2]int][]byte{}}
	file := must(os.Create(filepath.Join(folder, "rides.bin")))
	late := &rideFile{w: bufio.NewWriterSize(file, 1<<20)}
	seen, seenMu := map[[3]int64]bool{}, sync.Mutex{}
	first := func(k [3]int64) bool {
		seenMu.Lock()
		defer seenMu.Unlock()
		if seen[k] {
			return false
		}
		seen[k] = true
		return true
	}
	work, all, wait, mu := make(chan []byte, 8), newReport(), sync.WaitGroup{}, sync.Mutex{}
	for range runtime.NumCPU() {
		wait.Go(func() {
			mine := newReport()
			for text := range work {
				tr, r := parse(text), newReport()
				near := false
				for _, p := range tr.pieces { // Europe, by some of the points
					for i := 0; i < len(p) && !near; i += 50 {
						near = want[name(int(math.Floor(p[i].lon*4)), int(math.Floor(p[i].lat*4)))]
					}
				}
				switch {
				case len(ids) > 0 && !ids[tr.id]:
					mine.Traces["not public any more"]++
				case !near:
					mine.Traces["not in Europe"]++
				default:
					lines := use(tr, first, r)
					if len(lines) == 0 {
						r.Traces["nothing left"]++
					} else {
						r.Traces["used"]++
						if slices.ContainsFunc(lines, func(l line) bool { return l.mode == bicycle }) {
							late.put(ride{kindTold(tr.text), lines})
						} else {
							r.Entries = b.put(cells(lines, untyped))
						}
					}
					mine.add(r)
				}
			}
			mu.Lock()
			all.add(mine)
			mu.Unlock()
		})
	}
	lines, text, count := bufio.NewReaderSize(in, 4<<20), []byte(nil), 0
	for {
		l, err := lines.ReadSlice('\n')
		if err != nil && err != io.EOF && err != bufio.ErrBufferFull {
			ok(err)
		}
		s := bytes.TrimLeft(l, " ")
		if bytes.HasPrefix(s, []byte("<trk>")) {
			text = make([]byte, 0, 1<<20)
		}
		if text != nil {
			text = append(text, l...)
		}
		if text != nil && bytes.HasPrefix(s, []byte("</trk>")) {
			work <- text
			text = nil
			if count++; count%20000 == 0 {
				fmt.Fprintln(os.Stderr, count, "traces")
			}
		}
		if err == io.EOF {
			break
		}
	}
	close(work)
	wait.Wait()
	b.rest()
	ok(late.w.Flush())
	ok(file.Close())
	return all
}

// ---- writing

func step(n int) byte {
	s := 0
	for s < len(Steps) && n >= Steps[s] {
		s++
	}
	return byte(s)
}

type cell struct {
	at   uint64
	step [modes + 1]byte
	kind byte
}

// A cell is shown when somebody went through it and enough different traces went near it.
func count(all []uint64) (its []cell) {
	for i := 0; i < len(all); {
		var near, own [modes + 1]int
		var kinds [4]int
		at := all[i] >> low
		for ; i < len(all) && all[i]>>low == at; i++ {
			kinds[all[i]>>8&3] += int(all[i] >> (4 + bicycle) & 1)
			for m := range modes {
				near[m] += int(all[i] >> (4 + m) & 1)
				own[m] += int(all[i] >> m & 1)
			}
			near[modes]++
			own[modes] += int(min(all[i]&15, 1))
		}
		c, any := cell{at: at, kind: most(kinds)}, byte(0)
		for m := range near {
			if own[m] > 0 {
				c.step[m] = step(near[m])
				any |= c.step[m]
			}
		}
		if any > 0 {
			its = append(its, c)
		}
	}
	return
}

// One square: x and y of its first cell, width and height in cells (uint32), then for each layer the number of its cells (uint32), the way
// from each cell to the next as varints (row after row, the first from -1), and a byte with the step of each. At the end a byte for each cell of "bicycle": its kind.
func pack(its []cell) []byte {
	x0, y0, x1, y1 := uint64(math.MaxUint64), uint64(math.MaxUint64), uint64(0), uint64(0)
	for _, c := range its {
		x, y := c.at&(1<<Zoom-1), c.at>>Zoom
		x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
	}
	w := x1 - x0 + 1
	var raw []byte
	for _, v := range []uint64{x0, y0, w, y1 - y0 + 1} {
		raw = binary.LittleEndian.AppendUint32(raw, uint32(v))
	}
	for m := range Layers {
		var ways, steps []byte
		last, n := int64(-1), uint32(0)
		for _, c := range its {
			if c.step[m] == 0 {
				continue
			}
			at := int64((c.at>>Zoom-y0)*w + c.at&(1<<Zoom-1) - x0)
			ways, steps = binary.AppendUvarint(ways, uint64(at-last)), append(steps, c.step[m])
			last = at
			n++
		}
		raw = append(append(binary.LittleEndian.AppendUint32(raw, n), ways...), steps...)
	}
	for _, c := range its {
		if c.step[bicycle] > 0 {
			raw = append(raw, c.kind)
		}
	}
	var b bytes.Buffer
	f := must(flate.NewWriter(&b, 9))
	must(f.Write(raw))
	ok(f.Close())
	return b.Bytes()
}

type square struct{ x, y int }

// Back again, for the check: step by cell, for each layer, then the kinds of the bicycles.
func unpack(data []byte) (layers []map[uint64]byte, err error) {
	raw, err := io.ReadAll(flate.NewReader(bytes.NewReader(data)))
	if err != nil || len(raw) < 16 {
		return nil, fmt.Errorf("a broken square: %v", err)
	}
	u := func(i int) uint64 { return uint64(binary.LittleEndian.Uint32(raw[i:])) }
	x0, y0, w, h := u(0), u(4), u(8), u(12)
	raw = raw[16:]
	var ridden []uint64
	for m := range Layers {
		n := int(u(0))
		raw = raw[4:]
		at, its, order := int64(-1), map[uint64]byte{}, make([]uint64, n)
		for i := range n {
			d, l := binary.Uvarint(raw)
			raw, at = raw[l:], at+int64(d)
			if l <= 0 || d == 0 || uint64(at) >= w*h {
				return nil, fmt.Errorf("a cell outside its square")
			}
			order[i] = (y0+uint64(at)/w)<<Zoom | (x0 + uint64(at)%w)
		}
		for i, c := range order {
			if its[c] = raw[i]; raw[i] < 1 || int(raw[i]) > len(Steps) {
				return nil, fmt.Errorf("a step that is not there")
			}
		}
		raw = raw[n:]
		if layers = append(layers, its); m == bicycle {
			ridden = order
		}
	}
	if len(raw) != len(ridden) {
		return nil, fmt.Errorf("not a kind for each bicycle")
	}
	kinds := map[uint64]byte{}
	for i, c := range ridden {
		if kinds[c] = raw[i]; int(raw[i]) >= len(Kinds) {
			return nil, fmt.Errorf("a kind that is not there")
		}
	}
	return append(layers, kinds), nil
}

func build(work, folder string, info latest) latest {
	if _, err := os.Stat(filepath.Join(work, "rides.bin")); err == nil {
		ok(fmt.Errorf("the bicycles still wait for the roads"))
	}
	paths := must(filepath.Glob(filepath.Join(work, "*.cells")))
	parts, sum, kinds := map[square][]byte{}, make([]int, len(Layers)), make([]int, len(Kinds))
	next, wait, mu := make(chan string), sync.WaitGroup{}, sync.Mutex{}
	for range min(3, runtime.NumCPU()) { // the biggest are in the memory at once
		wait.Go(func() {
			for path := range next {
				raw := must(os.ReadFile(path))
				all := make([]uint64, len(raw)/8)
				for i := range all {
					all[i] = binary.LittleEndian.Uint64(raw[8*i:])
				}
				raw = nil
				slices.Sort(all)
				its := map[square][]cell{}
				for _, c := range count(all) {
					q := square{int(quarterX[c.at&(1<<Zoom-1)]), int(quarterY[c.at>>Zoom])}
					its[q] = append(its[q], c)
				}
				for q, cells := range its {
					data := pack(cells)
					mu.Lock()
					parts[q] = data
					for _, c := range cells {
						for m, s := range c.step {
							sum[m] += int(min(s, 1))
						}
						kinds[c.kind] += int(min(c.step[bicycle], 1))
					}
					mu.Unlock()
				}
			}
		})
	}
	for _, p := range paths {
		next <- p
	}
	close(next)
	wait.Wait()
	files := map[string][]square{}
	for q := range parts {
		files[name(q.x, q.y)] = append(files[name(q.x, q.y)], q)
	}
	info.Zoom, info.Steps, info.Layers, info.Cells, info.Files = Zoom, Steps, Layers, map[string]int{}, map[string]fileOf{}
	for m, l := range Layers {
		info.Cells[l] = sum[m]
	}
	info.Kinds, info.Ridden = Kinds, map[string]int{}
	for k, n := range Kinds {
		info.Ridden[n] = kinds[k]
	}
	for file, its := range files {
		sort.Slice(its, func(i, j int) bool { return its[i].x < its[j].x || its[i].x == its[j].x && its[i].y < its[j].y })
		head, body := binary.LittleEndian.AppendUint32([]byte(Magic), uint32(len(its))), []byte(nil)
		at := len(head) + entryLen*len(its)
		for _, q := range its {
			data := parts[q]
			for _, v := range []int{q.x, q.y, at, len(data)} {
				head = binary.LittleEndian.AppendUint32(head, uint32(int32(v)))
			}
			sum := sha256.Sum256(data)
			head, body, at = append(head, sum[:]...), append(body, data...), at+len(data)
		}
		digest := sha256.Sum256(head)
		ok(os.WriteFile(filepath.Join(folder, file+".heat"), append(head, body...), 0o644))
		info.Files[file] = fileOf{at, hex.EncodeToString(digest[:])}
	}
	ok(os.WriteFile(filepath.Join(folder, "latest.json"), must(json.Marshal(info)), 0o644))
	return info
}

// All that a phone will do with the files, and that nothing got lost since the last time.
func check(folder string, before *latest) error {
	var info latest
	if err := json.Unmarshal(must(os.ReadFile(filepath.Join(folder, "latest.json"))), &info); err != nil {
		return err
	}
	found, kinds := make([]int, len(Layers)), make([]int, len(Kinds))
	for file, its := range info.Files {
		data, err := os.ReadFile(filepath.Join(folder, file+".heat"))
		if err != nil {
			return err
		}
		if len(data) != its.Size || string(data[:4]) != Magic {
			return fmt.Errorf("%s has another size", file)
		}
		n := int(binary.LittleEndian.Uint32(data[4:]))
		head := data[:8+entryLen*n]
		if d := sha256.Sum256(head); hex.EncodeToString(d[:]) != its.Header {
			return fmt.Errorf("%s has another header", file)
		}
		for i := range n {
			e := head[8+entryLen*i:]
			x, y := int(int32(binary.LittleEndian.Uint32(e))), int(int32(binary.LittleEndian.Uint32(e[4:])))
			at, size := binary.LittleEndian.Uint32(e[8:]), binary.LittleEndian.Uint32(e[12:])
			part := data[at : at+size]
			if d := sha256.Sum256(part); !bytes.Equal(d[:], e[16:48]) || name(x, y) != file {
				return fmt.Errorf("%s: square %d %d is broken", file, x, y)
			}
			layers, err := unpack(part)
			if err != nil {
				return fmt.Errorf("%s: square %d %d: %w", file, x, y, err)
			}
			for _, k := range layers[len(Layers)] {
				kinds[k]++
			}
			for m, its := range layers[:len(Layers)] {
				found[m] += len(its)
				for c := range its {
					if int(quarterX[c&(1<<Zoom-1)]) != x || int(quarterY[c>>Zoom]) != y {
						return fmt.Errorf("%s: a cell in a wrong square", file)
					}
				}
			}
		}
	}
	for k, n := range Kinds {
		if kinds[k] != info.Ridden[n] {
			return fmt.Errorf("%d cells of %s, not %d", kinds[k], n, info.Ridden[n])
		}
		if before != nil && float64(kinds[k]) < .8*float64(before.Ridden[n]) {
			return fmt.Errorf("%s: %d cells, before %d", n, kinds[k], before.Ridden[n])
		}
	}
	for m, l := range Layers {
		if found[m] != info.Cells[l] {
			return fmt.Errorf("%d cells of %s, not %d", found[m], l, info.Cells[l])
		}
		if before != nil && float64(found[m]) < .9*float64(before.Cells[l]) {
			return fmt.Errorf("%s: %d cells, before %d", l, found[m], before.Cells[l])
		}
	}
	return nil
}

// The files of the trails say what is Europe.
func filesOf(path string) map[string]bool {
	var trails latest
	ok(json.Unmarshal(must(os.ReadFile(path)), &trails))
	want := map[string]bool{}
	for f := range trails.Files {
		want[f] = true
	}
	if len(want) < 50 {
		ok(fmt.Errorf("%d files of Europe cannot be right", len(want)))
	}
	return want
}

func (r *report) write(folder string) {
	b := must(json.MarshalIndent(r, "", " "))
	ok(os.WriteFile(filepath.Join(folder, "report.json"), b, 0o644))
	fmt.Println(string(b))
}

func main() {
	args := os.Args[1:]
	switch {
	case len(args) == 4 && args[0] == "read":
		ids := map[int64]bool{}
		for _, l := range regexp.MustCompile(`(?m)^\d+$`).FindAll(must(os.ReadFile(args[1])), -1) {
			n, _ := number(l)
			ids[int64(n)] = true
		}
		if len(ids) < 1000000 {
			ok(fmt.Errorf("%d public traces cannot be right", len(ids)))
		}
		ok(os.MkdirAll(args[3], 0o755))
		read(os.Stdin, ids, filesOf(args[2]), args[3]).write(args[3])
	case len(args) == 3 && args[0] == "roads":
		var r report
		ok(json.Unmarshal(must(os.ReadFile(filepath.Join(args[2], "report.json"))), &r))
		kindsOf(os.Stdin, args[2], filesOf(args[1]), &r)
		r.write(args[2])
	case len(args) == 6 && args[0] == "build":
		var r report
		ok(json.Unmarshal(must(os.ReadFile(filepath.Join(args[1], "report.json"))), &r))
		ok(os.MkdirAll(args[2], 0o755))
		info := build(args[1], args[2], latest{Release: args[3], Base: Base + args[3] + "/", Source: args[4], Credit: "© OpenStreetMap contributors", Licence: args[5], From: r.First, To: r.Last})
		fmt.Println(info.Cells, len(info.Files), "files")
	case len(args) >= 2 && args[0] == "check":
		var before *latest
		if len(args) > 2 {
			if raw, err := os.ReadFile(args[2]); err == nil {
				before = &latest{}
				ok(json.Unmarshal(raw, before))
			}
		}
		ok(check(args[1], before))
		fmt.Println("ok")
	default:
		fmt.Fprintln(os.Stderr, "read | roads | build | check, see the top of heat.go")
		os.Exit(2)
	}
}
