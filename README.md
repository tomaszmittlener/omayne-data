# omayne-data

Offline data for the Omayne trip planner (cycling and walking), built from OpenStreetMap once a month and published as
[releases](https://github.com/tomaszmittlener/omayne-data/releases). The app reads plain files; no program runs for it.

Now: marked trails of the whole world.

## How it works

- `v1/latest.json` names the current release (`base`) and its files. An app reads only this file to find out what is new.
- A release holds one file for each square of 5 x 5 degrees, for example `E15_N50.trails`, named after its south-west corner. Its header says
  where each square of a quarter of a degree lies, so a phone loads only the parts of its region (HTTP range requests).
- Only squares with trails are in the files. A square, or a whole file, that is not there means "no trails".
- A new release becomes current only when all its files are up and checked. The last three stay; going back is one change of `latest.json`.
- Another format gets another folder (`v2/`). Older apps go on reading `v1/`.

`trails.py` makes the files, `.github/workflows/trails.yml` runs it once a month with the files of the continents of [Geofabrik](https://download.geofabrik.de).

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
in it as a whole, and in the next square again. `latest.json` holds the size of each file and the SHA-256 of its header, and the
number of routes of each continent, so a release that lost many is stopped.

## Licence of the data

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The data is a derivative database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
