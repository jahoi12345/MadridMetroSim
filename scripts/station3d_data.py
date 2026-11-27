"""Extract one station's entrances, ticket halls, platforms and nearby track from the CRTM layers as
local metre coordinates for the 3D station prototype (frontend/lab/station3d.html).

    uv run python scripts/station3d_data.py "CUATRO CAMINOS" frontend/lab/cuatro-caminos.json

Coordinates: x metres east and z metres south of the station's first point (Three.js: y is up).
Depth comes only from the layers' NIVEL (a floor number), so it is schematic, not measured.
Streets around the station come from OpenStreetMap (Overpass) and are skipped if it can't be reached.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import httpx

from madridsim import config
from madridsim.gtfs.network import ACCESS_LABELS, layer_line, load_network, nice_name

METRO_MODE = "4"
TRACK_RADIUS_M = 380  # track drawn this far from the station
STREET_RADIUS_M = 320
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSM_MAP_URL = "https://api.openstreetmap.org/api/0.6/map.json"
STREET_KINDS = "primary|secondary|tertiary|residential|pedestrian|living_street|unclassified"


def features(layer: str) -> list[dict]:
    return json.loads((config.LAYERS_DIR / f"metro_{layer}.geojson").read_text())["features"]


def level(props: dict) -> int | None:
    v = str(props.get("NIVEL") or "").lstrip("+")
    return int(v) if v.lstrip("-").isdigit() else None


def main(name: str, out: Path) -> None:
    stations = [f for f in features("estaciones") if (f["properties"]["DENOMINACION"] or "").upper() == name.upper()]
    if not stations:
        sys.exit(f"No metro station called {name!r}")
    codes = {f["properties"]["CODIGOESTACION"] for f in stations}
    lon0, lat0 = stations[0]["geometry"]["coordinates"][:2]
    kx, kz = 111_320 * math.cos(math.radians(lat0)), 110_540

    def xz(lon: float, lat: float) -> list[float]:
        return [round((lon - lon0) * kx, 2), round((lat0 - lat) * kz, 2)]

    net = load_network()
    tramos = features("tramos")
    # A track segment ends at a platform (CODIGOANDEN): that gives the platform its line. A platform no
    # segment ends at (e.g. where trains turn back) takes the line of the other platforms of its station code.
    line_of_platform = {t["properties"]["CODIGOANDEN"]: layer_line(METRO_MODE, t["properties"]["NUMEROLINEAUSUARIO"])
                        for t in tramos if t["properties"]["CODIGOESTACION"] in codes}
    platform_feats = [f for f in features("andenes") if f["properties"]["CODIGOESTACION"] in codes]
    line_of_code = {f["properties"]["CODIGOESTACION"]: line_of_platform[f["properties"]["CODIGOANDENCTM"]]
                    for f in platform_feats if f["properties"]["CODIGOANDENCTM"] in line_of_platform}

    platforms = []
    for f in platform_feats:
        p = f["properties"]
        platforms.append({
            "name": p["DENOMINACION"], "line": line_of_platform.get(p["CODIGOANDENCTM"], line_of_code.get(p["CODIGOESTACION"])),
            "level": level(p), "pos": xz(*f["geometry"]["coordinates"][:2]), "dir": None,
            "island": p.get("TIPO") == "C", "access": ACCESS_LABELS.get(p.get("ACCESOMINUSVALIDOS")),
        })

    halls = [{
        "id": f["properties"]["CODIGOVESTIBULOCTM"], "name": f["properties"]["DENOMINACION"], "level": level(f["properties"]),
        "pos": xz(*f["geometry"]["coordinates"][:2]), "access": ACCESS_LABELS.get(f["properties"].get("ACCESOMINUSVALIDOS")),
        "hours": f"{f['properties'].get('HORAAPERTURA')}–{f['properties'].get('HORACIERRE')}",
    } for f in features("vestibulos") if f["properties"]["CODIGOESTACION"] in codes]

    entrances = [{
        "name": f["properties"]["DENOMINACION"], "level": level(f["properties"]), "hall": f["properties"]["CODIGOVESTIBULOCTM"],
        "pos": xz(*f["geometry"]["coordinates"][:2]), "lift": "ascensor" in f["properties"]["DENOMINACION"].lower(),
        "access": ACCESS_LABELS.get(f["properties"].get("ACCESOMINUSVALIDOS")),
    } for f in features("accesos") if f["properties"]["CODIGOESTACION"] in codes]

    # Track near the station, at the depth of that line's platforms here.
    line_level = {p["line"]: p["level"] for p in platforms if p["line"]}
    tracks = []
    for t in tramos:
        line = layer_line(METRO_MODE, t["properties"]["NUMEROLINEAUSUARIO"])
        if line not in line_level:
            continue
        pts = [xz(*c[:2]) for c in t["geometry"]["coordinates"]]
        pts = [q for q in pts if math.hypot(*q) <= TRACK_RADIUS_M]
        if len(pts) >= 2:
            tracks.append({"line": line, "level": line_level[line], "points": pts})

    # Each platform lies along the nearest stretch of its own line's track.
    for p in platforms:
        best = None
        for t in (t for t in tracks if t["line"] == p["line"]):
            for a, b in zip(t["points"], t["points"][1:]):
                d = seg_dist(p["pos"], a, b)
                if best is None or d < best[0]:
                    best = (d, a, b)
        if best:
            (ax, az), (bx, bz) = best[1], best[2]
            n = math.hypot(bx - ax, bz - az) or 1
            p["dir"] = [round((bx - ax) / n, 4), round((bz - az) / n, 4)]

    lines = {l: {"color": net.lines[l].color, "text_color": net.lines[l].text_color} for l in line_level if l in net.lines}
    data = {
        "station": nice_name(name.upper()), "origin": [lon0, lat0], "lines": lines,
        "entrances": entrances, "halls": halls, "platforms": platforms, "tracks": tracks,
        "streets": streets(lat0, lon0, xz),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"{data['station']}: {len(entrances)} entrances, {len(halls)} halls, {len(platforms)} platforms, "
          f"{len(tracks)} track pieces, {len(data['streets'])} streets -> {out}")


def seg_dist(p: list[float], a: list[float], b: list[float]) -> float:
    """Distance from point p to segment ab (plane coordinates)."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / ((dx * dx + dz * dz) or 1)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dz)


def osm_map(lat0: float, lon0: float, radius_m: float) -> list[dict]:
    """Every OSM node, way and relation in a square around a point, from the main OSM API (no Overpass)."""
    dlat, dlon = radius_m / 110_540, radius_m / (111_320 * math.cos(math.radians(lat0)))
    bbox = f"{lon0 - dlon:.6f},{lat0 - dlat:.6f},{lon0 + dlon:.6f},{lat0 + dlat:.6f}"
    r = httpx.get(OSM_MAP_URL, params={"bbox": bbox}, timeout=120, headers={"User-Agent": "MadridMetroSim"})
    r.raise_for_status()
    return r.json()["elements"]


def streets(lat0: float, lon0: float, xz) -> list[dict]:
    query = (f'[out:json][timeout:60];way(around:{STREET_RADIUS_M},{lat0},{lon0})["highway"~"^({STREET_KINDS})$"];'
             "out tags geom;")
    try:
        r = httpx.post(OVERPASS_URL, data={"data": query}, timeout=90, headers={"User-Agent": "MadridMetroSim"})
        r.raise_for_status()
        return [{"name": w["tags"].get("name"), "kind": w["tags"]["highway"],
                 "points": [xz(g["lon"], g["lat"]) for g in w["geometry"]]} for w in r.json()["elements"]]
    except httpx.HTTPError as err:
        print(f"Overpass failed ({err}); trying the OSM API", file=sys.stderr)
    try:
        els = osm_map(lat0, lon0, STREET_RADIUS_M)
    except httpx.HTTPError as err:
        print(f"Streets skipped ({err})", file=sys.stderr)
        return []
    nodes = {e["id"]: e for e in els if e["type"] == "node"}
    kinds = set(STREET_KINDS.split("|"))
    return [{"name": w["tags"].get("name"), "kind": w["tags"]["highway"],
             "points": [xz(nodes[n]["lon"], nodes[n]["lat"]) for n in w["nodes"] if n in nodes]}
            for w in els if w["type"] == "way" and w.get("tags", {}).get("highway") in kinds]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]))
