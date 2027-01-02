# Places

What somebody on foot or on a bike looks for, and where marked trails start, out of OpenStreetMap. Europe for now. Made together with the trails, out of
the same extract and in the same release, but in files of their own: an app loads them only when somebody turns them on.

- `v1/latest.json` names the current release (`base`), its files with the size and the SHA-256 of the header, and how many of each kind there are (`counts`).
- A release holds one file for each square of 5 x 5 degrees, for example `E15_N50.places`. The header is that of the [trails](../README.md#format-1), with `OMP1`.

## Format 1

The JSON of a square of a quarter of a degree has two keys, each only when there is something:

- `places`: for each kind `l`, longitude and latitude in turns in 1/100000 of a degree, and `n`, the names in the same order, empty where there is none.
  In Latin letters when somebody wrote them down so. `d`, only when there is something, holds details: the number of the place in `n`, and its raw tags out of
  `shelter_type`, `backcountry`, `tents`, `capacity`, `fireplace`, `bench`, `drinking_water`, `toilets`, `shower`, `power_supply`, `fee`, `charge`, `reservation`, `access`,
  `opening_hours`, `seasonal`, `intermittent`, `supervised`, `surface`, `description`, `website` and `phone` (also from `contact:`), and for drinking water `man_made`,
  `natural` or `amenity`: where it comes from. No value is longer than 200 letters. A missing one means that nobody wrote it down, not "no".
- `starts`: `l`, a place, and `r`, the trails that start or end there, each with `id` and the raw `tags` (`route`, `name`, `ref`, `colour`, `osmc:symbol`).

| Kind | What |
|---|---|
| `drinking_water` | `amenity=drinking_water` or `water_point`; a fountain, tap, well or spring only when somebody wrote `drinking_water=yes` |
| `spring` | the other springs, but not those with `drinking_water=no` |
| `supermarket`, `convenience`, `general`, `bakery`, `greengrocer`, `bicycle` | `shop=` |
| `camp_site`, `caravan_site`, `alpine_hut`, `hostel`, `guest_house`, `hotel`, `motel`, `chalet` | `tourism=` |
| `wilderness_hut` | `tourism=wilderness_hut`, `shelter_type=basic_hut` |
| `shelter` | `amenity=shelter` that is not for a bus stop, animals, smokers or changing. One without `shelter_type` is left out when a bus stop is within about 50 m |
| `bicycle_repair_station` | a stand with tools and a pump |
| `train_station` | `railway=station` or `halt`, without the underground, trams and museum railways |
| `bus_station`, `ferry_terminal`, `toilets`, `shower` | `amenity=` |
| `bathing_place` | `leisure=bathing_place` or `swimming_area` |
| `beach` | `natural=beach` |

Private, closed and ruined ones are left out. An area is one place inside it. The same name twice within 60 m is there once.

A trail has two ends: the places where only one of its ways ends, those farthest from each other when there are more. Side ways (by their role) do not count,
and a hole of less than 250 m in the drawing is no end. A round trail has one place, where its list of ways begins. Two relations of one trail that meet
(the same mark, and the same name, number or parent) do not end there. Ends within 40 m of each other are one place. Trails shorter than 1 km, planned ones and
those between numbered crossings are left out.

## Licence of the data

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The files are a derivative database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
