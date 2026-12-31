# heat

Where people walk, ride and drive: how many different GPS traces go through a place. Made from the public dump of the traces that people
uploaded to OpenStreetMap. Europe only, the same files of 5 x 5 degrees as the trails.

**The present dump is from April 2013.** It is here to build and to test the whole way from traces to the map. OpenStreetMap prepares a
[new weekly dump](https://github.com/openstreetmap/chef/pull/887). When it is there, `.github/workflows/heat.yml` gets its address, and the
files stay the same for the app. The new dump is much bigger (its author expects 125 to 170 GB), so it will need a bigger disk than that of a GitHub machine.

`heat.go` and `bikes.go` make the files, `heat_test.go` checks their rules, `.github/workflows/heat.yml` runs it by hand. `heat/v1/latest.json` names the
current release (`heat-...`); `report.json` in the release has the kilometres of each mode and of all that was thrown out.

The first run (2026-12-31): 235,483 traces in 15 minutes on a GitHub machine, 138,413 of them used, 16 GB of loose cells on the disk, 68 MB of files.
Used kilometres: car 61 %, bicycle 19 %, unknown 12 %, foot 7.5 %. Where the words of a trace name a mode, the speed alone says the same for 94 % of the
kilometres by car and 79 % by bicycle; on foot 60 %, because drives to the trailhead are in those traces.

The rule for the kind of bicycle was found on 6,090 rides in seven regions of Germany, Poland and Czechia. Of the rides that say MTB it calls 83 % MTB, of
those that say road bike 73 % (only 33 rides) and none gravel or MTB. One of eight touring rides comes out as MTB. In all of Europe, by km, the rule calls 78 % of the MTB rides MTB and 13 % gravel, and
72 % of the road bike rides road. Nobody can check `gravel` on this dump: in 2013 hardly anybody used the word.

## What is counted

- Each trace counts once for each place, so a slow or a repeated round is not more popular. The same recording uploaded twice counts once.
- **Mode** comes from the speed of each leg, not from the whole trace: a drive to the trailhead is a car, the walk after it is on foot. Words
  in the name, description and tags in many languages ("Radtour", "hiking", "авто") decide where the speed fits more than one mode.
  What fits none well, and traces without a time, are `unknown`. A steady ride above 27 km/h without words is one of them: a strong rider on a road
  bike and a slow car look the same.
- **Kind of bicycle** (`bikes.go`) comes from the whole ride and the roads of today's OpenStreetMap under it:
  `road` = at least 95 % asphalt, 15 km, half of the time above 21 km/h and a tenth above 27 km/h. `mtb` = at least 15 % without asphalt and 3 % on
  narrow or difficult paths (or on rough tracks, when 40 % are without asphalt). `gravel` = at least 20 % without asphalt, and not `mtb`. The rest, and
  rides under 5 km, are `untyped`. What the author wrote ("Rennrad", "MTB") wins.
  Where OpenStreetMap does not know the surface, the kind of road says it: a street is asphalt, a track is gravel, a path is a path.
- Thrown out: trains, planes, boats and skis by their words, anything faster than a car, jumps of the receiver, lines between points more than
  500 m apart. A slow train that nobody named stays in as a car.

## Privacy

- Only steps of counts are published. No names, no texts, no ids, no times, no single traces.
- A cell is shown only when at least 3 different traces go through it or the cells around it. The dump does not say who made a trace, so three
  traces may still be three days of one person.
- The first and the last 200 m of each trace are not used, because somebody may live there.
- Traces that were deleted or hidden since 2013 are left out (`gpx_ids/identifiable.txt` of OpenStreetMap, read at each run).

## Format 1

Files `E15_N50.heat`, little-endian, with the header of the trails: `OMH1`, the number of squares (uint32), then for each square of a quarter of
a degree x and y (int32), offset and length (uint32) and the SHA-256 of its part. A part is raw deflate of:

| Bytes | What |
|---|---|
| 16 | column and row of the first cell, width and height of the grid in cells (uint32) |
| for each of the five layers: 4 | number of its cells n (uint32) |
| n varints (LEB128) | the way from the cell before, row after row, the first one from -1. Place = (row - first row) x width + column - first column |
| n bytes | the step of each cell, 1 to 7 |
| at the end, after the five layers: a byte for each cell of `bicycle` | the kind of bicycle, in the order of the cells of that layer: 0 `untyped`, 1 `road`, 2 `gravel`, 3 `mtb` (`kinds` in `latest.json`) |

The layers come in this order: `foot`, `bicycle`, `car`, `unknown`, `all`. `all` counts a trace once whatever its mode, so it is not the sum, and it
also shows places where no mode alone has 3.

A place has a kind when at least two bicycles there had it, a third of all bicycles there, and more than any other kind. The bicycles are counted together, so
the limit of 3 traces is for all of them, not for each kind. Release `heat-20261231-1` has no kinds yet.
In `heat-20261231-3`, the first with kinds, 64 % of the bicycle cells are `untyped`, 23 % `mtb`, 7 % `gravel` and 6 % `road`. In Berlin and
London most of the `untyped` are slow rides on asphalt. It took 1 h 42 min, one hour of it to load the roads.

A cell is one pixel of a 256 px Web Mercator tile of zoom 13 (`zoom` 21 in `latest.json` = 2^21 columns in the world), about 12 m at 50 degrees
north. The tile of a cell is column / 256 and row / 256. A cell belongs to the square with its middle, so no cell is there twice.

Steps are in `steps` of `latest.json`: 1 = 3 to 4 traces, 2 = 5 to 8, 3 = 9 to 16, 4 = 17 to 32, 5 = 33 to 64, 6 = 65 to 128, 7 = more.
`from` and `to` are the first and the last day of an upload, `credit` and `licence` are for the screen.

## Licence of the data

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/) for the dump of
2013: most of its traces came before the change of the licence. A new dump will be under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). `licence` in `latest.json` says which one. These files stay apart from the
trails and are not merged with them.

The kind of bicycle also uses the roads of today, which are under the ODbL. Whether both licences allow that together on the dump of 2013 is not checked by a
lawyer. With a new dump everything is under the ODbL. Until then the files are for development.
