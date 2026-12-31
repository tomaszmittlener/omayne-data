# omayne-data

Offline data for the Omayne trip planner (cycling and walking), built from OpenStreetMap once a month and published as
[releases](https://github.com/tomaszmittlener/omayne-data/releases). The app reads plain files; no program runs for it.

Now, for Europe (other continents follow one at a time): marked trails, and points that help to find the way (springs, mountain huts, huts without a keeper, castles, viewing
towers, glaciers with a name).

## How it works

- `v1/latest.json` names the current release (`base`) and its files. An app reads only this file to find out what is new.
- A release holds one file for each square of 5 x 5 degrees, for example `E15_N50.trails`, named after its south-west corner. Its header says
  where each square of a quarter of a degree lies, so a phone loads only the parts of its region (HTTP range requests).
- Only squares with trails or points are in the files. A square, or a whole file, that is not there means "nothing here", or a continent
  that is not in the files yet: `routes` in `latest.json` names those that are.
- `trails.list.xz` in each release lists the trails with a name, one JSON in each line. Only the file of names (`names/`) is made out of it.
- A new release becomes current only when all its files are up and checked. The last three stay; going back is one change of `latest.json`.
- Another format gets another folder (`v2/`). Older apps go on reading `v1/`.

[`heat/`](heat/README.md) is a thing of its own: where people walk, ride and drive, with its own releases, index and licence.

[`places/`](places/README.md) comes out of the same job and release: water, shops, beds, shelters, bike repair, and where trails start.

[`names/`](names/README.md) is another one: names of places for the search, with its own releases and index.

`trails.py` makes the files, `.github/workflows/trails.yml` runs it once a month with the continents of [Geofabrik](https://download.geofabrik.de).

## Format 1

Numbers are little-endian.

| Bytes | What |
|---|---|
| 4 | `OMT1` |
| 4 | number of squares, at most 400 |
| 48 for each square | x and y (int32, in quarters of a degree), offset in the file and length (uint32), SHA-256 of the part |
| the parts | raw deflate of JSON |

The JSON of a square: `routes` with `id` and the raw `tags` (`route`, `name`, `ref`, `network`, `colour`, `osmc:symbol`), and `ways` with `i` (id), `r` (places
in the list of routes) and `l` (longitude, latitude in 1/100000 of a degree, then the steps to each next point). A way that leaves the square is
in it as a whole, and in the next square again.

A way may have three more keys, each only where OpenStreetMap says something. No key means "not known", never "easy":

| Key | What | Tags |
|---|---|---|
| `d` | difficulty: 1 to 6 for T1 to T6 of the Swiss Alpine Club, 7 for a via ferrata | `sac_scale`, `highway=via_ferrata` |
| `x` | 1: chains, ropes, rungs or ladders | `safety_rope`, `rungs`, `ladder`, `assisted_trail`, `highway=ladder` |
| `o` | walkers may go only along the line (1) or only against it (-1) | `oneway:foot`; `oneway` of paths that are not for bicycles |

A via ferrata that is on no marked trail is there too, with an empty `r`.

`points`, left out when there are none, with `k` (kind), `l` (longitude, latitude) and `t` (some raw tags):

| `k` | What | Tags beside `name` |
|---|---|---|
| `spring` | `natural=spring` | `drinking_water` (only where somebody wrote it down), `intermittent`, `seasonal` |
| `hut` | `tourism=alpine_hut` | `ele` |
| `bivouac` | `tourism=wilderness_hut`, `shelter_type=basic_hut` | `ele` |
| `castle` | `historic=castle` | |
| `tower` | `tower:type=observation` | `ele` |
| `glacier` | `natural=glacier` with a name | `ha`, its size |

`latin` is a name in Latin letters where the name has none. `known` means that Wikipedia or Wikidata knows it. Private, closed and ruined huts,
springs and towers are left out. An area is one place inside it.

`latest.json` holds the size of each file and the SHA-256 of its header, and the
number of routes of each continent and of points of each kind, so a release that lost many is stopped.

## Licence of the data

This is about the trails and points. The files of `heat/` have [their own](heat/README.md#licence-of-the-data).

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The data is a derivative database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
