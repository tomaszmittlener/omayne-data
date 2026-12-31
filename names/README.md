# Names

Names of places for the search of the Omayne app, out of OpenStreetMap: countries, cities, towns, villages, mountain huts, huts without a keeper,
castles, passes, peaks, glaciers, campsites, viewing towers, mountain ranges, national parks, springs, and marked trails, all only with a name. Europe for now.

- `v1/latest.json` names the current file (`url`), its `size` and `sha256`, its size when `unpacked`, and how many places of each kind it holds.
- The file is an SQLite database, packed with xz. `names.py` makes it, `.github/workflows/names.yml` runs it by hand.
- Its releases are called `names-...` and have nothing to do with those of the trails and of the heatmap. The last two stay.

## Format 1

`place`, in the order of `weight`, so the first rows that match are the best ones:

| Column | What |
|---|---|
| `id` | also the `rowid` in `word`; another one in every release |
| `kind` | `country`, `city`, `town`, `village`, `hut`, `bivouac`, `castle`, `pass`, `peak`, `glacier`, `camp`, `tower`, `range`, `park`, `spring`, `trail` |
| `x`, `y` | longitude, latitude in 1/100000 of a degree. Of an area: one place inside it. Of a trail: a place on it, half way |
| `weight` | how much it matters, 0 to 114: by kind, more with many people, or when Wikipedia or Wikidata knows it |
| `height` | metres, where somebody wrote it down |
| `country` | ISO 3166-1, two letters |
| `town` | `id` of the closest town, at most 40 km away. Not for places where people live |
| `name` | in Latin letters. Where the name has none: the English one, another one, or as it sounds (ICU) |
| `others` | one in each line: a language, a tab, a name. `local` is the name in its own letters, no language is one that is only looked for |

`trail` holds what the app needs to draw a trail, with the same `id`: `tags` (JSON, as in the files of the trails), `length` in metres, `routes` (relations
of OpenStreetMap, with a space between them; a long trail is often made of many) and `squares` (pairs of 16-bit numbers, little-endian: the squares of a
quarter of a degree where its ways are). Trails shorter than 1 km, planned ones and those between numbered crossings are left out.

`word` is an index of whole words (FTS5, no content) over all names, folded: small letters, no accents, and `ae`, `oe`, `ue` like `a`, `o`, `u`
(`fold` in `names.py`). It also holds the kind (`_hut`) and the square degrees (`_199_139` is 19 east, 49 north, plus 180 and 90).
`words.list` holds every word of three letters or more, one in each line, for mistakes in typing.

The same thing drawn twice is there once. The country is the one whose border goes around the place, so at a shore cut by the extract it can be missing.

## Licence of the data

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The file is a derivative database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
