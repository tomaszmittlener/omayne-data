"""Places that somebody on foot or on a bike looks for, and where trails start, out of OpenStreetMap. See places/README.md for the format.

osmium export -f geojsonseq ... | python3 places.py read > europe.places
python3 places.py check OUT [PREVIOUS]                             fails when the files must not be published
python3 places.py test
The files themselves are made by `trails.py build`, which knows the ways of the trails.
"""
import json
import math
import os
import re
import sys
from collections import Counter

from trails import BASE, KNOWN, SIDE, files_of, inside, metres, pack_json, size, squares_of

MAGIC = b"OMP1"
SHOPS = {"supermarket", "convenience", "general", "bakery", "greengrocer", "bicycle"}
BEDS = {"camp_site", "caravan_site", "alpine_hut", "wilderness_hut", "hostel", "guest_house", "hotel", "motel", "chalet"}
NO_ROOF = {"public_transport", "bus_stop", "changing_rooms", "field_shelter", "smoking", "building"}  # not for walkers
KEPT = ("shelter_type", "backcountry", "tents", "capacity", "fireplace", "bench", "drinking_water", "toilets", "shower", "power_supply", "fee", "charge", "reservation",
        "access", "opening_hours", "seasonal", "intermittent", "man_made", "natural", "amenity", "supervised", "surface", "description")
ALSO = {"website": ("website", "contact:website", "url"), "phone": ("phone", "contact:phone", "contact:mobile", "mobile")}
LONGEST = 200  # letters of one value
SAME = 40  # metres: ends of trails at one signpost
GAP = 250  # metres: a hole in the drawing of a trail, not two ends


def sort(tags):
    """What a thing is for the app, or None. `?` is a roof about which nobody wrote more: perhaps the one of a bus stop."""
    if tags.get("access") in ("private", "no") or "yes" in (tags.get("disused"), tags.get("abandoned"), tags.get("ruins")):
        return None
    amenity, water = tags.get("amenity"), tags.get("drinking_water")
    if tags.get("shop") in SHOPS:
        return tags["shop"]
    if amenity == "bicycle_repair_station":
        return amenity
    if tags.get("railway") in ("station", "halt"):
        return None if tags.get("station") in ("subway", "light_rail", "monorail", "funicular", "miniature") or tags.get("usage") == "tourism" else "train_station"
    if amenity in ("bus_station", "ferry_terminal", "toilets", "shower"):
        return amenity
    if tags.get("leisure") in ("bathing_place", "swimming_area"):
        return "bathing_place"
    if tags.get("natural") == "beach":
        return "beach"
    if tags.get("tourism") in BEDS:
        return tags["tourism"]
    if amenity == "shelter":
        kind = tags.get("shelter_type")
        if kind in NO_ROOF or "public_transport" in tags or tags.get("highway") or tags.get("bus") == "yes":
            return None
        return "wilderness_hut" if kind == "basic_hut" else "shelter" if kind else "?"
    if water == "no":
        return None
    if amenity in ("drinking_water", "water_point") or water == "yes" and (amenity == "fountain" or tags.get("man_made") in ("water_tap", "water_well") or tags.get("natural") == "spring"):
        return "drinking_water"
    return "spring" if tags.get("natural") == "spring" else None


def details(what, tags):
    """What somebody wrote about it, as it stands there."""
    its = {k: tags[k] for k in KEPT if tags.get(k)}
    for k, names in ALSO.items():
        if value := next(filter(None, map(tags.get, names)), None):
            its[k] = value
    if what != "drinking_water":  # only there they say where the water comes from
        for k in ("man_made", "natural", "amenity"):
            its.pop(k, None)
    elif its.get("amenity") in ("drinking_water", "water_point"):
        del its["amenity"]
    if len(its.get("description", "")) > LONGEST:
        its["description"] = its["description"][:LONGEST - 1].rsplit(" ", 1)[0] + "\u2026"
    return {k: v for k, v in its.items() if len(v) <= LONGEST}


def cell(x, y):
    """Squares of about 35 m in the middle of Europe."""
    return x // 50, y // 32


def read(lines):
    """Out of GeoJSON, one thing in each line: [sort, longitude, latitude, name, details]."""
    roofs, stops = [], set()
    for line in lines:
        thing = json.loads(line.strip("\x1e\n"))
        tags, shape = thing["properties"], thing["geometry"]
        if shape["type"] == "Point":
            lon, lat = shape["coordinates"]
        else:
            lon, lat = inside(max((area[0] for area in ([shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"])), key=size))
        x, y = round(lon * 100_000), round(lat * 100_000)
        if tags.get("highway") == "bus_stop":
            stops.add(cell(x, y))
        what = sort(tags)
        if not what:
            continue
        name = tags.get("name") or ""
        if name and not re.search(r"[A-Za-z\u00c0-\u024f]", name):
            name = tags.get("name:en") or tags.get("int_name") or tags.get("name:latin") or name
        if what == "?":
            roofs.append(["shelter", x, y, name, details("shelter", tags)])
        else:
            yield [what, x, y, name, details(what, tags)]
    for roof in roofs:
        a, b = cell(roof[1], roof[2])
        if not any((a + i, b + j) in stops for i in (-1, 0, 1) for j in (-1, 0, 1)):
            yield roof


def far(a, b):
    return math.hypot((a[0] - b[0]) * math.cos(math.radians(a[1] / 1e5)), a[1] - b[1]) * 1.11195


def ends(its, ways):
    """Where a trail starts and where it ends. A round one has one place: where its list of ways begins."""
    count = Counter()
    for way in its:
        p = ways[way]
        count.update([(p[0], p[1]), (p[-2], p[-1])])
    loose = {p for p, n in count.items() if n == 1}
    for way in its:
        if not loose:
            break
        p = ways[way]
        loose -= loose.intersection(zip(p[2:-2:2], p[3:-2:2]))  # it joins another one half way
    loose = sorted(loose)[:400]
    # ponytail: every pair is compared, so a trail in more than 400 pieces is judged by its west
    for _, a, b in sorted((far(a, b), a, b) for i, a in enumerate(loose) for b in loose[i + 1:] if abs(a[1] - b[1]) < GAP and far(a, b) < GAP):
        if a in loose and b in loose:
            loose.remove(a)
            loose.remove(b)
    if len(loose) > 2:  # side ways and holes: the ends are those farthest from each other
        loose = list(max(((a, b) for i, a in enumerate(loose) for b in loose[i + 1:]), key=lambda pair: far(*pair)))
    if loose:
        return loose
    first = ways[its[0]]
    head, tail = (first[0], first[1]), (first[-2], first[-1])
    after = ways[its[1]] if len(its) > 1 else ()
    return [tail if len(after) and head in ((after[0], after[1]), (after[-2], after[-1])) and head != tail and tail not in ((after[0], after[1]), (after[-2], after[-1])) else head]


def starts(listed, ways):
    """{"l": place, "r": trails that start or end there}. A trail that goes on in another relation does not end where that one begins."""
    parents = {}
    for route, (_, _, parts) in listed.items():
        for part in parts:
            parents.setdefault(part, set()).add(route)
    groups, near = [], {}
    for route, (tags, members, _) in sorted(listed.items()):
        its = list(dict.fromkeys(way for way, share in members if share and way in ways))
        if not its or sum(metres(ways[way]) for way in its) < 1000:
            continue
        for end in ends(its, ways):
            a, b = cell(*end)
            group = next((g for i in (-1, 0, 1) for j in (-1, 0, 1) for g in near.get((a + i, b + j), ()) if far(g[0], end) < SAME), None)
            if group is None:
                group = (end, [])
                groups.append(group)
                near.setdefault((a, b), []).append(group)
            if route not in group[1]:
                group[1].append(route)

    def goes_on(one, other):
        a, b = listed[one][0], listed[other][0]
        mark = lambda tags: (tags.get("route"), tags.get("osmc:symbol") or tags.get("colour"))
        return mark(a) == mark(b) and (a.get("name") and a.get("name") == b.get("name") or a.get("ref") and a.get("ref") == b.get("ref") or parents.get(one, set()) & parents.get(other, set()))

    for place, its in groups:
        real = [r for r in its if not any(r != s and goes_on(r, s) for s in its)]
        if real:
            yield {"l": list(place), "r": [{"id": r, "tags": {k: v for k, v in listed[r][0].items() if k in ("route", "name", "ref", "colour", "osmc:symbol")}} for r in real]}


def write(folder, release, found, listed, ways):
    side = round(SIDE * 100_000)
    squares, counts, seen = {}, Counter(), {}
    for what, x, y, name, about in sorted(found, key=lambda place: place[:4]):
        if name:  # drawn as a house and once more as a point in it
            twins = seen.setdefault((what, name), {}).setdefault((x // 400, y // 400), [])
            twin = next((twin for twin in twins if far((x, y), twin[0]) < 60), None)
            if twin:
                twin[1].update({**about, **twin[1]})
                continue
            twins.append(((x, y), about))
        its = squares.setdefault((x // side, y // side), {}).setdefault("places", {}).setdefault(what, {"l": [], "n": [], "d": {}})
        its["d"][str(len(its["n"]))] = about
        its["l"] += [x, y]
        its["n"].append(name)
        counts[what] += 1
    for content in squares.values():
        for its in content["places"].values():
            its["d"] = {i: about for i, about in its["d"].items() if about}
            if not its["d"]:
                del its["d"]
    for start in starts(listed, ways):
        squares.setdefault((start["l"][0] // side, start["l"][1] // side), {}).setdefault("starts", []).append(start)
        counts["start"] += 1
    index = files_of(folder, "places", MAGIC, {square: pack_json(content) for square, content in squares.items()})
    with open(os.path.join(folder, "places.json"), "w") as f:
        json.dump({"release": release, "base": BASE + release + "/", "counts": counts, "files": index}, f, separators=(",", ":"))


def check(folder, previous=None, known=KNOWN):
    latest = json.load(open(os.path.join(folder, "places.json")))
    here = {}
    for file, about in latest["files"].items():
        path = os.path.join(folder, file + ".places")
        assert os.path.getsize(path) == about["size"], file
        for square, content in squares_of(path, MAGIC):
            here[square] = (sum(len(its["n"]) for its in content.get("places", {}).values()), len(content.get("starts", ())))
            assert all(len(its["l"]) == 2 * len(its["n"]) for its in content.get("places", {}).values()), square
            assert all(int(i) < len(its["n"]) for its in content.get("places", {}).values() for i in its.get("d", ())), square
    for square in known:
        assert here.get(square, (0, 0))[0] >= 50 and here[square][1] >= 10, f"{here.get(square)} places and starts in {square}"
    for what, count in (previous or {}).get("counts", {}).items():
        assert latest["counts"].get(what, 0) >= count * 0.9, f"{what}: {latest['counts'].get(what, 0)}, {count} before"
    print(f"{len(here)} squares, {sum(f['size'] for f in latest['files'].values()) / 1e6:.1f} MB, {latest['counts']}")


def test():
    import array
    import tempfile
    line = lambda *p: array.array("i", [v for x, y in p for v in (x, y)])
    # Named by their ends on a grid of 1000 (about 1 km); trail 1 has a side way at its middle and a hole of 100 m.
    ways = {1: line((0, 0), (1000, 0), (2000, 0)), 2: line((2100, 0), (4000, 0)), 3: line((1000, 0), (1000, 900)),
            4: line((0, 0), (0, 2000)), 5: line((0, 2000), (0, 5000)), 6: line((9000, 0), (9000, 1000), (9900, 1000)), 7: line((9900, 1000), (9900, 0), (9000, 0))}
    assert sorted(ends([1, 2, 3], ways)) == [(0, 0), (4000, 0)] and ends([6, 7], ways) == [(9000, 0)] and sorted(ends([4, 5], ways)) == [(0, 0), (0, 5000)]
    red, blue = {"route": "hiking", "osmc:symbol": "red:white:red_bar"}, {"route": "hiking", "osmc:symbol": "blue:white:blue_bar"}
    whole = lambda *its: [(way, 1) for way in its]
    listed = {1: (red | {"name": "A"}, whole(1, 2) + [(3, 0)], []), 2: (blue | {"name": "Long 1", "network": "x"}, whole(4), []), 3: (blue | {"name": "Long 2"}, whole(5), []), 4: (blue | {"name": "Long"}, [], [2, 3])}
    found = {tuple(s["l"]): [r["id"] for r in s["r"]] for s in starts(listed, ways)}
    assert found == {(0, 0): [1, 2], (4000, 0): [1], (0, 5000): [3]}, found
    del listed[4]  # two trails that only meet
    assert {tuple(s["l"]): [r["id"] for r in s["r"]] for s in starts(listed, ways)}[(0, 2000)] == [2, 3]
    assert [sort(t) for t in ({"shop": "bakery"}, {"shop": "florist"}, {"amenity": "shelter", "shelter_type": "public_transport"}, {"amenity": "shelter"}, {"amenity": "shelter", "shelter_type": "basic_hut"},
                              {"natural": "spring"}, {"natural": "spring", "drinking_water": "no"}, {"natural": "spring", "drinking_water": "yes"}, {"amenity": "fountain"}, {"tourism": "hotel", "access": "private"},
                              {"railway": "halt"}, {"railway": "station", "station": "subway"}, {"natural": "beach"}, {"amenity": "bicycle_repair_station"})] == ["bakery", None, None, "?", "wilderness_hut", "spring", None, "drinking_water", None, None, "train_station", None, "beach", "bicycle_repair_station"]
    assert details("shelter", {"amenity": "shelter", "fireplace": "yes", "contact:phone": "1", "url": "x" * 300, "name": "A"}) == {"fireplace": "yes", "phone": "1"}
    assert details("drinking_water", {"amenity": "drinking_water", "man_made": "water_tap"}) == {"man_made": "water_tap"}
    long = details("hotel", {"description": "word " * 90})["description"]
    assert len(long) <= LONGEST and long.endswith("word\u2026"), long
    thing = lambda lon, lat, **tags: json.dumps({"id": "n1", "properties": tags, "geometry": {"type": "Point", "coordinates": [lon, lat]}})
    got = list(read([thing(15.6, 50.8, amenity="shelter"), thing(15.7, 50.8, amenity="shelter"), thing(15.6002, 50.8001, highway="bus_stop"), thing(15.6, 50.8, shop="bakery", name="Αρτος", opening_hours="24/7", **{"name:en": "Bread"})]))
    assert got == [["bakery", 1560000, 5080000, "Bread", {"opening_hours": "24/7"}], ["shelter", 1570000, 5080000, "", {}]], got
    with tempfile.TemporaryDirectory() as folder:
        write(folder, "data-1", got + [["bakery", 1560010, 5080010, "Bread", {"phone": "1", "opening_hours": "off"}], ["bakery", 1561000, 5080000, "Bread", {}]], listed, ways)
        square = dict(squares_of(os.path.join(folder, "E15_N50.places"), MAGIC))[(62, 203)]
        assert square == {"places": {"bakery": {"l": [1560000, 5080000, 1561000, 5080000], "n": ["Bread", "Bread"], "d": {"0": {"opening_hours": "24/7", "phone": "1"}}}, "shelter": {"l": [1570000, 5080000], "n": [""]}}}, square
        assert json.load(open(os.path.join(folder, "places.json")))["counts"] == {"bakery": 2, "shelter": 1, "start": 4}
        check(folder, {"counts": {"start": 4}}, known=())
        for bad in (lambda: check(folder, {"counts": {"start": 9}}, known=()), lambda: check(folder)):
            try:
                bad()
            except AssertionError:
                continue
            raise SystemExit("a bad build passed")
    print("ok")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "read":
        for place in read(sys.stdin):
            print(json.dumps(place, ensure_ascii=False, separators=(",", ":")))
    elif command == "check":
        check(args[0], json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else None)
    else:
        test()
