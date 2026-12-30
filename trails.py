"""Marked trails out of OpenStreetMap as small files for the Omayne app. See README.md for the format.

python3 trails.py build OUT RELEASE country.opl:country.poly ...   writes OUT/*.trails and OUT/latest.json
python3 trails.py check OUT [PREVIOUS]                             fails when the files must not be published
python3 trails.py test
"""
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib

SIDE = 0.25  # degrees, one square of the app
IN_FILE = 20  # squares on each side of a file: 5 degrees
ROUTES = {"hiking", "foot", "bicycle", "mtb"}
TAGS = ("route", "name", "ref", "network", "colour", "osmc:symbol")
BASE = "https://github.com/tomaszmittlener/omayne-data/releases/download/"
MAGIC = b"OMT1"
ENTRY = struct.Struct("<iiII32s")  # x, y, offset in the file, length, SHA-256
# Squares with many painted trails: Karpacz, Zakopane, Brno.
KNOWN = ((62, 203), (79, 197), (66, 196))


def text(value):
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m[1], 16)), value)


def read(lines, routes, ways):
    """Adds the routes and the ways of one country. A trail over a border is in two countries, each with its own part of the ways."""
    count = 0
    for line in lines:
        if line[0] == "r":
            fields = line.rstrip("\n").split(" ")
            tags = next((f[1:] for f in fields if f[0] == "T"), "")
            tags = {text(k): text(v) for k, v in (t.split("=", 1) for t in tags.split(",") if t)}
            if tags.get("type") != "route" or tags.get("route") not in ROUTES:
                continue
            count += 1
            members = next((f[1:] for f in fields if f[0] == "M"), "")
            routes[int(fields[0][1:])] = ({k: tags[k] for k in TAGS if tags.get(k)},
                                          [int(m[1:].split("@", 1)[0]) for m in members.split(",") if m.startswith("w")])
        elif line[0] == "w":
            fields = line.rstrip("\n").split(" ")
            points = array.array("i")
            for x, y in re.findall(r"x(-?[\d.]+)y(-?[\d.]+)", next((f for f in fields if f[0] == "N"), "")):
                point = (round(float(x) * 100_000), round(float(y) * 100_000))
                if tuple(points[-2:]) != point:
                    points.extend(point)
            way = int(fields[0][1:])
            if len(points) >= 4 and len(points) > len(ways.get(way, ())):
                ways[way] = points
    return count


def polygons(lines):
    """Rings of a .poly file, with True for a hole."""
    rings, ring = [], None
    for line in list(lines)[1:]:
        words = line.split()
        if ring is None:
            if words and words[0] != "END":
                ring = []
                rings.append((words[0].startswith("!"), ring))
        elif words[0] == "END":
            ring = None
        else:
            ring.append((float(words[0]), float(words[1])))
    return rings


def inside(rings, x, y):
    def within(ring):
        odd = False
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                odd = not odd
        return odd
    return any(within(r) for hole, r in rings if not hole) and not any(within(r) for hole, r in rings if hole)


def covered(countries):
    """Squares of which a quarter or more lies in the countries, and whether all of it does. Beyond the border the trails are missing until the
    neighbour is here too."""
    squares = {}
    steps = [i / 5 for i in range(6)]
    for rings in countries:
        xs, ys = zip(*(p for hole, ring in rings if not hole for p in ring))
        for x in range(math.floor(min(xs) / SIDE), math.floor(max(xs) / SIDE) + 1):
            for y in range(math.floor(min(ys) / SIDE), math.floor(max(ys) / SIDE) + 1):
                if (x, y) not in squares:
                    share = sum(any(inside(c, (x + a) * SIDE, (y + b) * SIDE) for c in countries) for a in steps for b in steps) / len(steps) ** 2
                    if share >= 0.25:
                        squares[x, y] = share == 1
    return squares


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


def pack(square, routes, ways):
    """One square: raw deflate of JSON. `l` is longitude, latitude in 1/100000 of a degree, then the steps to the next points."""
    used = sorted({r for _, on in square for r in on})
    place = {r: i for i, r in enumerate(used)}
    out = {"routes": [{"id": r, "tags": routes[r][0]} for r in used], "ways": []}
    for way, on in sorted(square):
        p = ways[way]
        line = list(p[:2]) + [p[i] - p[i - 2] for i in range(2, len(p))]
        out["ways"].append({"i": way, "r": sorted(place[r] for r in on), "l": line})
    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    return squeeze.compress(raw) + squeeze.flush()


def write(folder, release, routes, ways, area, countries):
    on = {}
    for route, (_, members) in routes.items():
        for way in members:
            if way in ways:
                on.setdefault(way, set()).add(route)
    squares = {square: [] for square in area}
    for way, its in on.items():
        for square in touched(ways[way]):
            if square in squares:
                squares[square].append((way, its))
    files = {}
    for square in sorted(s for s in squares if area[s] or squares[s]):
        files.setdefault(name(*square), []).append(square)
    index = {}
    for file, its in files.items():
        at = len(MAGIC) + 4 + ENTRY.size * len(its)
        head, body = MAGIC + struct.pack("<I", len(its)), []
        for square in its:
            data = pack(squares[square], routes, ways) if squares[square] else b""
            head += ENTRY.pack(*square, at, len(data), hashlib.sha256(data).digest())
            body.append(data)
            at += len(data)
        with open(os.path.join(folder, file + ".trails"), "wb") as f:
            f.write(head + b"".join(body))
        index[file] = {"size": at, "header": hashlib.sha256(head).hexdigest()}
    latest = {"release": release, "base": BASE + release + "/", "countries": countries, "files": index}
    with open(os.path.join(folder, "latest.json"), "w") as f:
        json.dump(latest, f, indent=1)


def squares_of(path):
    with open(path, "rb") as f:
        data = f.read()
    assert data[:4] == MAGIC
    for i in range(struct.unpack_from("<I", data, 4)[0]):
        x, y, at, length, digest = ENTRY.unpack_from(data, 8 + i * ENTRY.size)
        part = data[at:at + length]
        assert hashlib.sha256(part).digest() == digest, (path, x, y)
        yield (x, y), json.loads(zlib.decompress(part, -15)) if part else {"routes": [], "ways": []}


def check(folder, previous=None, known=KNOWN):
    latest = json.load(open(os.path.join(folder, "latest.json")))
    painted = {}
    for file, about in latest["files"].items():
        path = os.path.join(folder, file + ".trails")
        assert os.path.getsize(path) == about["size"], file
        for square, content in squares_of(path):
            painted[square] = sum("osmc:symbol" in r["tags"] for r in content["routes"])
    for square in known:
        assert painted.get(square, 0) >= 10, f"only {painted.get(square, 0)} painted trails in {square}"
    for country, count in (previous or {}).get("countries", {}).items():
        now = latest["countries"].get(country, 0)
        assert now >= count * 0.95, f"{country}: {now} trails, {count} before"
    print(f"{len(painted)} squares, {len(latest['files'])} files, {sum(f['size'] for f in latest['files'].values()) / 1e6:.1f} MB, {latest['countries']}")


def test():
    import tempfile
    one = ["n1 v1 x1y1\n", "w10 v1 Tname=a%20%b Nn1x15.6y50.8,n2x15.7y50.8,n3x15.8y50.8\n", "w11 v1 T Nn3x15.8y50.8,n9xy\n",
           "r1 v1 Ttype=route,route=hiking,osmc:symbol=red:white:red_bar,name=G%142%ówny%20%Szlak,note=x Mw10@,w11@main,w12@,n1@\n",
           "r2 v1 Ttype=route,route=bus Mw10@\n", "r3 v1 Ttype=superroute,route=hiking Mr1@\n"]
    two = ["w12 v1 T Nn3x15.8y50.8,n4x15.8y51.1\n", one[3]]
    routes, ways = {}, {}
    assert (read(one, routes, ways), read(two, routes, ways)) == (1, 1)
    assert set(ways) == {10, 12} and routes[1] == ({"route": "hiking", "name": "Główny Szlak", "osmc:symbol": "red:white:red_bar"}, [10, 11, 12])
    box = polygons(["none", "1", " 15.5 50.5", " 16.2 50.5", " 16.2 51.6", " 15.5 51.6", "END", "!2", " 15.55 51.3", " 15.6 51.3", " 15.6 51.4", "END", "END"])
    area = covered([box])
    assert {s for s in area if area[s]} == {(62, 202), (63, 202), (62, 203), (63, 203), (62, 204), (63, 204), (63, 205)}, area  # the hole takes (62, 205)
    assert area[64, 203] is False and (65, 203) not in area
    assert (name(62, 203), name(-1, -1), name(-20, 0)) == ("E15_N50", "W5_S5", "W5_N0")
    with tempfile.TemporaryDirectory() as folder:
        write(folder, "data-1", routes, ways, area, {"a": 1})
        found = dict(squares_of(os.path.join(folder, "E15_N50.trails")))
        assert [w["i"] for w in found[(62, 203)]["ways"]] == [10] and [w["i"] for w in found[(63, 203)]["ways"]] == [10, 12]
        assert found[(63, 203)]["ways"][0] == {"i": 10, "r": [0], "l": [1560000, 5080000, 10000, 0, 10000, 0]}
        assert found[(63, 204)]["ways"][0]["i"] == 12 and found[(62, 202)]["ways"] == []
        assert (64, 203) not in found  # nobody knows whether it has trails
        check(folder, {"countries": {"a": 1}}, known=())
        for bad in (lambda: check(folder, {"countries": {"a": 2}}, known=()), lambda: check(folder)):
            try:
                bad()
            except AssertionError:
                continue
            raise SystemExit("a bad build passed")
    print("ok")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "build":
        routes, ways, area, countries = {}, {}, [], {}
        for pair in args[2:]:
            lines, poly = pair.split(":")
            with open(lines, encoding="utf-8") as f:
                countries[os.path.basename(lines).removesuffix(".opl")] = read(f, routes, ways)
            area.append(polygons(open(poly)))
        write(args[0], args[1], routes, ways, covered(area), countries)
    elif command == "check":
        check(args[0], json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else None)
    else:
        test()
