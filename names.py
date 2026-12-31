"""Names of places out of OpenStreetMap for the search of the Omayne app, as one SQLite file. See names/README.md.

osmium export -f geojsonseq ... | python3 names.py places > europe.places
osmium cat -f opl,locations_on_ways=true ... | python3 names.py borders > europe.borders
python3 names.py build OUT RELEASE TRAILS PART... reads PART.places, PART.borders and the list of trails (trails.list.xz), writes OUT/names.db.xz and OUT/latest.json (needs uconv)
python3 names.py check OUT [PREVIOUS]             fails when the file must not be published
python3 names.py test
"""
import hashlib
import json
import lzma
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import unicodedata

import trails

BASE = "https://github.com/tomaszmittlener/omayne-data/releases/download/"
LANGUAGES = ("en", "pl", "de", "fr", "es", "it", "cs")
# How much a kind matters, 0 to 100. The rows lie in this order, so the first ones that match are the best ones.
WEIGHT = {"country": 100, "city": 75, "town": 60, "park": 58, "range": 58, "hut": 55, "bivouac": 45, "pass": 42, "glacier": 40, "peak": 38, "castle": 36,
          "village": 34, "tower": 30, "camp": 28, "spring": 12}
# Trails: by how far they are known, from the whole continent to one village.
NETWORK = {"i": 62, "n": 56, "r": 44}
SAME = {"bivouac": "hut", "village": "town", "city": "town"}  # drawn twice, as this and as that
LETTERS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe", "ı": "i", "ð": "d", "þ": "th", "_": " "})
LATIN = re.compile("[A-Za-z\u00c0-\u024f]")
IDEOGRAPHS = re.compile("[\u3040-\u30ff\u3400-\u9fff]")  # a program would read Japanese names in Chinese
# What somebody could look for on the first day.
KNOWN = (("murowaniec", "hut", 49.24, 20.0), ("wisla", "town", 49.65, 18.86), ("refuge du gouter", "hut", 45.85, 6.83), ("wien", "city", 48.21, 16.37),
         ("szlak brdy", "trail", 53.7, 17.8))


def fold(text):
    """The words of a name without case and accents. The app does the same with what is typed (`Fold`)."""
    text = unicodedata.normalize("NFKD", text.lower()).translate(LETTERS)
    text = " ".join(re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c))))
    return text.replace("ae", "a").replace("oe", "o").replace("ue", "u")


def kind(tags):
    if tags.get("place") in ("country", "city", "town", "village"):
        return tags["place"]
    if tags.get("natural") in ("peak", "volcano"):
        return "peak"
    if tags.get("natural") == "saddle" or tags.get("mountain_pass") == "yes":
        return "pass"
    if tags.get("natural") == "mountain_range":
        return "range"
    if tags.get("boundary") == "national_park":
        return "park"
    if tags.get("tourism") == "camp_site" and tags.get("access") not in ("private", "no"):
        return "camp"
    return trails.kind(tags)


def trail(line):
    """One of the list that trails.py makes, as a place: somewhere in its middle, and what the app needs to draw it."""
    thing = json.loads(line)
    tags, long = thing["t"], thing["m"]
    ref, name = tags.get("ref", "").strip(), (tags.get("name") or tags.get("ref")).strip()
    if not fold(name):
        return None
    others = [[language, tags["name:" + language].strip()] for language in LANGUAGES if tags.get("name:" + language, "").strip()]
    others += [["", part.strip()] for key in ("ref", "int_name", "alt_name", "short_name", "official_name", "loc_name") for part in tags.get(key, "").split(";") if part.strip()]
    network = tags.get("network", "")
    weight = NETWORK.get(network[0], 24) if network in ("iwn", "nwn", "rwn", "icn", "ncn", "rcn") else 24
    return {"k": "trail", "x": thing["x"], "y": thing["y"], "w": weight + min(9, int(3 * math.log10(long / 1000))) + (4 if tags.get("known") else 0), "n": name, "o": others, "e": 0,
            "trail": (json.dumps({k: tags[k] for k in ("route", "ref", "network", "colour", "osmc:symbol") if tags.get(k)}, ensure_ascii=False, separators=(",", ":")), long,
                      " ".join(map(str, thing["r"])), b"".join(struct.pack("<hh", *square) for square in thing["q"])),
            "cells": sorted({(x // 4, y // 4) for x, y in thing["q"]})}


def number(text):
    found = re.match(r"\d+", (text or "").replace(" ", ""))
    return int(found[0]) if found else 0


def places(lines):
    """Out of GeoJSON, one thing in each line."""
    for line in lines:
        thing = json.loads(line.strip("\x1e\n"))
        tags, shape = thing["properties"], thing["geometry"]
        what, name = kind(tags), (tags.get("name") or "").strip()
        if not what or not fold(name):
            continue
        if shape["type"] == "Point":
            lon, lat = shape["coordinates"]
        elif shape["type"] == "LineString":  # a range, or a pass drawn as a piece of the road
            lon, lat = shape["coordinates"][len(shape["coordinates"]) // 2]
        else:
            areas = [shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"]
            lon, lat = trails.inside(max((area[0] for area in areas), key=trails.size))
        weight = WEIGHT[what]
        if what in ("city", "town", "village"):
            weight += min(14, max(0, int(3 * math.log10(max(number(tags.get("population")), 1) / {"city": 50_000, "town": 3_000, "village": 300}[what]))) if number(tags.get("population")) else 0)
        elif what != "country" and (tags.get("wikidata") or tags.get("wikipedia")):
            weight += 8
        # [language, name]; "" is a name that is only looked for.
        others = [[language, tags["name:" + language].strip()] for language in LANGUAGES if tags.get("name:" + language, "").strip()]
        others += [["", part.strip()] for key in ("int_name", "alt_name", "official_name" if what == "country" else "short_name", "old_name" if what == "hut" else "loc_name")
                   for part in tags.get(key, "").split(";") if part.strip()]
        yield {"k": what, "x": round(lon * 1e5), "y": round(lat * 1e5), "w": weight, "n": name, "o": others, "e": number(tags.get("ele"))}


def borders(lines):
    """The pieces of the borders of countries: no rings are put together, because an extract cuts some of them."""
    countries, ways = {}, {}
    for line in lines:
        fields = line.rstrip("\n").split(" ")
        if line[0] == "r":
            tags = next((f[1:] for f in fields if f[0] == "T"), "")
            tags = {trails.text(k): trails.text(v) for k, v in (t.split("=", 1) for t in tags.split(",") if t)}
            code = tags.get("ISO3166-1:alpha2") or tags.get("ISO3166-1") or ""
            if tags.get("boundary") == "administrative" and tags.get("admin_level") == "2" and re.fullmatch("[A-Z]{2}", code):
                countries[code] = [int(m[1:].split("@")[0]) for m in next((f[1:] for f in fields if f[0] == "M"), "").split(",") if m[:1] == "w"]
        elif line[0] == "w":
            ways[int(fields[0][1:])] = [(round(float(x) * 1e5), round(float(y) * 1e5)) for x, y in re.findall(r"x(-?[\d.]+)y(-?[\d.]+)", next((f for f in fields if f[0] == "N"), ""))]
    for code, members in countries.items():
        for way in members:
            if len(ways.get(way, ())) > 1:
                yield [code, ways[way]]


BAND = 1000  # 0.01 degree


def bands(pieces):
    """The edges of the borders by latitude, so that a place is compared only with those beside it."""
    found = {}
    for code, line in pieces:
        for (x, y), (u, v) in zip(line, line[1:]):
            if y != v:
                for band in range(min(y, v) // BAND, max(y, v) // BAND + 1):
                    found.setdefault(band, []).append((x, y, u, v, code))
    return found


def country(x, y, edges):
    """The one whose border is crossed an odd number of times on the way west, and on the way east too: of the countries at the edge of an extract
    only a piece of the border is there, on one side."""
    west, east = set(), set()
    for a, b, c, d, code in edges.get(y // BAND, ()):
        if (b > y) != (d > y):
            (west if a + (y - b) * (c - a) / (d - b) < x else east).symmetric_difference_update({code})
    return min(west & east, default=None)


def latin(names):
    """Names in other letters, as they sound."""
    names = sorted(names)
    if not names:
        return {}
    text = "\n".join(names) + "\n"
    for way in ("Greek-Latin/UNGEGN", "Any-Latin"):
        text = subprocess.run(["uconv", "-f", "utf-8", "-t", "utf-8", "-x", way], input=text, capture_output=True, check=True, encoding="utf-8").stdout
    out = unicodedata.normalize("NFC", "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))).splitlines()
    assert len(out) == len(names)
    return {a: b for a, b in zip(names, out) if LATIN.search(b)}


def metres(a, b):
    return math.hypot((a["x"] - b["x"]) * math.cos(math.radians(a["y"] / 1e5)), a["y"] - b["y"]) * 1.11195


def around(place, grid, side):
    x, y = place["x"] // side, place["y"] // side
    return [other for i in (-1, 0, 1) for j in (-1, 0, 1) for other in grid.get((x + i, y + j), ())]


def cells(place):
    """The square degrees, as words of the index. A trail goes through many."""
    return [f"_{x + 180}_{y + 90}" for x, y in place.get("cells") or [(place["x"] // 100_000, place["y"] // 100_000)]]


def write(path, rows, edges, spell):
    rows.sort(key=lambda p: (-p["w"], -p["e"], p["n"], p["x"], p["y"]))
    sounds = spell({p["n"] for p in rows if not LATIN.search(p["n"]) and not IDEOGRAPHS.search(p["n"])})
    kept, same = [], {}
    for place in rows:
        key = (fold(place["n"]), SAME.get(place["k"], place["k"]))
        # 5 km between places where people live: the area of a village has its middle elsewhere than its sign.
        if place["k"] not in ("country", "trail") and any(metres(place, other) < (5000 if key[1] == "town" else 1500) for other in same.get(key, ())):
            continue
        same.setdefault(key, []).append(place)
        kept.append(place)
    towns = {}
    for i, place in enumerate(kept, 1):
        place["id"] = i
        if place["k"] in ("city", "town"):
            towns.setdefault((place["x"] // 50_000, place["y"] // 50_000), []).append(place)
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.executescript("""
        PRAGMA page_size=4096; PRAGMA journal_mode=off; PRAGMA user_version=1;
        CREATE TABLE place(id INTEGER PRIMARY KEY, kind TEXT, x INT, y INT, weight INT, height INT, country TEXT, town INT, name TEXT, others TEXT);
        CREATE VIRTUAL TABLE word USING fts5(t, content='', detail=none, columnsize=0, tokenize="unicode61 remove_diacritics 0 tokenchars '_'");
        CREATE TABLE words(list BLOB);
        CREATE TABLE trail(id INTEGER PRIMARY KEY, tags TEXT, length INT, routes TEXT, squares BLOB);
    """)
    counts, vocabulary = {}, set()
    for place in kept:
        name, others = place["n"], [tuple(o) for o in place["o"]]
        if not LATIN.search(name):
            readable = dict(others).get("en") or next((o for language, o in others if LATIN.search(o)), None) or sounds.get(name)
            if readable:
                name, others = readable, others + [("local", name)] + ([("", sounds[name])] if name in sounds else [])
        others = list(dict.fromkeys(o for o in others if o[1] != name or o[0] == "local"))
        near = [] if place["k"] in ("country", "city", "town", "range", "park") else [t for t in around(place, towns, 50_000) if metres(place, t) < 40_000]
        db.execute("INSERT INTO place VALUES(?,?,?,?,?,?,?,?,?,?)", (
            place["id"], place["k"], place["x"], place["y"], place["w"], place["e"] or None, country(place["x"], place["y"], edges) if place["k"] != "country" else None,
            min(near, key=lambda t: metres(place, t))["id"] if near else None, name, "\n".join(f"{language}\t{other}" for language, other in others) or None))
        words = {w for n in [name] + [o for _, o in others] for w in fold(n).split()}
        vocabulary |= words
        db.execute("INSERT INTO word(rowid, t) VALUES(?,?)", (place["id"], " ".join(sorted(words) + ["_" + place["k"]] + cells(place))))
        if "trail" in place:
            db.execute("INSERT INTO trail VALUES(?,?,?,?,?)", (place["id"], *place["trail"]))
        counts[place["k"]] = counts.get(place["k"], 0) + 1
    db.execute("INSERT INTO word(word) VALUES('optimize')")
    db.execute("INSERT INTO words VALUES(?)", ("\n".join(sorted(w for w in vocabulary if len(w) > 2 and not w.isdigit())).encode(),))
    db.commit()
    db.execute("VACUUM")
    db.close()
    return counts


def build(folder, release, trails, parts, spell=latin):
    rows, pieces = {}, {}
    with lzma.open(trails, "rt", encoding="utf-8") as f:
        for i, line in enumerate(f):
            rows[i] = trail(line)
    for part in parts:
        with open(part + ".places") as f:
            for line in f:
                place = json.loads(line)
                rows[(place["k"], place["x"], place["y"], place["n"])] = place  # a place at a border is in two parts
        with open(part + ".borders") as f:
            pieces.update(dict.fromkeys(f))  # a border that is there twice would be crossed twice
    path = os.path.join(folder, "names.db")
    counts = write(path, [row for row in rows.values() if row], bands(map(json.loads, pieces)), spell)
    with open(path, "rb") as f:
        raw = f.read()
    os.remove(path)
    with open(path + ".xz", "wb") as f:
        f.write(packed := lzma.compress(raw, preset=6))
    latest = {"release": release, "url": f"{BASE}{release}/names.db.xz", "size": len(packed), "sha256": hashlib.sha256(packed).hexdigest(), "unpacked": len(raw), "places": counts}
    with open(os.path.join(folder, "latest.json"), "w") as f:
        json.dump(latest, f, separators=(",", ":"))


def check(folder, previous=None, known=KNOWN, most=0.1):
    latest = json.load(open(os.path.join(folder, "latest.json")))
    with open(os.path.join(folder, "names.db.xz"), "rb") as f:
        packed = f.read()
    assert (len(packed), hashlib.sha256(packed).hexdigest()) == (latest["size"], latest["sha256"]), "another file"
    path = os.path.join(folder, "check.db")
    with open(path, "wb") as f:
        f.write(lzma.decompress(packed))
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        for name, what, lat, lon in known:
            query = " AND ".join(f'"{w}"' for w in fold(name).split()) + f" AND _{what}"
            found = db.execute("SELECT p.x, p.y, p.country FROM word JOIN place p ON p.id = word.rowid WHERE word MATCH ?", (query,)).fetchall()
            assert any(max(abs(x / 1e5 - lon), abs(y / 1e5 - lat)) < (0.7 if what == "trail" else 0.05) and c for x, y, c in found), f"{name} is not there: {found[:5]}"
        lost = db.execute("SELECT avg(country IS NULL) FROM place WHERE kind != 'country'").fetchone()[0]
        assert lost < most, f"{lost:.0%} without a country"
    finally:
        db.close()
        os.remove(path)
    for what, count in (previous or {"places": {}})["places"].items():
        assert latest["places"].get(what, 0) >= count * 0.95, f"{what}: {latest['places'].get(what, 0)}, {count} before"
    print(f"{latest['size'] / 1e6:.1f} MB, {latest['unpacked'] / 1e6:.1f} MB unpacked, {lost:.1%} without a country, {latest['places']}")


# The app has the same list in its tests (NameTests).
FOLDED = {"Pięć Stawów": "piec stawow", "Schronisko PTTK „Murowaniec”": "schronisko pttk murowaniec", "Konkordiahütte": "konkordiahutte", "Konkordia Huette": "konkordia hutte",
          "Refuge du Goûter": "refuge du gouter", "Łódź": "lodz", "Straße": "strasse", "Ålesund": "alesund", "Tromsø": "tromso", "Rifugio Città di Fiume": "rifugio citta di fiume",
          "Мальовица": "мальовица", "L'Aiguille d’Œuf": "l aiguille d ouf", "Þórsmörk": "thorsmork", "ŻABKA_2": "zabka 2"}


def test():
    import tempfile
    for name, words in FOLDED.items():
        assert fold(name) == words, (name, fold(name))
    def thing(shape, **tags):
        flat = {0: "Point", 1: "LineString", 2: "Polygon"}
        depth, inner = 0, shape
        while isinstance(inner[0], list):
            depth, inner = depth + 1, inner[0]
        return "\x1e" + json.dumps({"id": "n1", "properties": {k.replace("__", ":"): v for k, v in tags.items()}, "geometry": {"type": flat[depth], "coordinates": shape}}) + "\n"
    box = [[[20, 49], [20.01, 49], [20.01, 49.01], [20, 49.01], [20, 49]]]
    lines = [thing([19.95, 49.3], place="town", name="Zakopane", population="27 000"), thing(box, tourism="alpine_hut", name="Schronisko Murowaniec", wikidata="Q1"),
             thing([20.001, 49.001], tourism="alpine_hut", name="Schronisko Murowaniec"), thing([22, 52], place="village", name="Murowaniec"), thing([20, 49.2], natural="spring"),
             thing([20, 49.2], tourism="alpine_hut", name="Closed", disused="yes"), thing([23.37, 42.18], natural="peak", name="Мальовица", ele="2729.5", name__de="Maljowiza"),
             thing([[10, 46], [10.1, 46.1], [10.2, 46]], mountain_pass="yes", name="Passo"), thing([19, 52], place="country", name="Polska", name__fr="Pologne")]
    found = list(places(lines))
    assert [p["k"] for p in found] == ["town", "hut", "hut", "village", "peak", "pass", "country"], found
    assert found[1]["w"] == 63 and found[0]["w"] == 62 and found[4]["e"] == 2729 and found[5]["x"] == 1010000
    # Two countries beside each other, and a hole. Of a third one, DE, only the border with PL is there.
    opl = ["w1 v1 T Nn1x18y48,n2x18y54,n3x23y54\n", "w2 v1 T Nn3x23y54,n4x23y48,n1x18y48\n", "w3 v1 T Nn3x23y54,n5x30y54,n6x30y48,n4x23y48\n", "w4 v1 T Nn7x19y50,n8x19y51,n9x20y51,n10x20y50,n7x19y50\n",
           "r1 v1 Tboundary=administrative,admin_level=2,ISO3166-1:alpha2=PL Mw1@outer,w2@outer,w4@inner,n1@label\n", "r2 v1 Tboundary=administrative,admin_level=2,ISO3166-1=UA Mw2@,w3@,w99@\n",
           "r4 v1 Tboundary=administrative,admin_level=2,ISO3166-1=DE Mw1@outer,w98@outer\n", "r3 v1 Tboundary=administrative,admin_level=4,ISO3166-1=XX Mw1@\n"]
    opl[1] = "w2 v1 T Nn1x18y48,n4x23y48\n"
    opl += ["w5 v1 T Nn3x23y54,n4x23y48\n"]
    opl[4], opl[5] = opl[4].replace("w2@outer", "w2@outer,w5@outer"), opl[5].replace("w2@", "w5@")
    edges = bands(borders(opl))
    assert [country(x * 100_000, round(y * 100_000), edges) for x, y in ((20, 49.2), (25, 49.2), (19, 50.5), (17, 50))] == ["PL", "UA", "PL", None]  # on the edge of the hole counts as beside it
    assert country(1_950_000, 5_050_000, edges) is None
    with tempfile.TemporaryDirectory() as folder:
        with open(os.path.join(folder, "a.places"), "w") as f:
            f.writelines(json.dumps(p) + "\n" for p in found)
        with open(os.path.join(folder, "a.borders"), "w") as f:
            f.writelines(json.dumps(p) + "\n" for p in borders(opl))
        with lzma.open(os.path.join(folder, "trails.list.xz"), "wt", encoding="utf-8") as f:
            for name, network in (("Szlak Brdy", "rwn"), ("Szlak Brdy", "lwn"), ("—", "")):
                f.write(json.dumps({"i": 5, "r": [5, 6], "m": 154_100, "x": 1_950_000, "y": 5_350_000, "q": [[-3, 214], [78, 214]], "t": {"route": "hiking", "name": name, "ref": "KP-202n", "network": network}}) + "\n")
        build(folder, "names-1", os.path.join(folder, "trails.list.xz"), [os.path.join(folder, "a")] * 2, lambda names: {n: "Malʹovica" for n in names})
        known = (("murowaniec", "hut", 49.0, 20.0),)
        check(folder, {"places": {"hut": 1}}, known, 0.5)
        with open(os.path.join(folder, "a.db"), "wb") as f:
            f.write(lzma.decompress(open(os.path.join(folder, "names.db.xz"), "rb").read()))
        db = sqlite3.connect(os.path.join(folder, "a.db"))
        ask = lambda q: db.execute("SELECT p.name, p.kind, p.country, t.name FROM word JOIN place p ON p.id = word.rowid LEFT JOIN place t ON t.id = p.town WHERE word MATCH ? ORDER BY word.rowid", (q,)).fetchall()
        assert ask("murow*") == [("Schronisko Murowaniec", "hut", "PL", "Zakopane"), ("Murowaniec", "village", "PL", None)], ask("murow*")
        assert ask("malj*") == ask("мальовица") == [("Maljowiza", "peak", None, None)] and ask("mal*") == ask("malj*"), ask("mal*")
        assert ask("_200_139 AND _hut") == [("Schronisko Murowaniec", "hut", "PL", "Zakopane")] and ask("pologne")[0][0] == "Polska"
        assert [r[:3] for r in ask("brdy AND _trail")] == [("Szlak Brdy", "trail", "PL")] * 2 and ask("kp AND 202n AND _179_143") == ask("brdy") != []
        assert db.execute("SELECT t.length, t.routes, t.squares, p.weight, p.others FROM trail t JOIN place p USING(id)").fetchone() == (154_100, "5 6", struct.pack("<4h", -3, 214, 78, 214), 50, "\tKP-202n")
        assert b"\nmurowaniec\n" in db.execute("SELECT list FROM words").fetchone()[0]
        for bad in (lambda: check(folder, {"places": {"hut": 3}}, known, 0.5), lambda: check(folder, known=known), lambda: check(folder, most=0.5)):
            try:
                bad()
            except AssertionError:
                continue
            raise SystemExit("a bad build passed")
    print("ok")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command in ("places", "borders"):
        for thing in {"places": places, "borders": borders}[command](sys.stdin):
            print(json.dumps(thing, ensure_ascii=False, separators=(",", ":")))
    elif command == "build":
        build(args[0], args[1], args[2], args[3:])
    elif command == "check":
        check(args[0], json.load(open(args[1])) if len(args) > 1 and os.path.exists(args[1]) else None)
    else:
        test()
