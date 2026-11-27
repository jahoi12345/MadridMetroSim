"""The Cercanías network as a static map layer for the web app: track geometry, line colours and stations.

    uv run python scripts/build_cercanias_layer.py            # uses data/layers/cercanias_*.geojson if present
    uv run python scripts/build_cercanias_layer.py --download # fetch the CRTM layers again first

Writes web/public/cercanias.json, which the map loads as /static/cercanias.json (no API involved).

Geometry is CRTM's M5_Red "Tramos" layer (the same open-data service as the Metro tramos): one polyline per
line, direction and station-to-station hop, following the track. Renfe's GTFS shapes.txt is not used: it has
straight chords of up to 5.9 km, its C1 shape stops 7 km short of Atocha, and several trips point at another
line's shape. Colours and line names (C1, C4a, ...) are the GTFS ones, which the rest of the app uses; station
names are the GTFS stop names (properly spelled), matched to the nearest CRTM station.

Lines share a lot of track (Atocha-Chamartín carries six of them), so the output is a list of hops, each
with the lines that run along it; the map draws those side by side. Each hop's geometry is oriented the way
most of its lines are drawn, so a line keeps to the same side of a shared corridor from hop to hop.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from madridsim import config
from madridsim.gtfs.network import nice_name

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web/public/cercanias.json"
FEED = config.GTFS_DIR / "cercanias"
SERVICE = "M5_Red"
LAYERS = {"estaciones": 0, "tramos": 4}
SIMPLIFY_M = 3.0  # Douglas-Peucker tolerance: far below a pixel at street zooms
NAME_MATCH_M = 500  # a GTFS stop this close to a CRTM station is the same station


def layer_path(name: str) -> Path:
    return config.LAYERS_DIR / f"cercanias_{name}.geojson"


def download() -> None:
    import httpx

    from madridsim.gtfs.download import download_layer

    config.LAYERS_DIR.mkdir(parents=True, exist_ok=True)
    with httpx.Client(headers={"User-Agent": config.USER_AGENT}) as client:
        for name, layer_id in LAYERS.items():
            fc = download_layer(SERVICE, layer_id, client)
            layer_path(name).write_text(json.dumps(fc))
            print(f"cercanias_{name:10s} {len(fc['features']):5d} features")


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * k)


def simplify(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker in local metres."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(pts[0][0]))
    xy = [(lon * 111_320 * k, lat * 111_320) for lat, lon in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = xy[i], xy[j]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy) or 1e-9
        worst, at = 0.0, None
        for m in range(i + 1, j):
            d = abs((xy[m][0] - ax) * dy - (xy[m][1] - ay) * dx) / length
            if d > worst:
                worst, at = d, m
        if at is not None and worst > tol:
            keep[at] = True
            stack += [(i, at), (at, j)]
    return [p for p, k_ in zip(pts, keep) if k_]


def rows(name: str) -> list[dict]:
    with open(FEED / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def gtfs_lines() -> dict[str, dict]:
    """GTFS line name -> {color, text_color}."""
    out = {}
    for r in rows("routes.txt"):
        out.setdefault(r["route_short_name"], {"color": "#" + (r["route_color"] or "888888"),
                                               "text_color": "#" + (r["route_text_color"] or "FFFFFF")})
    return out


def line_order(name: str) -> tuple:
    m = re.match(r"C(\d+)(.*)", name)
    return (int(m.group(1)), m.group(2)) if m else (99, name)


def build() -> dict:
    tramos = json.loads(layer_path("tramos").read_text())["features"]
    estaciones = json.loads(layer_path("estaciones").read_text())["features"]
    colours = gtfs_lines()
    gtfs_stops = [((float(s["stop_lat"]), float(s["stop_lon"])), s["stop_name"].strip())
                  for s in rows("stops.txt")]

    # Each line's sentido-1 itinerary, as its hops in order: (order, station at the end, geometry).
    itineraries: dict[str, list[tuple[int, str, list]]] = defaultdict(list)
    station_names: dict[str, str] = {}
    for f in tramos:
        p, g = f["properties"], f.get("geometry")
        station_names[p["CODIGOESTACION"]] = p["DENOMINACION"]
        if str(p["SENTIDO"]) != "1" or not g:
            continue
        line = p["NUMEROLINEAUSUARIO"].replace("-", "")
        coords = [(lat, lon) for lon, lat, *_ in (g["coordinates"] if g["type"] == "LineString" else
                                                  [c for part in g["coordinates"] for c in part])]
        itineraries[line].append((p["NUMEROORDEN"], p["CODIGOESTACION"], coords))

    hops: dict[frozenset, dict] = {}  # {a, b} -> {path (a -> b), a, b, lines}
    sequences: dict[str, list[str]] = {}  # line -> stations in order
    ends: dict[str, list] = defaultdict(list)  # station -> hop end points on the track
    for line, items in itineraries.items():
        items.sort()
        # The itinerary's first station has no tramo of its own: it's the CRTM station nearest the first hop's start.
        start = items[0][2][0]
        first = min(estaciones, key=lambda s: metres(start, s["geometry"]["coordinates"][1::-1]))["properties"]["CODIGOESTACION"]
        seq = [first] + [code for _, code, _ in items]
        sequences[line] = seq
        for (_, code, coords), prev in zip(items, seq):
            key = frozenset((prev, code))
            ends[prev].append(coords[0])
            ends[code].append(coords[-1])
            hop = hops.setdefault(key, {"a": prev, "b": code, "path": coords, "lines": set()})
            hop["lines"].add(line)

    # Orient hops: lines in order, each walking its itinerary forwards or backwards, whichever agrees with
    # more hops already oriented; hops nobody has oriented yet follow that walk.
    oriented: set[frozenset] = set()
    for line in sorted(sequences, key=line_order):
        seq = sequences[line]
        pairs = list(itertools.pairwise(seq))
        agree = sum(1 for a, b in pairs if frozenset((a, b)) in oriented and hops[frozenset((a, b))]["a"] == a)
        against = sum(1 for a, b in pairs if frozenset((a, b)) in oriented and hops[frozenset((a, b))]["a"] == b)
        if against > agree:
            pairs = [(b, a) for a, b in reversed(pairs)]
        for a, b in pairs:
            key = frozenset((a, b))
            if key in oriented:
                continue
            hop = hops[key]
            if hop["a"] != a:
                hop["a"], hop["b"], hop["path"] = a, b, hop["path"][::-1]
            oriented.add(key)

    def station_name(code: str, at: tuple[float, float]) -> str:
        near = min(gtfs_stops, key=lambda s: metres(at, s[0]))
        if metres(at, near[0]) < NAME_MATCH_M:
            return near[1]
        return nice_name(station_names.get(code, code))

    stations = {}  # code -> station, on the track where its hops meet
    for code, pts in ends.items():
        lat, lon = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        lines = sorted({l for h in hops.values() if code in (h["a"], h["b"]) for l in h["lines"]}, key=line_order)
        stations[code] = {"name": station_name(code, (lat, lon)), "lat": round(lat, 6), "lon": round(lon, 6), "lines": lines}

    fallback = {"color": "#888888", "text_color": "#FFFFFF"}
    lines = {line: {**colours.get(line, fallback), "from": stations[seq[0]]["name"], "to": stations[seq[-1]]["name"]}
             for line, seq in sorted(sequences.items(), key=lambda kv: line_order(kv[0]))}

    return {
        "source": "CRTM M5_Red tramos (track) and Renfe Cercanías GTFS (colours, names)",
        "built": date.today().isoformat(),
        "lines": lines,
        "segments": [{"lines": sorted(h["lines"], key=line_order),
                      "path": [[round(lat, 5), round(lon, 5)] for lat, lon in simplify(h["path"], SIMPLIFY_M)]}
                     for h in sorted(hops.values(), key=lambda h: (line_order(min(h["lines"], key=line_order)), h["a"], h["b"]))],
        "stations": sorted(stations.values(), key=lambda s: s["name"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--download", action="store_true", help="fetch the CRTM Cercanías layers first")
    args = ap.parse_args()
    if args.download or not layer_path("tramos").exists():
        download()
    out = build()
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    pts = sum(len(s["path"]) for s in out["segments"])
    print(f"{OUT.relative_to(ROOT)}: {len(out['lines'])} lines, {len(out['segments'])} hops ({pts} points), "
          f"{len(out['stations'])} stations, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
