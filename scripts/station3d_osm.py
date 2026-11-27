"""Build a 3D walking network for a station from OpenStreetMap's indoor mapping, for stations without one
of Albert Guillaumes's models (frontend/lab/station3d.html shows it as the "OpenStreetMap model").

    uv run python scripts/station3d_osm.py frontend/lab/moncloa.json frontend/lab/moncloa.osm.json \
        --levels="1=5,0.5=3,0=0,-1=-6,-2=-11,-3=-16" --crtm="-1=-11,-2=-16" \
        --names="0=Street,-1=Bus station,-2=Metro hall,-3=Platforms" --source="CRTM Plan de Intercambiadores (2009), p. 400"

--levels gives each OSM level's height in metres relative to the street; --crtm maps the CRTM floor numbers
in the station file (halls, platforms) onto the same heights. Both come from a source per station, e.g. for
Moncloa the CRTM "Plan de Intercambiadores" (2009): street +657, bus station +651, hall +646, L3 and L6
platforms +641.

OSM tags are uneven: some ways have `level`, some only `layer`, many stairs and escalators neither. A way's
level is its `level` tag, else its `layer` when it is underground (tunnel, indoor or a platform). Untagged
stairs and escalators touching the station take the level of the ways at each end; where one end touches
nothing, it is the next level up or down (by `incline`). Anything inferred is marked so in the output.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from station3d_data import osm_map, seg_dist

RADIUS_M = 280
PLATFORM_HEIGHT_M = 1.05  # platform edge above the rail head (1994 design standard)
WALK = {"footway", "corridor", "steps", "pedestrian", "elevator"}


def parse_map(s: str) -> dict[float, float]:
    return {float(k): float(v) for k, v in (kv.split("=") for kv in s.split(","))}


def nums(v: str | None) -> list[float]:
    out = []
    for part in (v or "").split(";"):
        try:
            out.append(float(part))
        except ValueError:
            pass
    return out


def main(station_file: Path, out: Path, levels: dict[float, float], crtm: dict[float, float],
         names: dict[str, str], source: str) -> None:
    station = json.loads(station_file.read_text())
    lon0, lat0 = station["origin"]
    kx, kz = 111_320 * math.cos(math.radians(lat0)), 110_540
    els = osm_map(lat0, lon0, RADIUS_M)
    nodes = {e["id"]: e for e in els if e["type"] == "node"}
    ways = [e for e in els if e["type"] == "way" and all(n in nodes for n in e["nodes"])]
    order = sorted(levels, reverse=True)  # top to bottom

    def xz(nid: int) -> tuple[float, float]:
        n = nodes[nid]
        return (n["lon"] - lon0) * kx, (lat0 - n["lat"]) * kz

    def tagged_levels(t: dict) -> list[float]:
        if "level" in t:
            return [l for l in nums(t["level"]) if l in levels]
        underground = t.get("tunnel") == "yes" or t.get("indoor") or t.get("railway") == "platform"
        if "layer" in t and underground:
            return [l for l in nums(t["layer"]) if l in levels]
        if "layer" in t and t.get("highway") in WALK:
            return [0.0]  # bridges over the bus ramps are still at street level
        return []

    def kind(t: dict) -> str | None:
        h = t.get("highway")
        if t.get("railway") == "platform":
            return "platform"
        if t.get("public_transport") == "platform" and ("level" in t or "layer" in t):
            return "bus_platform"
        if h == "service" and "level" in t and nums(t["level"])[:1] == [-1.0]:
            return "bus_road"
        if h == "steps":
            return "escalator" if t.get("conveying") else "stairs"
        if h == "elevator":
            return "lift"
        if h in WALK:
            return "corridor" if h == "corridor" or t.get("indoor") else "footway"
        return None

    # Core: ways with a usable level. Then untagged stairs, escalators and lifts that touch the core.
    picked: dict[int, dict] = {}
    for w in ways:
        k, lv = kind(w.get("tags", {})), tagged_levels(w.get("tags", {}))
        if k and lv:
            picked[w["id"]] = {"way": w, "kind": k, "levels": lv, "inferred": "level" not in w["tags"]}
    core_nodes = {n for p in picked.values() for n in p["way"]["nodes"]}
    entrances = {e["id"] for e in els if e["type"] == "node" and e.get("tags", {}).get("railway") == "subway_entrance"}
    for _ in range(3):
        for w in ways:
            k = kind(w.get("tags", {}))
            if w["id"] in picked or k not in ("stairs", "escalator", "lift"):
                continue
            if set(w["nodes"]) & (core_nodes | entrances):
                picked[w["id"]] = {"way": w, "kind": k, "levels": [], "inferred": True}
                core_nodes |= set(w["nodes"])

    # Level of each node from the flat (one-level) ways through it.
    at_node: dict[int, set[float]] = {}
    for p in picked.values():
        if len(p["levels"]) == 1 and p["kind"] not in ("stairs", "escalator", "lift"):
            for n in p["way"]["nodes"]:
                at_node.setdefault(n, set()).add(p["levels"][0])

    def step(l: float, up: bool) -> float | None:
        i = order.index(l) + (-1 if up else 1)
        return order[i] if 0 <= i < len(order) else None

    out_ways = []
    for wid, p in picked.items():
        w, t = p["way"], p["way"].get("tags", {})
        pts = [xz(n) for n in w["nodes"]]
        if p["kind"] == "lift":
            lv = p["levels"] or sorted({l for n in w["nodes"] for l in at_node.get(n, ())}) or [0.0, -2.0]
            cx = sum(x for x, _ in pts) / len(pts)
            cz = sum(z for _, z in pts) / len(pts)
            out_ways.append({"id": wid, "kind": "lift", "levels": sorted(lv), "points": [[round(cx, 2), round(cz, 2)]],
                             "inferred": p["inferred"] or not p["levels"]})
            continue
        if p["kind"] in ("stairs", "escalator"):
            a, b = w["nodes"][0], w["nodes"][-1]
            cand = p["levels"]
            la = next(iter(sorted(at_node.get(a, set()) & set(cand) or at_node.get(a, set()), reverse=True)), None)
            lb = next(iter(sorted(at_node.get(b, set()) & set(cand) or at_node.get(b, set()) - {la}, reverse=True)), None)
            down = t.get("incline") == "down"  # down along the way's direction
            if la is None and lb is None and len(cand) >= 2:
                hi, lo = max(cand), min(cand)
                la, lb = (hi, lo) if down or t.get("incline") != "up" else (lo, hi)
            elif la is None and lb is None and cand:
                la = cand[0]  # one layer given: take it as the top
                lb = step(la, up=False)
                if t.get("incline") == "up":
                    la, lb = lb, la
            if la is None and lb is not None:
                la = step(lb, up=down) if t.get("incline") else (0.0 if a in entrances else step(lb, up=True))
            if lb is None and la is not None:
                lb = step(la, up=not down) if t.get("incline") else (0.0 if b in entrances else step(la, up=la < 0))
            if la is None or lb is None:
                continue
            # Height along the flight, by distance.
            d = [0.0]
            for (x1, z1), (x2, z2) in zip(pts, pts[1:]):
                d.append(d[-1] + math.hypot(x2 - x1, z2 - z1))
            ya, yb = levels[la], levels[lb]
            pts3 = [[round(x, 2), round(ya + (yb - ya) * (di / (d[-1] or 1)), 2), round(z, 2)] for (x, z), di in zip(pts, d)]
            out_ways.append({"id": wid, "kind": p["kind"], "levels": [la, lb], "points": pts3,
                             "inferred": p["inferred"] or not p["levels"]})
            continue
        lv = p["levels"][0]
        out_ways.append({"id": wid, "kind": p["kind"], "levels": [lv], "name": t.get("name"),
                         "closed": w["nodes"][0] == w["nodes"][-1] and len(w["nodes"]) > 3,
                         "points": [[round(x, 2), levels[lv], round(z, 2)] for x, z in pts], "inferred": p["inferred"]})

    # Lifts mapped as single nodes.
    for e in els:
        t = e.get("tags", {})
        if e["type"] == "node" and t.get("highway") == "elevator":
            lv = [l for l in nums(t.get("level")) if l in levels] or sorted(at_node.get(e["id"], ())) or [0.0, -2.0]
            x, z = xz(e["id"])
            out_ways.append({"id": e["id"], "kind": "lift", "levels": sorted(lv), "points": [[round(x, 2), round(z, 2)]],
                             "inferred": "level" not in t})

    # Metro track near the station (ways with a line ref), drawn at platform depth. Each platform takes the
    # line of the nearest track.
    tracks = []
    for w in ways:
        t = w.get("tags", {})
        if t.get("railway") == "subway" and t.get("ref"):
            pts = [[round(c, 2) for c in xz(n)] for n in w["nodes"]]
            pts = [q for q in pts if math.hypot(*q) <= RADIUS_M]
            if len(pts) >= 2:
                tracks.append({"line": t["ref"].lstrip("L"), "points": pts})
    for o in out_ways:
        if o["kind"] == "platform" and tracks:
            mid = [sum(p[0] for p in o["points"]) / len(o["points"]), sum(p[2] for p in o["points"]) / len(o["points"])]
            o["line"] = min(tracks, key=lambda tr: min(seg_dist(mid, a, b) for a, b in zip(tr["points"], tr["points"][1:])))["line"]
    platform_y = min(levels.values()) - PLATFORM_HEIGHT_M

    data = {
        "source": "OpenStreetMap contributors (ODbL), " + f"bbox {RADIUS_M} m around the station",
        "levels": {f"{k:g}": v for k, v in levels.items()},  # keys as JS prints the numbers: "-1", "0.5"
        "level_names": names,
        "levels_source": source,
        "crtm_level_m": {str(int(k)): v for k, v in crtm.items()},
        "ways": out_ways,
        "tracks": tracks,
        "track_y": platform_y,
    }
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    counts: dict[str, int] = {}
    for o in out_ways:
        counts[o["kind"]] = counts.get(o["kind"], 0) + 1
    print(f"{len(out_ways)} ways ({', '.join(f'{v} {k}' for k, v in sorted(counts.items()))}), "
          f"{sum(o['inferred'] for o in out_ways)} with inferred levels -> {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("station_file", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--levels", required=True, type=parse_map)
    ap.add_argument("--crtm", required=True, type=parse_map)
    ap.add_argument("--names", default="", type=lambda s: dict(kv.split("=", 1) for kv in s.split(",") if kv))
    ap.add_argument("--source", required=True, help="where the floor heights come from")
    a = ap.parse_args()
    main(a.station_file, a.out, a.levels, a.crtm, a.names, a.source)
