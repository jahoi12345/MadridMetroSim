"""Rebuild a station in 3D from one of Albert Guillaumes's 2D station drawings (not his glTF models), for the
3D station prototype (frontend/lab/station3d.html shows it as the "Drawing model").

    uv run --with pillow --with scipy --with scikit-image python scripts/station3d_drawing.py \
        scripts/drawings/cuatro-caminos.json frontend/lab/cuatro-caminos.drawing.json

His drawings are parallel-projection (axonometric) views with floors, stairs and lifts in fixed colours. This:
1. Fits the view: rotation, tilt, scale and offset, from the CRTM track positions (the coloured rails in the
   drawing) and the horizontal position of each street entrance (horizontal position doesn't depend on height).
2. Fits the depth of each level. His drawings stretch depth, so the vertical scale is fitted separately:
   lift shafts give height differences directly, platform levels must sit 1.05 m above their track, the street
   is at the top of a street lift, and each stair should rise at about 30 degrees (a soft constraint). An outside
   depth figure (e.g. Metro de Madrid's for the deepest platforms) can be added with a weight.
3. Cuts the drawing into floor and stair pieces by colour and lifts each into 3D at its level.

The per-station config (scripts/drawings/<station>.json) says which piece is at which level, which levels each
stair joins, and where the lifts and entrances are in the drawing. Piece numbers are the order the pieces are
found in, which is fixed for a given drawing; pass --pieces to save a picture of them.
"""

from __future__ import annotations

import argparse
import io
import json
import math
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.optimize import least_squares
from skimage.measure import approximate_polygon, find_contours

ROOT = Path(__file__).resolve().parent.parent
FLOOR_COLOURS = [(216, 216, 224), (236, 236, 236)]
STAIR_COLOUR = (244, 224, 212)
TRACK_COLOURS = {"1": (40, 212, 252), "2": (252, 0, 0), "3": (252, 212, 0), "4": (176, 96, 36), "5": (148, 196, 36),
                 "6": (128, 128, 128), "7": (252, 160, 36), "8": (240, 120, 180), "9": (160, 40, 160), "10": (0, 72, 160),
                 "11": (0, 152, 64), "12": (164, 160, 28)}
PLATFORM_HEIGHT_M = 1.05  # platform edge above the rail head (1994 design standard)
STAIR_SLOPE = math.tan(math.radians(30))


def track_colour(cfg: dict, line: str):
    """A line's rail colour in the drawing (a config can override it: his Line 10 is sometimes pure blue)."""
    return tuple(cfg.get("track_colours", {}).get(line, TRACK_COLOURS[line]))


def entrance_points(cfg: dict, station: dict) -> list[tuple[list[float], list[float]]]:
    """(CRTM plan position, drawing pixel) per entrance the config places. `entrances_px` maps names to pixels, or is
    a list of {"name", "px", "crtm"} where CRTM repeats a name (two "Ascensor"s): "crtm" is that entrance's position."""
    ent = {e["name"]: e["pos"] for e in station["entrances"]}
    spec = cfg["entrances_px"]
    if isinstance(spec, dict):
        return [(ent[n], px) for n, px in spec.items() if n in ent]
    return [(e.get("crtm") or ent[e["name"]], e["px"]) for e in spec]


def colour_mask(im: np.ndarray, colour, tol: int = 10) -> np.ndarray:
    return np.abs(im - np.array(colour)).max(axis=2) <= tol


def pieces(im: np.ndarray) -> list[dict]:
    """Floor and stair pieces in a fixed order: floors first, then stairs, each in scan order."""
    floor = colour_mask(im, FLOOR_COLOURS[0]) | colour_mask(im, FLOOR_COLOURS[1])
    out = []
    for kind, m, min_px in (("floor", floor, 250), ("stairs", colour_mask(im, STAIR_COLOUR), 150)):
        lab, n = ndimage.label(m)
        for i in range(1, n + 1):
            mask = lab == i
            if mask.sum() >= min_px:
                out.append({"kind": kind, "mask": mask})
    return out


class View:
    """Parallel projection: plan (x east, z south, metres) and height y (metres, up) -> drawing pixels."""

    def __init__(self, yaw: float, tilt: float, scale: float, u0: float, v0: float, v_per_m: float):
        self.yaw, self.tilt, self.scale, self.u0, self.v0, self.v_per_m = yaw, tilt, scale, u0, v0, v_per_m
        c, s = math.cos(yaw), math.sin(yaw)
        self.J = scale * np.array([[c, s], [-s * math.sin(tilt), c * math.sin(tilt)]])
        self.Ji = np.linalg.inv(self.J)

    def project(self, xz, y) -> np.ndarray:
        q = np.atleast_2d(np.asarray(xz, float)) @ self.J.T
        return np.c_[q[:, 0] + self.u0, q[:, 1] + self.v0 - self.v_per_m * np.asarray(y, float)]

    def unproject(self, px, y) -> np.ndarray:
        px = np.atleast_2d(np.asarray(px, float))
        return np.c_[px[:, 0] - self.u0, px[:, 1] - self.v0 + self.v_per_m * np.asarray(y, float)] @ self.Ji.T


def seg_dists(P: np.ndarray, A: np.ndarray, B: np.ndarray) -> np.ndarray:
    d = B - A
    L = (d * d).sum(1)
    L[L == 0] = 1
    t = np.clip(((P[:, None, :] - A[None]) * d[None]).sum(2) / L[None], 0, 1)
    return np.sqrt(((P[:, None, :] - (A[None] + t[..., None] * d[None])) ** 2).sum(2)).min(1)


def fit_view(im: np.ndarray, cfg: dict, station: dict) -> tuple[list[float], dict[str, float]]:
    """Rotation, tilt, scale and offset from the rails and the entrances' horizontal positions. Each line's track
    gets its own height offset here (in pixels), turned into metres once the vertical scale is known."""
    blank = np.zeros(im.shape[:2], bool)
    for x0, y0, x1, y1 in cfg.get("blank", []):
        blank[y0:y1, x0:x1] = True
    rng = np.random.default_rng(0)
    rails, tracks = {}, {}
    for t in station["tracks"]:
        if cfg.get("fit_tracks") and t["line"] not in cfg["fit_tracks"]:
            continue  # e.g. a CRTM track known to be in the wrong place
        pts = np.array(t["points"], float)
        pts = pts[np.hypot(pts[:, 0], pts[:, 1]) < 220]
        if len(pts) >= 2:
            tracks.setdefault(t["line"], []).append(pts)
    for line in tracks:
        m = colour_mask(im, track_colour(cfg, line), 12) & ~blank
        lab, n = ndimage.label(m)
        sizes = ndimage.sum(m, lab, range(1, n + 1))
        m = np.isin(lab, [i + 1 for i, s in enumerate(sizes) if s >= 60])
        ys, xs = np.where(m)
        if len(xs):
            idx = rng.choice(len(xs), min(100, len(xs)), replace=False)
            rails[line] = np.c_[xs[idx], ys[idx]].astype(float)
    lines = sorted(rails)
    ent = {e["name"]: e["pos"] for e in station["entrances"]}
    pts = entrance_points(cfg, station)
    names = list(range(len(pts)))
    exz = np.array([q[0] for q in pts], float)
    eu = np.array([q[1][0] for q in pts], float)

    def view(p):
        return View(p[0], p[1], p[2], p[3], 0.0, 0.0)

    def resid(p):
        v = view(p)
        out = []
        for i, line in enumerate(lines):
            A, B = [], []
            for pl in tracks[line]:
                q = v.project(pl, 0) + [0, p[4 + i]]  # this line's rails, shifted down the drawing by its depth
                A.append(q[:-1]); B.append(q[1:])
            out.append(seg_dists(rails[line], np.vstack(A), np.vstack(B)))
        out.append(3 * (v.project(exz, 0)[:, 0] - eu))  # horizontal position only
        return np.concatenate(out)

    H, W = im.shape[:2]
    best = None
    lo = [-10, 0.05, 0.5, -5 * W] + [-5 * H] * len(lines)
    hi = [10, 1.5, 15, 5 * W] + [5 * H] * len(lines)
    for yaw in np.radians(np.arange(0, 360, 30)):
        for tilt, scale in ((0.4, 2.5), (0.8, 4.0), (0.6, 6.0)):
            p0 = [yaw, tilt, scale, W / 2] + [H / 2] * len(lines)
            r = least_squares(resid, p0, loss="soft_l1", f_scale=5, bounds=(lo, hi))
            if best is None or r.cost < best.cost:
                best = r
        if np.median(np.abs(best.fun)) < 4:  # good enough: stop trying other rotations
            break
    p = best.x
    rail_px = {line: float(p[4 + i]) for i, line in enumerate(lines)}
    r = resid(p)
    print(f"view: yaw {math.degrees(p[0]) % 360:.1f} deg, tilt {math.degrees(p[1]):.1f} deg, {p[2]:.2f} px/m; "
          f"rails within {np.median(np.abs(r[:-len(names)])):.1f} px (median), entrances within "
          f"{np.median(np.abs(r[-len(names):]) / 3) / p[2]:.1f} m")
    return list(p[:4]), rail_px


def ends(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The two ends of a stair piece along its length, upper one (in the drawing) first."""
    ys, xs = np.where(mask)
    xy = np.c_[xs, ys].astype(float)
    c = xy.mean(0)
    t = (xy - c) @ np.linalg.svd(xy - c, full_matrices=False)[2][0]
    a, b = xy[t < np.percentile(t, 6)].mean(0), xy[t > np.percentile(t, 94)].mean(0)
    return (a, b) if a[1] < b[1] else (b, a)


def fit_levels(cfg: dict, p: list[float], rail_px: dict, street_v: float, stair_px: list) -> tuple[float, dict]:
    """Vertical scale (px per metre) and the height of each level."""
    # A level with "fixed_m" (a height worked out from the drawing by hand, with its source) is not fitted.
    fixed = {k: float(lv["fixed_m"]) for k, lv in cfg["levels"].items() if "fixed_m" in lv}
    names = [k for k in cfg["levels"] if k != "street" and k not in fixed]
    ix = {k: i + 1 for i, k in enumerate(names)}
    J = View(p[0], p[1], p[2], 0, 0, 0).Ji

    def h(x, k):
        return 0.0 if k == "street" else fixed[k] if k in fixed else x[ix[k]]

    def resid(x):
        V = x[0]
        r = []
        for lift in cfg["lifts"]:
            if lift.get("weight", 1):
                r.append(lift["weight"] * (V * (h(x, lift["top"]) - h(x, lift["bottom"])) - (lift["bottom_px"] - lift["top_px"])))
        for a in cfg.get("depth_anchors", []):
            r.append(a["weight"] * (h(x, a["level"]) - a["m"]) * V / 10)
        for k, lv in cfg["levels"].items():
            if "track" in lv and lv["track"] in rail_px:
                rail_y = -(rail_px[lv["track"]] - street_v) / V
                r.append(2.0 * (rail_y - (h(x, k) - PLATFORM_HEIGHT_M)) * V)  # in px, like the lifts: rails are as precise
        for (top, bottom), s in stair_px:
            dy = h(x, s["bottom"]) - h(x, s["top"])
            run = np.linalg.norm(J @ np.array([bottom[0] - top[0], bottom[1] - top[1] + V * dy]))
            r.append(0.5 * (abs(dy) - STAIR_SLOPE * run))
        return np.array(r)

    x0 = [10.0] + [-5.0 - 3 * i for i in range(len(names))]
    sol = least_squares(resid, x0)
    # A level held only by stair slopes can run off (the slope rule fixes the size of a height difference, not its
    # direction). If the free fit does, refit within bounds and say which level needs pinning.
    lo, hi = [0.3] + [-400.0] * len(names), [200.0] + [100.0] * len(names)
    if not all(l < v < h for v, l, h in zip(sol.x, lo, hi)):
        sol = least_squares(resid, np.clip(x0, lo, hi), bounds=(lo, hi), x_scale="jac", max_nfev=20000)
        for k in names:
            if not (lo[ix[k]] + 1 < sol.x[ix[k]] < hi[ix[k]] - 1):
                print(f"WARNING: level {k} hit the fit's bound ({sol.x[ix[k]]:.0f} drawn m): pin it with a lift shaft or an anchor")
    return float(sol.x[0]), {"street": 0.0, **{k: round(float(sol.x[ix[k]]), 2) for k in names}, **fixed}


def outline(mask: np.ndarray, view: View, y: float) -> list[list[list[float]]]:
    """A floor piece as plan polygons: the outer edge first, then any holes."""
    m = ndimage.binary_closing(mask, iterations=3)
    m = m | small_holes(m)
    rings = []
    for c in find_contours(np.pad(m, 1).astype(float), 0.5):
        c = approximate_polygon(c, 1.2)
        if len(c) < 4:
            continue
        px = np.c_[c[:, 1] - 1, c[:, 0] - 1]
        area = 0.5 * abs(np.dot(px[:, 0], np.roll(px[:, 1], 1)) - np.dot(px[:, 1], np.roll(px[:, 0], 1)))
        if area < 40:
            continue
        rings.append((area, [[round(float(a), 2), round(float(b), 2)] for a, b in view.unproject(px, y)]))
    rings.sort(key=lambda r: -r[0])
    return [r[1] for r in rings]


def small_holes(m: np.ndarray, max_px: int = 400) -> np.ndarray:
    """Holes in a piece small enough to be lettering or a hidden corner, which get filled in."""
    holes = ndimage.binary_fill_holes(m) & ~m
    lab, n = ndimage.label(holes)
    sizes = ndimage.sum(holes, lab, range(1, n + 1))
    return np.isin(lab, [i + 1 for i, s in enumerate(sizes) if s <= max_px])


def stair_3d(top_px, bottom_px, y_top: float, y_bottom: float, view: View, mask=None, width=None) -> dict:
    a = view.unproject(top_px, y_top)[0]
    b = view.unproject(bottom_px, y_bottom)[0]
    if width is None and mask is not None:
        # Plan width: unproject every pixel at the height it would have along the flight, measure across it.
        ys, xs = np.where(mask)
        px = np.c_[xs, ys].astype(float)
        d = bottom_px - top_px
        t = np.clip(((px - top_px) @ d) / (d @ d), 0, 1)
        P = np.vstack([view.unproject(q[None], y_top + (y_bottom - y_top) * ti)[0] for q, ti in zip(px[::5], t[::5])])
        axis = (b - a) / (np.linalg.norm(b - a) or 1)
        across = (P - a) @ np.array([-axis[1], axis[0]])
        width = float(np.clip(np.percentile(across, 95) - np.percentile(across, 5), 1.2, 8))
    return {"a": [round(float(a[0]), 2), round(y_top, 2), round(float(a[1]), 2)],
            "b": [round(float(b[0]), 2), round(y_bottom, 2), round(float(b[1]), 2)], "width": round(width or 3, 2)}


def drawn_track(im: np.ndarray, cfg: dict, view: View, line: str, drawn: dict) -> dict | None:
    """A line's track as drawn (for lines whose CRTM track is wrong): the rails' pixels lifted to rail height,
    averaged into one centre line every few metres along their main direction."""
    level = next(k for k, lv in cfg["levels"].items() if lv.get("track") == line or line in lv.get("lines", []))
    blank = np.zeros(im.shape[:2], bool)
    for x0, y0, x1, y1 in cfg.get("blank", []):
        blank[y0:y1, x0:x1] = True
    m = colour_mask(im, track_colour(cfg, line), 12) & ~blank
    lab, n = ndimage.label(m)
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    m = np.isin(lab, [i + 1 for i, sz in enumerate(sizes) if sz >= 200])  # the rails, not chips or icons
    ys, xs = np.where(m)
    if not len(xs):
        return None
    P = view.unproject(np.c_[xs, ys], drawn[level] - PLATFORM_HEIGHT_M)
    c = P.mean(0)
    axis = np.linalg.svd(P - c, full_matrices=False)[2][0]
    t, off = (P - c) @ axis, (P - c) @ np.array([-axis[1], axis[0]])
    pts = []
    for t0 in np.arange(t.min(), t.max(), 4.0):
        sel = (t >= t0) & (t < t0 + 4)
        if sel.sum() >= 5:
            q = c + axis * (t0 + 2) + np.array([-axis[1], axis[0]]) * np.median(off[sel])
            pts.append([round(float(q[0]), 2), round(float(q[1]), 2)])
    return {"line": line, "points": pts} if len(pts) >= 2 else None


def remap_depths(cfg: dict, drawn: dict) -> dict:
    """Real depths from drawn ones, for drawings whose depth is stretched unevenly: straight lines between the
    anchored levels (and the street), and any level the config gives an assumed depth for takes that."""
    pts = sorted([(0.0, 0.0)] + [(drawn[a["level"]], a["m"]) for a in cfg["depth_anchors"] if a["level"] not in cfg.get("assumed_depths", {})])
    xs, ys = np.array([q[0] for q in pts]), np.array([q[1] for q in pts])

    def real(y):
        if y < xs[0]:
            return ys[0] + (y - xs[0]) * (ys[1] - ys[0]) / (xs[1] - xs[0])
        if y > xs[-1]:
            return ys[-1] + (y - xs[-1]) * (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
        return float(np.interp(y, xs, ys))

    return {k: round(float(cfg.get("assumed_depths", {}).get(k, real(y))), 2) for k, y in drawn.items()}


def calibrate(cfg: dict) -> dict:
    """Fit a drawing's view and level heights (steps 1 and 2 above). Also used by station_graph_authored.py.
    Returns the drawing, its pieces, the view, each level's height as drawn (for placing things in plan) and its
    real depth."""
    station = json.loads((ROOT / cfg["station_file"]).read_text())
    r = httpx.get(cfg["drawing"], timeout=60, headers={"User-Agent": "MadridMetroSim"})
    r.raise_for_status()
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    im = np.array(img).astype(int)
    parts = pieces(im)
    p, rail_px = fit_view(im, cfg, station)
    ent = {e["name"]: e["pos"] for e in station["entrances"]}
    flat = View(p[0], p[1], p[2], p[3], 0, 0)
    # Street level in the drawing: the top of a street lift, minus where its plan position alone puts it.
    street_xz = cfg["street_px"].get("crtm") or ent[cfg["street_px"]["entrance"]]
    street_v = cfg["street_px"]["y_px"] - flat.project(street_xz, 0)[0, 1]
    stair_px = [((ends(parts[s["comp"]]["mask"]) if "comp" in s else tuple(np.array(q, float) for q in s["px"])), s)
                for s in cfg["stairs"]]
    if cfg.get("depth_mode") == "remap":
        # Heights from the drawing alone place the pieces in plan; real depths are then mapped from them.
        V, drawn = fit_levels({**cfg, "depth_anchors": []}, p, rail_px, street_v, stair_px)
        levels = remap_depths(cfg, drawn)
    else:
        V, drawn = fit_levels(cfg, p, rail_px, street_v, stair_px)
        levels = drawn
    view = View(p[0], p[1], p[2], p[3], street_v, V)
    print(f"depth: {V:.2f} px/m (the plan scale alone would give {p[2] * math.cos(p[1]):.2f}); levels as drawn {drawn}")
    if levels is not drawn:
        print(f"real depths {levels}")
    return {"station": station, "img": img, "im": im, "parts": parts, "p": p, "rail_px": rail_px, "view": view,
            "drawn": drawn, "levels": levels, "V": V, "stair_px": stair_px}


def main(cfg_path: Path, out: Path, pieces_png: Path | None) -> None:
    cfg = json.loads(cfg_path.read_text())
    c = calibrate(cfg)
    station, img, im, parts, p, view, drawn, levels, V, stair_px = (
        c[k] for k in ("station", "img", "im", "parts", "p", "view", "drawn", "levels", "V", "stair_px"))
    if pieces_png:
        d = ImageDraw.Draw(img)
        for i, part in enumerate(parts):
            ys, xs = np.where(part["mask"])
            d.text((int(np.median(xs)) - 6, int(np.median(ys)) - 6), str(i), fill=(220, 0, 0) if part["kind"] == "floor" else (0, 0, 220))
        img.save(pieces_png)

    floors = []
    for level, ids in cfg["floors"].items():
        lv = cfg["levels"][level]
        for i in ids:
            rings = outline(parts[i]["mask"], view, drawn[level])
            if rings:
                floors.append({"piece": i, "level": level, "y": levels[level], "line": lv.get("track"),
                               "outline": rings[0], "holes": rings[1:]})
    stairs = []
    for (top, bottom), s in stair_px:
        mask = parts[s["comp"]]["mask"] if "comp" in s else None
        st = stair_3d(top, bottom, drawn[s["top"]], drawn[s["bottom"]], view, mask, s.get("width"))
        st["a"][1], st["b"][1] = levels[s["top"]], levels[s["bottom"]]
        stairs.append({**st, "piece": s.get("comp"), "from": s["top"], "to": s["bottom"]})
    for e in cfg.get("exits", []):
        # Entrance stairs are drawn cut short: keep their direction and run them up to the street at 30 degrees.
        top, bottom = ends(parts[e["comp"]]["mask"])
        y0 = levels[e["from"]]
        a = view.unproject(bottom, drawn[e["from"]])[0]
        guess = view.unproject(top, drawn[e["from"]] + 2)[0]  # direction only
        axis = (guess - a) / (np.linalg.norm(guess - a) or 1)
        b = a + axis * (-y0 / STAIR_SLOPE)
        stairs.append({"a": [round(float(b[0]), 2), 0.0, round(float(b[1]), 2)], "b": [round(float(a[0]), 2), y0, round(float(a[1]), 2)],
                       "width": 3.0, "piece": e["comp"], "from": "street", "to": e["from"], "exit": True})
    tracks = [t for t in (drawn_track(im, cfg, view, line, drawn) for line in cfg.get("drawn_tracks", [])) if t]
    # Where one level holds several lines' platforms, each platform piece takes the line of the nearest track.
    near = {}
    for t in station["tracks"]:
        if t["line"] not in {d["line"] for d in tracks}:
            near.setdefault(t["line"], []).append(np.array(t["points"], float))
    for t in tracks:
        near.setdefault(t["line"], []).append(np.array(t["points"], float))
    for f in floors:
        lines = [cfg["levels"][f["level"]].get("track")] + cfg["levels"][f["level"]].get("lines", [])
        if len(lines) > 1:
            mid = np.mean(f["outline"], axis=0)[None]
            f["line"] = min(lines, key=lambda l: min(seg_dists(mid, pl[:-1], pl[1:])[0] for pl in near.get(l, [])) if near.get(l) else 1e9)
    lifts = []
    for lift in cfg["lifts"]:
        x = (lift["x_px"][0] + lift["x_px"][1]) / 2
        xz = view.unproject([x, lift["top_px"] + 4], drawn[lift["top"]])[0]
        lifts.append({"x": round(float(xz[0]), 2), "z": round(float(xz[1]), 2), "top": levels[lift["top"]], "bottom": levels[lift["bottom"]]})

    data = {
        "source": cfg["credit"], "drawing": cfg["drawing"],
        "levels": levels, "level_names": {k: v["name"] for k, v in cfg["levels"].items()},
        "crtm_level_m": {k: levels[v] for k, v in cfg.get("crtm_levels", {}).items()},
        "track_y": {lv["track"]: round(levels[k] - PLATFORM_HEIGHT_M, 2) for k, lv in cfg["levels"].items() if "track" in lv},
        "floors": floors, "stairs": stairs, "lifts": lifts, "tracks": tracks,
        "fit": {"yaw_deg": round(math.degrees(p[0]) % 360, 2), "tilt_deg": round(math.degrees(p[1]), 2),
                "px_per_m": round(p[2], 3), "depth_px_per_m": round(V, 3),
                "depth_anchors": cfg.get("depth_anchors", []), "drawn_levels": drawn,
                "assumed_depths": cfg.get("assumed_depths", {})},
    }
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(floors)} floors, {len(stairs)} stairs, {len(lifts)} lifts -> {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--pieces", type=Path, help="save the drawing with each piece numbered")
    a = ap.parse_args()
    main(a.config, a.out, a.pieces)
