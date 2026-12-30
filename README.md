# omayne-data

Offline data for the Omayne trip planner (cycling and walking), built from OpenStreetMap once a month and published as
[releases](https://github.com/tomaszmittlener/omayne-data/releases). The app reads plain files; no program runs for it.

Nothing is published yet. First come marked trails of Poland, Czechia and Slovakia, then Europe, then the world.

## How it will work

- `v1/latest.json` names the current release and its files. The app reads only this file to find out what is new.
- A release holds one file for each square of 5 x 5 degrees, for example `E15_N45.trails`. Its header says where each
  square of 1 degree lies, so a phone loads only the few megabytes of its region (HTTP range requests).
- A release never changes. A new one becomes current only when all its files are up and checked; going back is one change
  of `latest.json`.
- Another format gets another folder (`v2/`). Older apps go on reading `v1/`.

## Licence of the data

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The data is a derivative database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
