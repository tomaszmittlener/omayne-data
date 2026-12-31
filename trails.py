"""Marked trails out of OpenStreetMap as small files for the Omayne app. See README.md for the format.

python3 trails.py build OUT RELEASE europe.pbf asia.pbf ...        writes OUT/*.trails and OUT/latest.json (needs osmium)
python3 trails.py check OUT [PREVIOUS]                             fails when the files must not be published
python3 trails.py test
"""
import array
import hashlib
import json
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
BASE = "https://github.com/tomaszmittlener/omayne-data/releases/download/"
MAGIC = b"OMT1"
ENTRY = struct.Struct("<iiII32s")  # x, y, offset in the file, length, SHA-256
# Squares with many painted trails: Karpacz, Zakopane, Brno.
KNOWN = ((62, 203), (79, 197), (66, 196))


def text(value):
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m[1], 16)), value)


def read(lines, routes, ways):
    """Adds the routes and the ways of one continent. A trail over a border is in two of them, each with its own part of the ways."""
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


def write(folder, release, routes, ways, counts):
    on = {}
    for route, (_, members) in routes.items():
        for way in members:
            if way in ways:
                its = on.setdefault(way, [])
                if not its or its[-1] != route:  # a list, because a set for each of the ways of the world is too big
                    its.append(route)
    squares = {}
    for way, its in on.items():
        for square in touched(ways[way]):
            squares.setdefault(square, []).append((way, its))
    files = {}
    for square in sorted(squares):
        files.setdefault(name(*square), []).append(square)
    index = {}
    for file, its in files.items():
        at = len(MAGIC) + 4 + ENTRY.size * len(its)
        head, body = MAGIC + struct.pack("<I", len(its)), []
        for square in its:
            data = pack(squares[square], routes, ways)
            head += ENTRY.pack(*square, at, len(data), hashlib.sha256(data).digest())
            body.append(data)
            at += len(data)
        with open(os.path.join(folder, file + ".trails"), "wb") as f:
            f.write(head + b"".join(body))
        index[file] = {"size": at, "header": hashlib.sha256(head).hexdigest()}
    latest = {"release": release, "base": BASE + release + "/", "routes": counts, "files": index}
    with open(os.path.join(folder, "latest.json"), "w") as f:
        json.dump(latest, f, separators=(",", ":"))


def squares_of(path):
    with open(path, "rb") as f:
        data = f.read()
    assert data[:4] == MAGIC
    for i in range(struct.unpack_from("<I", data, 4)[0]):
        x, y, at, length, digest = ENTRY.unpack_from(data, 8 + i * ENTRY.size)
        part = data[at:at + length]
        assert hashlib.sha256(part).digest() == digest, (path, x, y)
        yield (x, y), json.loads(zlib.decompress(part, -15))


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
    assert len(latest["files"]) <= 1000, "more files than a release of GitHub can hold"
    for part, count in (previous or {}).get("routes", {}).items():
        now = latest["routes"].get(part, 0)
        assert now >= count * 0.95, f"{part}: {now} trails, {count} before"
    print(f"{len(painted)} squares, {len(latest['files'])} files, {sum(f['size'] for f in latest['files'].values()) / 1e6:.1f} MB, {latest['routes']}")


def test():
    import tempfile
    one = ["n1 v1 x1y1\n", "w10 v1 Tname=a%20%b Nn1x15.6y50.8,n2x15.7y50.8,n3x15.8y50.8\n", "w11 v1 T Nn3x15.8y50.8,n9xy\n",
           "r1 v1 Ttype=route,route=hiking,osmc:symbol=red:white:red_bar,name=G%142%ówny%20%Szlak,note=x Mw10@,w11@main,w12@,n1@\n",
           "r2 v1 Ttype=route,route=bus Mw10@\n", "r3 v1 Ttype=superroute,route=hiking Mr1@\n"]
    two = ["w12 v1 T Nn3x15.8y50.8,n4x15.8y51.1\n", one[3]]
    routes, ways = {}, {}
    assert (read(one, routes, ways), read(two, routes, ways)) == (1, 1)
    assert set(ways) == {10, 12} and routes[1] == ({"route": "hiking", "name": "Główny Szlak", "osmc:symbol": "red:white:red_bar"}, [10, 11, 12])
    assert (name(62, 203), name(-1, -1), name(-20, 0)) == ("E15_N50", "W5_S5", "W5_N0")
    with tempfile.TemporaryDirectory() as folder:
        write(folder, "data-1", routes, ways, {"a": 1})
        found = dict(squares_of(os.path.join(folder, "E15_N50.trails")))
        assert [w["i"] for w in found[(62, 203)]["ways"]] == [10] and [w["i"] for w in found[(63, 203)]["ways"]] == [10, 12]
        assert found[(63, 203)]["ways"][0] == {"i": 10, "r": [0], "l": [1560000, 5080000, 10000, 0, 10000, 0]}
        assert found[(63, 204)]["ways"][0]["i"] == 12 and (62, 202) not in found  # no trails there
        check(folder, {"routes": {"a": 1}}, known=())
        for bad in (lambda: check(folder, {"routes": {"a": 2}}, known=()), lambda: check(folder)):
            try:
                bad()
            except AssertionError:
                continue
            raise SystemExit("a bad build passed")
    print("ok")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "build":
        routes, ways, counts = {}, {}, {}
        for path in args[2:]:
            opl = subprocess.Popen(["osmium", "cat", "--no-progress", "-f", "opl,locations_on_ways=true", "-o", "-", path], stdout=subprocess.PIPE, encoding="utf-8")
            counts[os.path.basename(path).removesuffix(".pbf")] = read(opl.stdout, routes, ways)
            assert opl.wait() == 0, path
            print(path, len(routes), "routes", len(ways), "ways", flush=True)
        write(args[0], args[1], routes, ways, counts)
    elif command == "check":
        check(args[0], json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else None)
    else:
        test()
