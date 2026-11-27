"""Place one of Albert Guillaumes's station models (glTF) on the map, by fitting its track meshes to the CRTM tracks.

    uv run --with scipy python scripts/station_model_fit.py avenida-de-america frontend/lab/models/av_america.gltf

Writes frontend/lab/<station>.model.json (read by the 3D page) and scripts/stations/<station>.json (read by
station_graph_gltf.py; created only if missing, so hand-added depth anchors are kept). Needs the station's CRTM file
frontend/lab/<station>.json (scripts/station3d_data.py).

- Which track colour is which line: his track colours are darker shades of the official line colours, so each
  model colour is matched to one of the station's lines by hue (colours with no close line, e.g. Cercanías, are left out).
- Placement: rotation and offset that put the model's rails on CRTM's tracks for the same line (median distance,
  robust to the CRTM tracks running on past the station). Scale is fixed at 1 (his models are in metres: at Cuatro
  Caminos his Line 1 and 2 platforms are 98 m and 61 m, against 90 m and 60 m built), because rails along a line
  barely constrain it; a free-scale fit is reported as a warning only.
- Street level: where he placed his "Accés" labels, above every floor.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from station_graph_gltf import KIND, ROOT, load_gltf

NON_TRACK = set(KIND) - {c for c, k in KIND.items() if k == "track"} | {"000000"}  # white can be the Ramal
MAX_HUE_GAP = 0.12


def hsv(hexcol: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(*(int(hexcol[i:i + 2], 16) / 255 for i in (0, 2, 4)))


def colour_gap(a: str, b: str) -> float:
    (h1, s1, v1), (h2, s2, v2) = hsv(a), hsv(b)
    if s1 < 0.2 or s2 < 0.2:  # greys: compare brightness (Line 6 is mid grey, not black or white)
        return abs(v1 - v2) if s1 < 0.2 and s2 < 0.2 else 1.0
    return min(abs(h1 - h2), 1 - abs(h1 - h2)) + 0.3 * abs(s1 - s2)


def seg_dist(P: np.ndarray, pl: np.ndarray) -> np.ndarray:
    best = np.full(len(P), 1e9)
    for a, b in zip(pl[:-1], pl[1:]):
        d = b - a
        L = (d @ d) or 1
        t = np.clip(((P - a) @ d) / L, 0, 1)
        best = np.minimum(best, np.hypot(*(P - (a + t[:, None] * d)).T))
    return best


def main(slug: str, model: Path) -> None:
    station = json.loads((ROOT / f"frontend/lab/{slug}.json").read_text())
    parts = load_gltf(model)
    colours = sorted({p["colour"] for p in parts if p["colour"] not in NON_TRACK})
    # A line shown in white (the Ramal) is matched by its text colour's hue alone.
    white = {l for l, v in station["lines"].items() if v["color"].lower() in ("#ffffff", "#fff")}
    lines = {l: (v["text_color"] if l in white else v["color"]).lstrip("#").lower() for l, v in station["lines"].items()}

    def gap(c, l):
        if l in white:
            # His Ramal track is white (as on the official map); failing that, a colour of its text's hue.
            (h1, s1, v1), (h2, _, _) = hsv(c), hsv(lines[l])
            if s1 < 0.1 and v1 > 0.9:
                return 0.0
            return min(abs(h1 - h2), 1 - abs(h1 - h2)) if s1 >= 0.2 else 1.0
        return colour_gap(c, lines[l])

    pairs = sorted((gap(c, l), c, l) for c in colours for l in lines)
    track_line, used = {}, set()
    for gap, c, l in pairs:
        if gap <= MAX_HUE_GAP and c not in track_line and l not in used:
            track_line[c], _ = l, used.add(l)
    print("track colours:", {c: track_line.get(c, "-") for c in colours})

    # Model rail points (plan, model units) per line; CRTM tracks per line near the station.
    pts = {}
    for p in parts:
        if p["colour"] in track_line:
            pts.setdefault(track_line[p["colour"]], []).append(p["pos"][:, [0, 2]])
    pts = {l: np.vstack(v)[::max(1, sum(len(a) for a in v) // 300)] for l, v in pts.items()}
    crtm = {}
    for t in station["tracks"]:
        q = np.array(t["points"], float)
        q = q[np.hypot(q[:, 0], q[:, 1]) < 300]
        if len(q) >= 2 and t["line"] in pts:
            crtm.setdefault(t["line"], []).append(q)
    use = [l for l in pts if l in crtm]
    if not use:
        raise SystemExit("no line has both model rails and CRTM tracks")

    def place(p, P):
        th, s, ox, oz = p
        c, sn = math.cos(-th), math.sin(-th)
        x, z = P[:, 0] * s, P[:, 1] * s
        return np.c_[x * c + z * sn + ox, -x * sn + z * c + oz]

    def resid(p):
        return np.concatenate([np.min([seg_dist(place(p, pts[l]), pl) for pl in crtm[l]], axis=0) for l in use])

    def fit(free_scale: bool):
        best = None
        for deg in range(0, 360, 10):
            th = math.radians(deg)
            off = target - place([th, 1.0, 0, 0], allpts).mean(0)
            if free_scale:
                f, p0, lo, hi = resid, [th, 1.0, *off], [-10, 0.6, -2000, -2000], [10, 1.6, 2000, 2000]
            else:
                f, p0, lo, hi = (lambda q: resid([q[0], 1.0, q[1], q[2]])), [th, *off], [-10, -2000, -2000], [10, 2000, 2000]
            r = least_squares(f, p0, loss="soft_l1", f_scale=3, bounds=(lo, hi))
            if best is None or np.median(np.abs(r.fun)) < np.median(np.abs(best.fun)):
                best = r
        return best.x if free_scale else np.array([best.x[0], 1.0, best.x[1], best.x[2]])

    allpts = np.vstack([pts[l] for l in use])
    target = np.vstack([np.vstack(crtm[l]) for l in use]).mean(0)
    free = fit(True)
    best_x = fit(False)
    th, s, ox, oz = best_x
    per_line = {l: round(float(np.median(np.min([seg_dist(place(best_x, pts[l]), pl) for pl in crtm[l]], axis=0))), 1) for l in use}
    print(f"(a free-scale fit would give scale {free[1]:.3f}, rotation {math.degrees(free[0]) % 360:.1f} deg"
          f"{' - check this station' if abs(free[1] - 1) > 0.15 else ''})")
    print(f"placement: rotation {math.degrees(th) % 360:.2f} deg, scale {s:.4f}, offset ({ox:.1f}, {oz:.1f}); rails to CRTM (median m) {per_line}")

    # Street level: the "Accés" labels sit above every floor.
    floor_top = max(p["pos"][:, 1].max() for p in parts if p["kind"] in ("floor", "passage"))
    labels = [p["pos"][:, 1].mean() for p in parts if p["name"].startswith("Text") and p["pos"][:, 1].mean() > floor_top]
    street_y = float(np.median(labels)) if labels else float(max(p["pos"][:, 1].max() for p in parts if p["kind"] == "stairs"))
    # CRTM floor numbers -> model heights: each platform level at its line's rail height.
    rail_top = {l: max(p["pos"][:, 1].max() for p in parts if track_line.get(p["colour"]) == l) for l in pts}
    level_y = {}
    for pf in station["platforms"]:
        if pf["level"] is not None and pf["line"] in rail_top:
            level_y.setdefault(str(pf["level"]), float(rail_top[pf["line"]]))

    out = {"file": f"models/{model.name}", "credit": "3D model by Albert Guillaumes Marcer, albertguillaumes.cat/estacions",
           "scale": round(float(s), 4), "rotation_deg": round(math.degrees(th) % 360, 2), "offset": [round(float(ox), 2), round(float(oz), 2)],
           "fit": {"points": [f"L{l} track" for l in use], "residuals_m": [per_line[l] for l in use]},
           "street_y": round(street_y, 2), "level_y": level_y, "hide_nodes_prefix": "Text", "track_lines": track_line}
    (ROOT / f"frontend/lab/{slug}.model.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    cfg_path = ROOT / f"scripts/stations/{slug}.json"
    if not cfg_path.exists():
        cfg_path.write_text(json.dumps({
            "station_file": f"frontend/lab/{slug}.json", "model": f"frontend/lab/models/{model.name}", "credit": out["credit"],
            "placement": {"scale": out["scale"], "rotation_deg": out["rotation_deg"], "offset": out["offset"], "street_y": out["street_y"],
                          "source": f"scripts/station_model_fit.py: model rails on CRTM tracks, median {per_line} m"},
            "track_lines": track_line,
            "depth_anchors": [],
        }, ensure_ascii=False, indent=2))
    print(f"street at model y {street_y:.2f}; levels {level_y} -> frontend/lab/{slug}.model.json")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("station")
    ap.add_argument("model", type=Path)
    a = ap.parse_args()
    main(a.station, a.model)
