"""Marked trails, and points that help to find the way, out of OpenStreetMap as small files for the Omayne app. See README.md for the format.

osmium export -f geojsonseq ... | python3 trails.py points > europe.points
python3 trails.py build OUT RELEASE europe.pbf asia.pbf ...        writes OUT/*.trails, OUT/latest.json, OUT/*.places and OUT/places.json (needs osmium, and europe.points and europe.places beside europe.pbf)
python3 trails.py check OUT [PREVIOUS]                             fails when the files must not be published
python3 trails.py test
"""
import array
import hashlib
import json
import lzma
import math
import os
import re
import struct
import subprocess
import sys
import zlib

SIDE = 0.25  # degrees, one square of the app
IN_FILE = 20  # squares on each side of a file: 5 degrees
ROUTES = {"hiking", "foot", "bicycle", "mtb"}
TAGS = ("route", "name", "ref", "network", "colour", "osmc:symbol")
# Other names of a trail, only for the search.
NAMES = ("name:en", "name:pl", "name:de", "name:fr", "name:es", "name:it", "name:cs", "int_name", "alt_name", "short_name", "official_name", "loc_name")
SIDEWAYS = {"alternative", "alternate", "excursion", "approach", "connection", "link"}  # do not make the trail longer
BASE = "https://github.com/tomaszmittlener/omayne-data/releases/download/"
MAGIC = b"OMT1"
ENTRY = struct.Struct("<iiII32s")  # x, y, offset in the file, length, SHA-256
# Squares with many painted trails: Karpacz, Zakopane, Brno.
KNOWN = ((62, 203), (79, 197), (66, 196))


def text(value):
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m[1], 16)), value)


SAC = ("hiking", "mountain_hiking", "demanding_mountain_hiking", "alpine_hiking", "demanding_alpine_hiking", "difficult_alpine_hiking")


def facts(tags):
    """What a walker should know about a way before going there. Nothing about a way that nobody described."""
    highway, found = tags.get("highway"), {}
    if highway == "via_ferrata":
        found["d"] = 7
    elif tags.get("sac_scale") in SAC:
        found["d"] = SAC.index(tags["sac_scale"]) + 1
    if highway == "ladder" or any(tags.get(k, "no") != "no" for k in ("safety_rope", "rungs", "ladder", "assisted_trail")):
        found["x"] = 1
    sign = tags.get("oneway:foot")
    # Signs of streets are for cars, and those of trails for bicycles are for bicycles.
    if sign is None and highway in ("path", "footway", "steps", "via_ferrata") and tags.get("bicycle") not in ("yes", "designated"):
        sign = tags.get("oneway")
    if sign in ("yes", "true", "1", "-1"):
        found["o"] = -1 if sign == "-1" else 1
    return found


def read(lines, routes, ways, about, listed):
    """Adds the routes and the ways of one continent, and to `listed` what the search has to know. A trail over a border is in two of them, each with its own part of the ways."""
    count = 0
    for line in lines:
        if line[0] == "r":
            fields = line.rstrip("\n").split(" ")
            tags = next((f[1:] for f in fields if f[0] == "T"), "")
            tags = {text(k): text(v) for k, v in (t.split("=", 1) for t in tags.split(",") if t)}
            if tags.get("type") not in ("route", "superroute") or tags.get("route") not in ROUTES or tags.get("state") in ("proposed", "abandoned", "disused", "removed"):
                continue
            route = int(fields[0][1:])
            members = [m.split("@", 1) for m in next((f[1:] for f in fields if f[0] == "M"), "").split(",") if m]
            keep = {k: tags[k] for k in TAGS if tags.get(k)}
            # The signs between two numbered crossings, as in the Netherlands, are no trail that somebody looks for.
            if (tags.get("name") or tags.get("ref")) and tags.get("network:type") != "node_network" and not re.fullmatch(r"[\d\W]*", tags.get("name") or tags["ref"]):
                listed[route] = (keep | {k: tags[k] for k in NAMES if tags.get(k)} | ({"known": "yes"} if tags.get("wikidata") or tags.get("wikipedia") else {}),
                                 [(int(m[0][1:]), 0 if role in SIDEWAYS else 0.5 if role in ("forward", "backward") else 1) for m in members if m[0][0] == "w" for role in [text(m[1]) if len(m) > 1 else ""]],
                                 [int(m[0][1:]) for m in members if m[0][0] == "r"])
            if tags["type"] == "superroute":
                continue
            count += 1
            routes[route] = (keep, [int(m[0][1:]) for m in members if m[0][0] == "w"])
        elif line[0] == "w":
            fields = line.rstrip("\n").split(" ")
            points = array.array("i")
            for x, y in re.findall(r"x(-?[\d.]+)y(-?[\d.]+)", next((f for f in fields if f[0] == "N"), "")):
                point = (round(float(x) * 100_000), round(float(y) * 100_000))
                if tuple(points[-2:]) != point:
                    points.extend(point)
            way = int(fields[0][1:])
            tags = next((f[1:] for f in fields if f[0] == "T"), "")
            known = facts({text(k): text(v) for k, v in (t.split("=", 1) for t in tags.split(",") if t)})
            if known:
                about[way] = known
            if len(points) >= 4 and len(points) > len(ways.get(way, ())):
                ways[way] = points
    return count


def kind(tags):
    """What a thing is for the app, or None. Closed and ruined huts would lead somebody into the night without a roof."""
    if tags.get("natural") == "glacier":
        return "glacier" if tags.get("name") else None
    if tags.get("historic") == "castle":
        return "castle"
    if tags.get("access") in ("private", "no") or "yes" in (tags.get("disused"), tags.get("abandoned"), tags.get("ruins")):
        return None
    if tags.get("natural") == "spring":
        return "spring"
    if tags.get("tourism") == "alpine_hut":
        return "hut"
    if tags.get("tourism") == "wilderness_hut" or tags.get("shelter_type") == "basic_hut":
        return "bivouac"
    return "tower" if "observation" in tags.get("tower:type", "") else None


def size(ring):
    """Square degrees."""
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2


def inside(ring):
    """A place in the middle of an area and never beside it: half way along the longest piece of a line from west to east."""
    lats = [p[1] for p in ring]
    lat = (min(lats) + max(lats)) / 2
    cuts = sorted(a[0] + (lat - a[1]) / (b[1] - a[1]) * (b[0] - a[0]) for a, b in zip(ring, ring[1:]) if (a[1] > lat) != (b[1] > lat))
    pieces = list(zip(cuts[::2], cuts[1::2]))
    west, east = max(pieces, key=lambda p: p[1] - p[0]) if pieces else (ring[0][0],) * 2
    return (west + east) / 2, lat


def points(lines):
    """Out of GeoJSON, one thing in each line: (id, what the app gets)."""
    for line in lines:
        thing = json.loads(line.strip("\x1e\n"))
        tags, shape = thing["properties"], thing["geometry"]
        what = kind(tags)
        if not what:
            continue
        keep = {k: tags[k] for k in ("name", "ele") if tags.get(k)}
        if what == "spring":
            keep |= {k: tags[k] for k in ("drinking_water", "intermittent", "seasonal") if tags.get(k)}
            if tags.get("amenity") == "drinking_water":
                keep["drinking_water"] = "yes"
        if "name" in keep and not re.search(r"[A-Za-z\u00c0-\u024f]", keep["name"]):
            latin = tags.get("name:en") or tags.get("int_name") or tags.get("name:latin")
            if latin:
                keep["latin"] = latin
        if tags.get("wikidata") or tags.get("wikipedia"):
            keep["known"] = "yes"
        if shape["type"] == "Point":
            lon, lat = shape["coordinates"]
        else:
            areas = [shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"]
            rings = [area[0] for area in areas]
            lon, lat = inside(max(rings, key=size))
            if what == "glacier":
                keep["ha"] = str(round(sum(map(size, rings)) * math.cos(math.radians(lat)) * 111.195 ** 2 * 100))
        yield str(thing["id"]), {"k": what, "l": [round(lon * 100_000), round(lat * 100_000)], "t": keep}


def touched(points):
    """Squares that a line goes through, or a little more: those around each of its pieces."""
    side = round(SIDE * 100_000)
    found = set()
    for i in range(0, len(points) - 2, 2):
        xs, ys = sorted((points[i], points[i + 2])), sorted((points[i + 1], points[i + 3]))
        for x in range(xs[0] // side, xs[1] // side + 1):
            for y in range(ys[0] // side, ys[1] // side + 1):
                found.add((x, y))
    return found


def name(x, y):
    def part(n, plus, minus):
        n = n // IN_FILE * 5
        return f"{plus if n >= 0 else minus}{abs(n)}"
    return f"{part(x, 'E', 'W')}_{part(y, 'N', 'S')}"


def pack(square, routes, ways, about, spots=()):
    """One square: raw deflate of JSON. `l` is longitude, latitude in 1/100000 of a degree, then the steps to the next points."""
    used = sorted({r for _, on in square for r in on})
    place = {r: i for i, r in enumerate(used)}
    out = {"routes": [{"id": r, "tags": routes[r][0]} for r in used], "ways": []}
    for way, on in sorted(square):
        p = ways[way]
        line = list(p[:2]) + [p[i] - p[i - 2] for i in range(2, len(p))]
        out["ways"].append({"i": way, "r": sorted(place[r] for r in on), "l": line} | about.get(way, {}))
    if spots:
        out["points"] = spots
    return pack_json(out)


def pack_json(content):
    raw = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    return squeeze.compress(raw) + squeeze.flush()


def files_of(folder, kind, magic, squares):
    """Writes the packed squares into files of 5 degrees, and says what `latest.json` has to know about them. Empties `squares`."""
    files, index = {}, {}
    for square in sorted(squares):
        files.setdefault(name(*square), []).append(square)
    for file, its in files.items():
        at = len(magic) + 4 + ENTRY.size * len(its)
        head, body = magic + struct.pack("<I", len(its)), []
        for square in its:
            data = squares.pop(square)
            head += ENTRY.pack(*square, at, len(data), hashlib.sha256(data).digest())
            body.append(data)
            at += len(data)
        with open(os.path.join(folder, f"{file}.{kind}"), "wb") as f:
            f.write(head + b"".join(body))
        index[file] = {"size": at, "header": hashlib.sha256(head).hexdigest()}
    return index


def metres(points):
    return sum(math.hypot((points[i + 2] - points[i]) * math.cos(math.radians(points[i + 1] / 1e5)), points[i + 3] - points[i + 1]) for i in range(0, len(points) - 2, 2)) * 1.11195


def trails(listed, ways, cover):
    """The trails with a name, for the search: how long, where, and which routes they are made of. A long one is often only a list of its parts."""
    def parts(route, seen):
        if route in listed and route not in seen:
            seen.append(route)
            for part in listed[route][2]:
                parts(part, seen)
        return seen
    long = {}
    for route, (tags, _, _) in sorted(listed.items()):
        its = [r for r in parts(route, []) if r in cover]
        members = {}
        for part in its:
            for way, share in listed[part][1]:
                if way in ways and way not in members:
                    if way not in long:
                        long[way] = metres(ways[way])
                    members[way] = long[way] * share
        total, along = sum(members.values()), 0
        if total < 1000:
            continue
        for way, length in members.items():
            along += length
            if along >= total / 2:
                break
        middle = len(ways[way]) // 4 * 2  # half of its points
        yield {"i": route, "r": its, "m": round(total), "x": ways[way][middle], "y": ways[way][middle + 1], "q": sorted(set().union(*(cover[r] for r in its))), "t": tags}


def write(folder, release, routes, ways, about, counts, spots={}, listed={}):
    on = {}
    for route, (_, members) in routes.items():
        for way in members:
            if way in ways:
                its = on.setdefault(way, [])
                if not its or its[-1] != route:  # a list, because a set for each of the ways of the world is too big
                    its.append(route)
    for way, known in about.items():
        if known.get("d") == 7 and way in ways:  # a via ferrata is on the map also when no marked trail leads over it
            on.setdefault(way, [])
    squares = {}
    for way, its in on.items():
        for square in touched(ways[way]):
            squares.setdefault(square, []).append((way, its))
    near, kinds, side = {}, {}, round(SIDE * 100_000)
    for _, spot in sorted(spots.items()):
        near.setdefault((spot["l"][0] // side, spot["l"][1] // side), []).append(spot)
        kinds[spot["k"]] = kinds.get(spot["k"], 0) + 1
    cover = {}
    for square, its in squares.items():
        for _, crossing in its:
            for route in crossing:
                cover.setdefault(route, set()).add(square)
    many, path = 0, os.path.join(folder, "trails.list.xz")
    with lzma.open(path, "wt", encoding="utf-8", preset=6) as f:
        for trail in trails(listed, ways, cover):
            f.write(json.dumps(trail, ensure_ascii=False, separators=(",", ":")) + "\n")
            many += 1
    with open(path, "rb") as f:
        about_list = {"trails": many, "size": os.path.getsize(path), "sha256": hashlib.sha256(f.read()).hexdigest()}
    index = files_of(folder, "trails", MAGIC, {square: pack(squares.get(square, []), routes, ways, about, near.get(square, ())) for square in squares.keys() | near.keys()})
    told = {what: sum(what in about[way] and (what != "d" or about[way]["d"] > 3) for way in on if way in about) for what in "dxo"}
    latest = {"release": release, "base": BASE + release + "/", "routes": counts, "points": kinds, "facts": told, "list": about_list, "files": index}
    with open(os.path.join(folder, "latest.json"), "w") as f:
        json.dump(latest, f, separators=(",", ":"))


def squares_of(path, magic=MAGIC):
    with open(path, "rb") as f:
        data = f.read()
    assert data[:4] == magic
    for i in range(struct.unpack_from("<I", data, 4)[0]):
        x, y, at, length, digest = ENTRY.unpack_from(data, 8 + i * ENTRY.size)
        part = data[at:at + length]
        assert hashlib.sha256(part).digest() == digest, (path, x, y)
        yield (x, y), json.loads(zlib.decompress(part, -15))


def check(folder, previous=None, known=KNOWN):
    latest = json.load(open(os.path.join(folder, "latest.json")))
    painted, spots = {}, {}
    for file, about in latest["files"].items():
        path = os.path.join(folder, file + ".trails")
        assert os.path.getsize(path) == about["size"], file
        for square, content in squares_of(path):
            painted[square] = sum("osmc:symbol" in r["tags"] for r in content["routes"])
            spots[square] = len(content.get("points", ()))
    for square in known:
        assert painted.get(square, 0) >= 10, f"only {painted.get(square, 0)} painted trails in {square}"
        assert spots[square] >= 10, f"only {spots[square]} points in {square}"
    with open(os.path.join(folder, "trails.list.xz"), "rb") as f:
        assert hashlib.sha256(f.read()).hexdigest() == latest["list"]["sha256"], "another list"
    assert latest["list"]["trails"] >= (previous or {}).get("list", {}).get("trails", 0) * 0.95, latest["list"]
    assert len(latest["files"]) < 1000, "more files than a release of GitHub can hold"
    assert latest["routes"], "no part of the world"
    assert not known or all(latest["facts"].values()), latest["facts"]
    before = previous or {"routes": {}}
    # A part that failed never gets here, because the job builds only when all of its parts are there. So a missing one was taken out on purpose.
    gone = before["routes"].keys() - latest["routes"].keys()
    if gone:
        print("left out:", *sorted(gone))
    for what in ("routes",) if gone else ("routes", "points", "facts"):  # points are counted for all parts together
        for part, count in before.get(what, {}).items():
            now = latest[what].get(part, 0)
            assert part in gone or now >= count * 0.95, f"{part}: {now} {what}, {count} before"
    print(f"{len(painted)} squares, {len(latest['files'])} files, {sum(f['size'] for f in latest['files'].values()) / 1e6:.1f} MB, {latest['routes']}, {latest['points']}, {latest['facts']}, {latest['list']}")


def test():
    import tempfile
    one = ["n1 v1 x1y1\n", "w10 v1 Tname=a%20%b,highway=path,sac_scale=demanding_alpine_hiking,safety_rope=yes,oneway=yes Nn1x15.6y50.8,n2x15.7y50.8,n3x15.8y50.8\n", "w11 v1 T Nn3x15.8y50.8,n9xy\n",
           "r1 v1 Ttype=route,route=hiking,osmc:symbol=red:white:red_bar,name=G%142%ówny%20%Szlak,note=x Mw10@,w11@main,w12@,n1@\n",
           "r2 v1 Ttype=route,route=bus Mw10@\n", "r3 v1 Ttype=superroute,route=hiking,ref=E3,name:pl=Długi Mr1@,r3@\n", "r4 v1 Ttype=route,route=hiking,name=12-7 Mw10@\n", "r5 v1 Ttype=route,route=hiking,name=Plan,state=proposed Mw10@\n"]
    assert [facts(t) for t in ({"highway": "path"}, {"highway": "path", "oneway": "yes", "bicycle": "designated"}, {"highway": "residential", "oneway": "yes"}, {"highway": "path", "oneway": "yes", "oneway:foot": "no"},
                               {"highway": "track", "oneway:foot": "-1", "ladder": "no"}, {"highway": "via_ferrata", "rungs": "yes"})] == [{}, {}, {}, {}, {"o": -1}, {"d": 7, "x": 1}]
    one.append("w13 v1 Thighway=via_ferrata Nn1x15.6y50.8,n2x15.7y50.8\n")  # on no trail
    two = ["w12 v1 T Nn3x15.8y50.8,n4x15.8y51.1\n", one[3]]
    routes, ways, about, listed = {}, {}, {}, {}
    assert (read(one, routes, ways, about, listed), read(two, routes, ways, about, listed)) == (2, 1)
    assert set(ways) == {10, 12, 13} and routes[1] == ({"route": "hiking", "name": "Główny Szlak", "osmc:symbol": "red:white:red_bar"}, [10, 11, 12])
    assert (name(62, 203), name(-1, -1), name(-20, 0)) == ("E15_N50", "W5_S5", "W5_N0")
    def thing(i, shape, **tags):
        return "\x1e" + json.dumps({"id": i, "properties": tags, "geometry": {"type": "Polygon" if isinstance(shape[0], list) else "Point", "coordinates": shape}}) + "\n"
    # A glacier like a horseshoe: its middle is on the rock between the arms.
    horseshoe = [[[10, 46], [10.03, 46], [10.03, 46.03], [10.02, 46.03], [10.02, 46.01], [10.005, 46.01], [10.005, 46.03], [10, 46.03], [10, 46]]]
    found = dict(points([thing("n1", [15.6, 50.8], natural="spring", amenity="drinking_water", note="x"), thing("n2", [15.6, 50.8], tourism="alpine_hut", access="private"),
                         thing("n3", [139.0, 35.2], historic="castle", name="小田原城", wikidata="Q1", **{"name:en": "Odawara Castle"}), thing("a4", horseshoe, natural="glacier", name="Ferner"),
                         thing("a5", horseshoe, natural="glacier"), thing("n6", [15.6, 50.8], **{"tower:type": "observation;communication"}), thing("n7", [1, 1], man_made="tower")]))
    assert found["n1"] == {"k": "spring", "l": [1560000, 5080000], "t": {"drinking_water": "yes"}} and set(found) == {"n1", "n3", "a4", "n6"}
    assert found["n3"]["t"] == {"name": "小田原城", "latin": "Odawara Castle", "known": "yes"} and found["n6"]["k"] == "tower"
    assert found["a4"]["l"] == [1002500, 4601500] and 500 < int(found["a4"]["t"]["ha"]) < 700, found["a4"]
    spots = found
    with tempfile.TemporaryDirectory() as folder:
        write(folder, "data-1", routes, ways, about, {"a": 1}, spots, listed)
        with lzma.open(os.path.join(folder, "trails.list.xz"), "rt", encoding="utf-8") as f:
            its = [json.loads(line) for line in f]
        assert [(t["i"], t["r"], t["t"].get("name:pl")) for t in its] == [(1, [1], None), (3, [1], "Długi")] and [62, 203] in its[0]["q"] and its[1]["t"]["ref"] == "E3"
        assert 47_000 < its[0]["m"] < 48_000 and its[0]["m"] == its[1]["m"] and (its[0]["x"], its[0]["y"]) == (1580000, 5110000), its
        found = dict(squares_of(os.path.join(folder, "E15_N50.trails")))
        assert [w["i"] for w in found[(62, 203)]["ways"]] == [10, 13] and [w["i"] for w in found[(63, 203)]["ways"]] == [10, 12]
        assert found[(63, 203)]["ways"][0] == {"i": 10, "r": [0, 1], "l": [1560000, 5080000, 10000, 0, 10000, 0], "d": 5, "x": 1, "o": 1} and found[(62, 203)]["ways"][1]["r"] == []
        assert found[(63, 204)]["ways"][0]["i"] == 12 and (62, 202) not in found  # no trails there
        assert [p["k"] for p in found[(62, 203)]["points"]] == ["spring", "tower"] and "points" not in found[(63, 204)]
        assert dict(squares_of(os.path.join(folder, "E135_N35.trails")))[(556, 140)] == {"routes": [], "ways": [], "points": [spots["n3"]]}  # no trails, but a castle
        assert json.load(open(os.path.join(folder, "latest.json")))["facts"] == {"d": 2, "x": 1, "o": 1}
        check(folder, {"routes": {"a": 1}}, known=())
        check(folder, {"routes": {"a": 1, "b": 9}, "points": {"spring": 9}}, known=())  # b was taken out
        for bad in (lambda: check(folder, {"routes": {"a": 2}}, known=()), lambda: check(folder, {"routes": {"a": 1}, "points": {"spring": 2}}, known=()), lambda: check(folder, {"routes": {"a": 2, "b": 9}}, known=()), lambda: check(folder)):
            try:
                bad()
            except AssertionError:
                continue
            raise SystemExit("a bad build passed")
    print("ok")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "build":
        import places
        routes, ways, about, counts, spots, listed, found = {}, {}, {}, {}, {}, {}, []
        for path in args[2:]:
            opl = subprocess.Popen(["osmium", "cat", "--no-progress", "-f", "opl,locations_on_ways=true", "-o", "-", path], stdout=subprocess.PIPE, encoding="utf-8")
            counts[os.path.basename(path).removesuffix(".pbf")] = read(opl.stdout, routes, ways, about, listed)
            assert opl.wait() == 0, path
            with open(path.removesuffix(".pbf") + ".points") as f:
                spots.update(json.loads(line) for line in f)
            with open(path.removesuffix(".pbf") + ".places") as f:
                found += map(json.loads, f)
            print(path, len(routes), "routes", len(ways), "ways", len(spots), "points", flush=True)
        write(args[0], args[1], routes, ways, about, counts, spots, listed)
        places.write(args[0], args[1], found, listed, ways)
    elif command == "points":
        for point in points(sys.stdin):
            print(json.dumps(point, ensure_ascii=False, separators=(",", ":")))
    elif command == "check":
        check(args[0], json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else None)
    else:
        test()
