"""Walking graph for a station authored by hand on one of Albert Guillaumes's 2D drawings, for stations he has no
3D model of. Same output as station_graph_gltf.py, so the 3D page and the walking times work the same way.

    uv run --with pillow --with scipy --with scikit-image python scripts/station_graph_authored.py \
        scripts/authored/cuatro-caminos.json

The authored file (scripts/authored/<station>.json) lists, in drawing pixels:
- floors: halls, corridors and platforms, each on a level (platforms also say their line). A floor is either an
  outline ("px"), or some of the drawing's colour pieces ("pieces", numbered as `station3d_drawing.py --pieces`
  shows them), optionally clipped to an outline ("clip_px") where a piece runs into a different floor;
- links: stairs, escalators and lifts, each from a point on one floor to a point on another (or a stair "piece" of
  the drawing, whose two ends are matched to the two floors whichever way round fits them best);
- entrances: a CRTM street entrance and the point on a floor its stairs (or lift) come down to;
- platform_sets: per line, the drawing's platform pieces. Platforms are not traced: each is a straight strip set
  alongside that line's rails (as drawn), on the side where its pieces lie, as long and as wide as they are. A link
  can land on "line:<n>", the nearest platform of that line.
The drawing's view and level heights come from its tracer config (scripts/drawings/<station>.json, fitted by
station3d_drawing.calibrate); a level's real depth can be overridden, with its source, in "real_depths".

Every link end is snapped onto the floor it names, so nothing can float; how far each end had to move is reported,
and anything over 3 m is an authoring mistake to fix. Writes frontend/lab/<station>.authored.json (the geometry,
for the 3D page) and frontend/lab/<station>.authored.graph.json (walking graph and routes).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree
from skimage.measure import approximate_polygon, find_contours

from station3d_drawing import PLATFORM_HEIGHT_M, ROOT, calibrate, colour_mask, ends, track_colour
from station_graph_gltf import build

GRID_M = 1.0
STAIR_SLOPE = 0.58      # rise per metre of a standard flight (30 degrees), for entrance stairs
SNAP_WARN_M = 3.0
JOIN_GAP_PX = 40        # parts of one floor this close in the drawing are joined (barrier lines, drawn gaps)


def polygon_mask(shape: tuple[int, int], px: list) -> np.ndarray:
    img = Image.new("1", (shape[1], shape[0]), 0)
    ImageDraw.Draw(img).polygon([tuple(q) for q in px], fill=1)
    return np.array(img, bool)


def floor_mask(f: dict, pieces: list[dict], shape: tuple[int, int]) -> np.ndarray:
    if "pieces" in f:
        m = np.zeros(shape, bool)
        for i in f["pieces"]:
            m |= pieces[i]["mask"]
        m = ndimage.binary_closing(m, iterations=2)
        if "clip_px" in f:
            m &= polygon_mask(shape, f["clip_px"])
        if f.get("hull"):
            # A straight platform hidden in places by shafts and stairs drawn in front: fill it out to its outline.
            from scipy.spatial import ConvexHull
            ys, xs = np.where(m)
            P = np.c_[xs, ys]
            m = polygon_mask(shape, P[ConvexHull(P).vertices].tolist())
        return m
    return polygon_mask(shape, f["px"])


RAIL_TO_EDGE_M = 1.5  # rail centre to platform edge


def platform_set(ps: dict, c: dict, cfg: dict, real: dict, tracks: list) -> list[dict]:
    """Platforms of one line: straight strips beside its drawn rails, one per side its pieces lie on. The rails'
    centre lines are added to `tracks` (the 3D page draws them instead of CRTM's)."""
    view, drawn, im = c["view"], c["drawn"], c["im"]
    lvl = ps["level"]
    blank = np.zeros(im.shape[:2], bool)
    for x0, y0, x1, y1 in cfg.get("blank", []):
        blank[y0:y1, x0:x1] = True
    m = colour_mask(im, track_colour(cfg, ps["line"]), 12) & ~blank
    lab, n = ndimage.label(m)
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    m = np.isin(lab, [i + 1 for i, sz in enumerate(sizes) if sz >= 200])
    ys, xs = np.where(m)
    R = view.unproject(np.c_[xs, ys].astype(float), drawn[lvl] - PLATFORM_HEIGHT_M)
    o = R.mean(0)
    axis = np.linalg.svd(R - o, full_matrices=False)[2][0]
    across = np.array([-axis[1], axis[0]])
    r_off = np.sort((R - o) @ across)
    # The rails: one or two lines across (two when the gap in the middle of their spread is wide).
    gaps = np.diff(r_off)
    k = int(np.argmax(gaps))
    rails = [float(np.median(r_off[:k + 1])), float(np.median(r_off[k + 1:]))] if gaps[k] > 2.5 else [float(np.median(r_off))]
    rt = (R - o) @ axis
    for r in rails:
        ends_ = [o + np.percentile(rt, q) * axis + r * across for q in (1, 99)]
        tracks.append({"line": ps["line"], "y": round(real[lvl] - PLATFORM_HEIGHT_M, 2), "points": np.array(ends_).round(2).tolist()})
    pm = np.zeros(im.shape[:2], bool)
    for i in ps["pieces"]:
        pm |= c["parts"][i]["mask"]
    ys, xs = np.where(pm)
    P = view.unproject(np.c_[xs, ys].astype(float), drawn[lvl])
    t, off = (P - o) @ axis, (P - o) @ across
    lo, hi = min(rails), max(rails)
    groups = {"low": off < lo - RAIL_TO_EDGE_M + 0.5, "high": off > hi + RAIL_TO_EDGE_M - 0.5}
    if len(rails) == 2 and hi - lo > 2 * RAIL_TO_EDGE_M + 2:
        groups["mid"] = (off > lo + RAIL_TO_EDGE_M - 0.5) & (off < hi - RAIL_TO_EDGE_M + 0.5)
    out = []
    for side, sel in groups.items():
        if sel.sum() < 200 or ("sides" in ps and side not in ps["sides"]):
            continue
        t0, t1 = np.percentile(t[sel], [1, 99])
        if side == "mid":
            a, b = lo + RAIL_TO_EDGE_M, hi - RAIL_TO_EDGE_M
        else:
            spread = np.percentile(np.abs(off[sel] - (lo if side == "low" else hi)), 90) - RAIL_TO_EDGE_M
            w = float(np.clip(spread, 2.5, ps.get("max_width", 8)))
            a, b = (lo - RAIL_TO_EDGE_M - w, lo - RAIL_TO_EDGE_M) if side == "low" else (hi + RAIL_TO_EDGE_M, hi + RAIL_TO_EDGE_M + w)
        tt, aa = np.meshgrid(np.arange(t0, t1 + 0.01, GRID_M), np.arange(a + 0.5, b, GRID_M))
        S = o + tt.ravel()[:, None] * axis + aa.ravel()[:, None] * across
        corners = [o + t0 * axis + a * across, o + t1 * axis + a * across, o + t1 * axis + b * across, o + t0 * axis + b * across]
        out.append({"id": f"L{ps['line']}-{side}", "name": f"Line {ps['line']} platform ({'between the tracks' if side == 'mid' else 'side'})",
                    "level": lvl, "line": ps["line"], "samples": np.c_[S, np.full(len(S), real[lvl])],
                    "outline": [np.array(corners).round(2).tolist()], "length_m": round(float(t1 - t0), 1), "width_m": round(float(b - a), 1)})
    return out


def mask_samples(mask: np.ndarray, view, drawn_y: float, y: float) -> np.ndarray:
    """A floor's pixels lifted to plan, one point per GRID_M cell."""
    ys, xs = np.where(mask)
    P = view.unproject(np.c_[xs, ys].astype(float), drawn_y)
    _, keep = np.unique(np.round(P / GRID_M), axis=0, return_index=True)
    return np.c_[np.round(P[keep] / GRID_M) * GRID_M, np.full(len(keep), y)]


def join_parts(m: np.ndarray, view, drawn_y: float, y: float, limit_px: float) -> list[np.ndarray]:
    """Level passages between the separate parts of one floor (split in the drawing by ticket-barrier lines, small
    gaps or a shaft drawn in front), wherever two parts come within limit_px of each other."""
    lab, n = ndimage.label(m)
    if n < 2:
        return []
    edges = []
    for i in range(1, n + 1):
        for j in range(i + 1, n + 1):
            A = np.c_[np.where(lab == i)][:, ::-1][::3]
            B = np.c_[np.where(lab == j)][:, ::-1][::3]
            if len(A) < 20 or len(B) < 20:
                continue
            d, k = cKDTree(B).query(A)
            a = int(np.argmin(d))
            if d[a] <= limit_px:
                pa, pb = view.unproject(np.array([A[a], B[k[a]]], float), drawn_y)
                edges.append(flight_samples(np.array([*pa, y]), np.array([*pb, y]), 2.0))
    return edges


def mask_outline(mask: np.ndarray, view, drawn_y: float) -> list:
    rings = []
    for c in find_contours(np.pad(mask, 1).astype(float), 0.5):
        c = approximate_polygon(c, 1.2)
        if len(c) >= 4:
            rings.append(view.unproject(np.c_[c[:, 1] - 1, c[:, 0] - 1], drawn_y).round(2).tolist())
    return sorted(rings, key=len, reverse=True)


def centre_line(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Points every 0.5 m along a flight, in order (joined end to end by the graph builder)."""
    return a + np.linspace(0, 1, max(2, int(np.linalg.norm(b[:2] - a[:2]) / 0.5) + 1))[:, None] * (b - a)


def flight_samples(a: np.ndarray, b: np.ndarray, width: float) -> np.ndarray:
    """Points along a straight flight from a to b (x, z, height), every 0.5 m along and 1 m across."""
    run = np.linalg.norm(b[:2] - a[:2])
    axis = (b[:2] - a[:2]) / (run or 1)
    across = np.array([-axis[1], axis[0]])
    offs = np.arange(-(width / 2) + 0.5, width / 2 - 0.49, 1.0) if width >= 1.5 else np.array([0.0])
    out = []
    for t in np.linspace(0, 1, max(2, int(run / 0.5) + 1)):
        base = a + t * (b - a)
        for o in offs:
            out.append([base[0] + o * across[0], base[1] + o * across[1], base[2]])
    return np.array(out)


def main(path: Path, overlay: Path | None = None) -> None:
    auth = json.loads(path.read_text())
    cfg = json.loads((ROOT / auth["drawing_config"]).read_text())
    c = calibrate(cfg)
    view, drawn, station = c["view"], c["drawn"], c["station"]
    real = {**c["levels"], **{k: v["m"] for k, v in auth.get("real_depths", {}).items()}}

    floors, parts = {}, []
    shape = c["im"].shape[:2]
    for f in auth["floors"]:
        m = floor_mask(f, c["parts"], shape)
        S = mask_samples(m, view, drawn[f["level"]], real[f["level"]])
        floors[f["id"]] = {"samples": S, "tree": cKDTree(S[:, :2]), "level": f["level"], "y": real[f["level"]],
                           "outline": mask_outline(m, view, drawn[f["level"]]), "line": f.get("line"), "name": f.get("name")}
        parts.append({"name": f["id"], "kind": "floor", "colour": "", "samples": S,
                      "line": f.get("line"), "platform_id": f["id"] if f.get("line") else None})
        if "pieces" in f:
            for k, J in enumerate(join_parts(m, view, drawn[f["level"]], real[f["level"]], f.get("join_gap_px", JOIN_GAP_PX))):
                parts.append({"name": f"{f['id']}-join{k}", "kind": "passage", "colour": "", "samples": J})
    tracks = []
    for ps in auth.get("platform_sets", []):
        for pf in platform_set(ps, c, cfg, real, tracks):
            S = pf["samples"]
            floors[pf["id"]] = {"samples": S, "tree": cKDTree(S[:, :2]), "level": pf["level"], "y": pf["y"] if "y" in pf else real[pf["level"]],
                                "outline": pf["outline"], "line": pf["line"], "name": pf["name"]}
            parts.append({"name": pf["id"], "kind": "floor", "colour": "", "samples": S, "line": pf["line"], "platform_id": pf["id"]})
            print(f"  platform {pf['id']}: {pf['length_m']} m long, {pf['width_m']} m wide")
    # "line:<n>": a link landing on whichever platform of that line is nearest.
    for line in {f["line"] for f in floors.values() if f["line"]}:
        S = np.vstack([f["samples"] for f in floors.values() if f["line"] == line])
        lv = next(f["level"] for f in floors.values() if f["line"] == line)
        floors[f"line:{line}"] = {"samples": S, "tree": cKDTree(S[:, :2]), "level": lv, "y": real[lv], "outline": [], "line": None, "name": None, "virtual": True}

    def end(e: dict) -> tuple[np.ndarray, float]:
        """A link end on its floor: the floor point nearest to where it was placed (and how far that is)."""
        fl = floors[e["floor"]]
        q = view.unproject(np.array([e["px"]], float), drawn[fl["level"]])[0]
        d, k = fl["tree"].query(q)
        return np.array([*fl["samples"][k, :2], fl["y"]]), float(d)

    links, snaps, drawn_links = [], [], []  # drawn_links: (from px, to px, kind) for the overlay
    for k, ln in enumerate(auth["links"]):
        if "piece" in ln:
            p1, p2 = ends(c["parts"][ln["piece"]]["mask"])
            fits = []
            for u, v in ((p1, p2), (p2, p1)):
                a_, ma_ = end({**ln["from"], "px": u.tolist()})
                b_, mb_ = end({**ln["to"], "px": v.tolist()})
                fits.append((ma_ + mb_, a_, ma_, b_, mb_))
            _, a, ma, b, mb = min(fits, key=lambda t: t[0])
        else:
            a, ma = end(ln["from"])
            # A lift needs only its top: its foot is found on the lower floor below it.
            b, mb = end(ln["to"]) if "px" in ln["to"] else (a.copy(), 0.0)
        snaps += [(f"link {k} ({ln['from']['floor']} -> {ln['to']['floor']}) start", ma), (f"link {k} end", mb)]
        to_px = lambda q, fid: view.project(q[:2], drawn[floors[fid]["level"]])[0]
        drawn_links.append((to_px(a, ln["from"]["floor"]), to_px(b, ln["to"]["floor"]), ln["kind"], max(ma, mb) > SNAP_WARN_M))
        if ln["kind"] == "lift":
            # Placed from its top end ("from"): a shaft's foot is often hidden behind a floor in the drawing. At the
            # bottom, a short level passage joins the shaft to the nearest point of the lower floor.
            fl = floors[ln["to"]["floor"]]
            d, kk = fl["tree"].query(a[:2])
            b = np.array([*fl["samples"][kk, :2], fl["y"]])
            snaps[-1] = (f"link {k} lift foot", float(d))
            lo, hi = sorted([a[2], b[2]])
            corners = np.array([[a[0] + dx, y, a[1] + dz] for dx in (-1.2, 1.2) for dz in (-1.2, 1.2) for y in (lo, hi)])
            parts.append({"name": f"lift{k}", "kind": "lift", "colour": "", "pos": corners, "tri": np.zeros((0, 3), int)})
            if d > 1:
                parts.append({"name": f"lift{k}-passage", "kind": "passage", "colour": "",
                              "samples": flight_samples(np.array([a[0], a[1], b[2]]), b, 2.0)})
            links.append({"kind": "lift", "x": float(a[0]), "z": float(a[1]), "top": float(hi), "bottom": float(lo)})
            continue
        parts.append({"name": f"link{k}", "kind": ln["kind"], "fixed_kind": True, "colour": "", "chain": True,
                      "samples": centre_line(a, b)})
        links.append({"kind": ln["kind"], "a": a.round(2).tolist(), "b": b.round(2).tolist(), "width": ln.get("width", 3.0)})

    ent_pos = {e["name"]: np.array(e["pos"], float) for e in station["entrances"]}  # a repeated name: give "crtm"
    street_tops = []
    for k, e in enumerate(auth.get("entrances", [])):
        bottom, moved = end(e["to"])
        snaps.append((f"entrance {e['name']}", moved))
        top = np.array(e["crtm"], float) if "crtm" in e else ent_pos[e["name"]]
        if e.get("kind") == "lift":
            corners = np.array([[top[0] + dx, y, top[1] + dz] for dx in (-1.2, 1.2) for dz in (-1.2, 1.2) for y in (bottom[2], 0.0)])
            parts.append({"name": f"entrance-lift{k}", "kind": "lift", "colour": "", "pos": corners, "tri": np.zeros((0, 3), int)})
            # A short level passage from the lift to the floor point, if they're apart.
            if np.linalg.norm(top - bottom[:2]) > 1:
                parts.append({"name": f"entrance-passage{k}", "kind": "passage", "colour": "",
                              "samples": flight_samples(np.array([top[0], top[1], bottom[2]]), bottom, 3.0)})
            links.append({"kind": "lift", "x": float(top[0]), "z": float(top[1]), "top": 0.0, "bottom": float(bottom[2])})
            continue
        # Stairs at a standard slope from the street point towards the floor point, then level to it.
        d = np.linalg.norm(bottom[:2] - top)
        run = min(d, abs(bottom[2]) / STAIR_SLOPE) if d > 0 else 0
        axis = (bottom[:2] - top) / (d or 1)
        foot = np.array([*(top + axis * run), bottom[2]])
        st = np.array([top[0], top[1], 0.0])
        street_tops.append(top.tolist())
        parts.append({"name": f"entrance{k}", "kind": "stairs", "fixed_kind": True, "colour": "", "chain": True, "samples": centre_line(st, foot)})
        links.append({"kind": "stairs", "a": st.round(2).tolist(), "b": foot.round(2).tolist(), "width": e.get("width", 3.0), "entrance": e["name"]})
        if d - run > 1:
            parts.append({"name": f"entrance-passage{k}", "kind": "passage", "colour": "", "samples": flight_samples(foot, bottom, e.get("width", 3.0))})
            links.append({"kind": "passage", "a": foot.round(2).tolist(), "b": bottom.round(2).tolist(), "width": e.get("width", 3.0)})

    graph_cfg = {"model": str(path.relative_to(ROOT)), "credit": "Authored on " + cfg["credit"].removeprefix("Traced from "),
                 "placement": {"scale": 1.0, "rotation_deg": 0.0, "offset": [0.0, 0.0], "street_y": 0.0}, "depth_anchors": [],
                 # Entrances are listed, so only their stair tops (exactly at street level) are street; a floor just
                 # below the street (Príncipe Pío's Cercanías level) is not, nor a flight passing street level on its
                 # way up to a viaduct (Aluche).
                 "street_tolerance_m": 0.25, "street_points": street_tops}
    graph = build(graph_cfg, station, parts)
    bad = [(name, m) for name, m in snaps if m > SNAP_WARN_M]
    graph["checks"]["snaps_over_3m"] = [[name, round(m, 1)] for name, m in bad]
    graph["checks"]["largest_snap_m"] = round(max([m for _, m in snaps if m < 99] or [0]), 1)

    slug = path.stem
    geometry = {
        "source": graph_cfg["credit"], "levels": real, "level_names": {k: v["name"] for k, v in cfg["levels"].items()},
        "crtm_level_m": {k: real[v] for k, v in cfg.get("crtm_levels", {}).items()},
        "floors": [{"id": k, "name": v["name"], "level": v["level"], "y": v["y"], "line": v["line"], "outline": v["outline"]}
                   for k, v in floors.items() if not v.get("virtual")],
        "links": links, "tracks": tracks,
        "real_depth_sources": {k: v.get("source") for k, v in auth.get("real_depths", {}).items()},
    }
    (ROOT / f"frontend/lab/{slug}.authored.json").write_text(json.dumps(geometry, ensure_ascii=False, separators=(",", ":")))
    (ROOT / f"frontend/lab/{slug}.authored.graph.json").write_text(json.dumps(graph, ensure_ascii=False, separators=(",", ":")))
    # For the editor (frontend/lab/author.html): the pieces as a label image (piece number + 1 in red and green),
    # and the authored file with the lists it needs.
    label = np.zeros((*shape, 3), np.uint8)
    for i, part in enumerate(c["parts"]):
        label[part["mask"]] = [(i + 1) // 256, (i + 1) % 256, 255 if part["kind"] == "stairs" else 128]
    Image.fromarray(label).save(ROOT / f"frontend/lab/{slug}.pieces.png")
    editor = {**auth, "authored_path": str(path.relative_to(ROOT)), "drawing": cfg["drawing"],
              "levels": [{"id": k, "name": v["name"], "m": real.get(k)} for k, v in cfg["levels"].items()],
              "entrance_names": [e["name"] for e in station["entrances"]],
              "pieces": [{"kind": part["kind"]} for part in c["parts"]],
              "snaps": [[name, round(m, 1)] for name, m in snaps]}
    (ROOT / f"frontend/lab/{slug}.authoring.json").write_text(json.dumps(editor, ensure_ascii=False, indent=1))
    ch = graph["checks"]
    print(f"{len(floors)} floors, {len(auth['links'])} links, {len(auth.get('entrances', []))} entrances; "
          f"{ch['largest_connected_share'] * 100:.0f}% connected ({ch['pieces_not_connected']} stray pieces); "
          f"{len(graph['platforms'])} platforms; largest snap {ch['largest_snap_m']} m")
    for name, m in bad:
        print(f"  CHECK: {name} moved {m:.1f} m to reach its floor")
    for g in ch["stray_groups"]:
        print(f"  NOT CONNECTED: {g['samples']} points on {', '.join(g['parts'])}")
    if overlay:
        # The authoring drawn back onto the drawing: floors tinted by level, links as lines between their (snapped)
        # ends, red where an end had to move more than SNAP_WARN_M.
        img = c["img"].convert("RGBA")
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        palette = [(230, 25, 75), (60, 180, 75), (0, 130, 200), (245, 130, 48), (145, 30, 180), (70, 240, 240),
                   (240, 50, 230), (128, 128, 0), (0, 128, 128), (170, 110, 40), (128, 0, 0)]
        lv_col = {lv: palette[i % len(palette)] for i, lv in enumerate(sorted({f["level"] for f in auth["floors"]}))}
        for f in auth["floors"]:
            m = floor_mask(f, c["parts"], shape)
            ys, xs = np.where(m)
            for x, y in zip(xs[::2], ys[::2]):
                d.point((int(x), int(y)), fill=(*lv_col[f["level"]], 110))
        for a_px, b_px, kind, bad_ in drawn_links:
            d.line([tuple(a_px), tuple(b_px)], fill=(220, 0, 0, 255) if bad_ else (0, 0, 0, 255), width=3)
            for q in (a_px, b_px):
                d.ellipse([q[0] - 4, q[1] - 4, q[0] + 4, q[1] + 4], outline=(220, 0, 0, 255) if bad_ else (0, 0, 0, 255), width=2)
        Image.alpha_composite(img, layer).save(overlay)
        print(f"overlay -> {overlay}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("authored", type=Path)
    ap.add_argument("--overlay", type=Path, help="save the authoring drawn back onto the drawing, to check it")
    a = ap.parse_args()
    main(a.authored.resolve(), a.overlay)
