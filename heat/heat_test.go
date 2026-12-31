package main

import (
	"bytes"
	"fmt"
	"math"
	"math/rand"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// A trace to the east from Karpacz: minutes and km/h of each leg, a point every five seconds, a receiver that is some metres off.
func gpx(id int, text string, north float64, timed bool, its ...[2]float64) string {
	var b strings.Builder
	fmt.Fprintf(&b, " <trk>\n  <name>%d.gpx</name>\n  <desc>%s</desc>\n  <osm:id>%d</osm:id>\n  <osm:timestamp>2011-0%d-08T12:23:32.042131Z</osm:timestamp>\n  <trkseg>\n", id, text, id, 1+id%9)
	r, at, lon := rand.New(rand.NewSource(int64(id))), time.Date(2011, 5, 8, 5, id%60, 0, 0, time.UTC), 15.7
	for _, l := range its {
		for range int(l[0] * 12) {
			lon += l[1] / 3.6 * 5 * (.8 + .4*r.Float64()) / 111195 / math.Cos(50.77*math.Pi/180)
			at = at.Add(5 * time.Second)
			fmt.Fprintf(&b, "   <trkpt lat=\"%.7f\" lon=\"%.7f\">", 50.77+north+r.NormFloat64()*.00001, lon)
			if timed {
				fmt.Fprintf(&b, "<ele>700</ele><time>%s</time>", at.Format(time.RFC3339))
			}
			b.WriteString("</trkpt>\n")
		}
	}
	return b.String() + "  </trkseg>\n </trk>\n"
}

func modesOf(text string, its ...[2]float64) (found []string) {
	for _, l := range use(parse([]byte(gpx(1, text, 0, true, its...))), func([3]int64) bool { return true }, newReport()) {
		if n := modeName(l.mode); len(found) == 0 || found[len(found)-1] != n {
			found = append(found, n)
		}
	}
	return
}

func TestModes(t *testing.T) {
	for _, c := range []struct {
		want, text string
		legs       [][2]float64
	}{
		{"foot", "", [][2]float64{{60, 4.5}}},
		{"foot", "", [][2]float64{{40, 10.5}}}, // a runner
		{"bicycle", "", [][2]float64{{60, 19}}},
		{"bicycle", "", [][2]float64{{20, 20}, {15, 7}, {20, 22}}}, // up a hill
		{"car", "", [][2]float64{{40, 75}}},
		{"car", "", [][2]float64{{20, 60}, {6, 3}, {20, 60}}}, // a jam
		{"car foot", "hiking in the mountains", [][2]float64{{30, 80}, {90, 4}}},
		{"unknown", "", [][2]float64{{40, 32}}},
		{"car", "auto", [][2]float64{{40, 32}}},
		{"bicycle", "Rennrad", [][2]float64{{40, 32}}},
		{"", "", [][2]float64{{60, 220}}},
		{"", "Zug nach Hamburg", [][2]float64{{60, 60}}},
	} {
		if got := strings.Join(modesOf(c.text, c.legs...), " "); got != c.want {
			t.Errorf("%q %v: %q, not %q", c.text, c.legs, got, c.want)
		}
	}
	if seconds([]byte("2012-02-29T23:59:58Z")) != time.Date(2012, 2, 29, 23, 59, 58, 0, time.UTC).Unix() {
		t.Error("the clock")
	}
}

func TestFiles(t *testing.T) {
	work, folder := t.TempDir(), t.TempDir()
	ids, dump := map[int64]bool{}, "<gpx>\n"
	add := func(id int, north float64, timed bool, l [2]float64) {
		ids[int64(id)] = true
		dump += gpx(id, "", north, timed, l)
	}
	for id := range 3 {
		add(10+id, 0, true, [2]float64{120, 4.5}) // three on foot on one path
	}
	add(13, 0, true, [2]float64{60, 20})                // and one bicycle: seen in "all" only
	add(20, .01, true, [2]float64{60, 4.5})             // two others elsewhere: not shown
	add(21, .01, true, [2]float64{60, 4.5})             //
	dump += gpx(20, "", .01, true, [2]float64{60, 4.5}) // the first of them once more
	dump += gpx(99, "", .01, true, [2]float64{60, 4.5}) // not public any more
	add(30, .02, false, [2]float64{60, 4.5})            // no time: unknown
	add(31, .02, false, [2]float64{60, 4.5})
	add(32, .02, false, [2]float64{60, 4.5})
	want := map[string]bool{"E15_N50": true}
	r := read(strings.NewReader(dump+"</gpx>\n"), ids, want, work)
	if r.Traces["used"] != 9 || r.Traces["not public any more"] != 1 || r.Traces["nothing left"] != 1 {
		t.Fatal(r.Traces)
	}
	info := build(work, folder, latest{Release: "x"})
	if err := check(folder, nil); err != nil {
		t.Fatal(err)
	}
	if check(folder, &latest{Cells: map[string]int{"foot": 9 * info.Cells["foot"]}}) == nil {
		t.Error("a release that lost most of its cells passed")
	}
	data := must(os.ReadFile(filepath.Join(folder, "E15_N50.heat")))
	if x := data[8:]; x[0] != 62 || x[4] != 203 {
		t.Fatal("the square of Karpacz", x[:8])
	}
	c := info.Cells
	if c["bicycle"] != 0 || c["car"] != 0 || c["foot"] < 500 || c["unknown"] < 250 || c["all"] < c["foot"]+c["unknown"] {
		t.Error(c)
	}
	entry := data[8:]
	at, size := uint32(entry[8])|uint32(entry[9])<<8|uint32(entry[10])<<16, uint32(entry[12])|uint32(entry[13])<<8|uint32(entry[14])<<16
	layers := must(unpack(data[at : at+size]))
	hidden := row(50.78)
	start := column(15.7) + Trim/24
	for cell := range layers[4] {
		if y := float64(cell >> Zoom); math.Abs(y-hidden) < 20 {
			t.Fatal("two traces are shown")
		}
		if x := float64(cell & (1<<Zoom - 1)); x < start-10 {
			t.Fatal("the start of a trace is shown")
		}
	}
	broken := bytes.Clone(data)
	broken[len(broken)-1] ^= 1
	ok(os.WriteFile(filepath.Join(folder, "E15_N50.heat"), broken, 0o644))
	if check(folder, nil) == nil {
		t.Error("a broken file passed")
	}
}
