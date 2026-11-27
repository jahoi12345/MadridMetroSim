"""Walking graph and walking times for a station from one of Albert Guillaumes's 3D models (glTF), for transfer-time
estimates and the 3D station prototype (frontend/lab/station3d.html shows the routes).

    uv run --with scipy python scripts/station_graph_gltf.py scripts/stations/cuatro-caminos.json \
        frontend/lab/cuatro-caminos.graph.json

His models colour every part by kind (floor, passage, stairs or escalator, lift, track) and each part is its own
mesh, so the walkable surface can be read straight off them:
1. Every upward-facing floor, passage and stair surface is sampled on a 1 m grid in plan.
2. Neighbouring samples are joined wherever the height step between them is walkable, across meshes too, so a stair
   that lands on a floor is connected to it even where the meshes don't share vertices.
3. Each lift joins the floors its shaft passes through, at a cost that includes waiting for it.
4. Platform sides are the samples beside each track mesh; street entrances are the walkable points at street level,
   named after the nearest CRTM entrance.
5. His models stretch depth, so heights are mapped onto real depths through anchors the station config gives
   (each with its source), before lengths and times are worked out.

The station config (scripts/stations/<station>.json) gives the model file, its placement on the map (the same fit the
3D page uses), the depth anchors and any assumptions. Times use the speeds in SPEEDS; they are estimates.
"""

from __future__ import annotations

import argparse
import base64
import heapq
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
KIND = {"b5b5c4": "floor", "d6d6d6": "passage", "e7c4ad": "stairs", "aac8ff": "lift", "7faaff": "lift", "ff9a00": "barrier",
        "2386b8": "track", "be0607": "track", "867d6f": "track"}
TRACK_LINE = {"2386b8": "1", "be0607": "2", "867d6f": "6"}  # extend as more models are added
WALKABLE = {"floor", "passage", "stairs", "escalator"}  # escalator: authored flights (glTF ones are found from stairs)
GRID_M = 1.0
LINK_M = 1.6          # samples this close in plan can be joined
RAIL_CLEAR_M = 1.5    # walkable points this close to a rail are trackbed, not platform
PLATFORM_REACH_M = 4  # floor this close to a line's rails is that line's platform
MAX_STEP = 0.35       # height step allowed between neighbours on the flat
MAX_SLOPE = 0.9       # rise per metre allowed between neighbours (stairs are ~0.6)
ESCALATOR_RISE_M = 6  # flights rising at least this much are taken to be escalators (the models don't say)
# Speeds in metres per second along the surface (Weidmann 1993; Fruin 1971), escalator ride speed (EN 115 nominal),
# and lift timings. Stated, not measured: these are the knobs to calibrate against timed transfers.
SPEEDS = {"walk": 1.34, "stairs_up": 0.55, "stairs_down": 0.70, "escalator": 0.50}
LIFT = {"wait_s": 30, "doors_s": 10, "speed": 1.0}


# ---------- glTF ----------

def load_gltf(path: Path) -> list[dict]:
    g = json.loads(path.read_text())
    bufs = [base64.b64decode(b["uri"].split(",", 1)[1]) if b["uri"].startswith("data:") else (path.parent / b["uri"]).read_bytes()
            for b in g["buffers"]]
    types = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}

    def accessor(i):
        a = g["accessors"][i]
        bv = g["bufferViews"][a["bufferView"]]
        dt, n = np.dtype(types[a["componentType"]]), width[a["type"]]
        stride = bv.get("byteStride") or dt.itemsize * n
        start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        raw = np.frombuffer(bufs[bv["buffer"]], np.uint8, stride * (a["count"] - 1) + dt.itemsize * n, start)
        rows = [raw[k * stride:k * stride + dt.itemsize * n] for k in range(a["count"])] if stride != dt.itemsize * n else None
        return np.array([np.frombuffer(r.tobytes(), dt) for r in rows]) if rows else raw.view(dt).reshape(-1, n)

    def matrix(n):
        if "matrix" in n:
            return np.array(n["matrix"]).reshape(4, 4).T
        x, y, z, w = n.get("rotation", [0, 0, 0, 1])
        R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        M = np.eye(4)
        M[:3, :3] = R @ np.diag(n.get("scale", [1, 1, 1]))
        M[:3, 3] = n.get("translation", [0, 0, 0])
        return M

    parts = []

    def walk(i, parent):
        n = g["nodes"][i]
        M = parent @ matrix(n)
        for prim in g["meshes"][n["mesh"]]["primitives"] if "mesh" in n else []:
            pos = accessor(prim["attributes"]["POSITION"]).astype(float)
            tri = accessor(prim["indices"]).astype(int).reshape(-1, 3) if "indices" in prim else np.arange(len(pos)).reshape(-1, 3)
            mat = g["materials"][prim["material"]] if "material" in prim else {}
            colour = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])[:3]  # glTF default: white
            hexcol = "".join(f"{round(c * 255):02x}" for c in colour)
            parts.append({"name": n.get("name", ""), "kind": KIND.get(hexcol), "colour": hexcol,
                          "pos": (np.c_[pos, np.ones(len(pos))] @ M.T)[:, :3], "tri": tri})
        for c in n.get("children", []):
            walk(c, M)

    for r in g["scenes"][g.get("scene", 0)]["nodes"]:
        walk(r, np.eye(4))
    return parts


# ---------- placement and depth ----------

class Placement:
    """Model coordinates -> map (x east, z south, metres) and real height (metres, street = 0)."""

    def __init__(self, cfg: dict):
        fit = cfg["placement"]
        self.s, self.street = fit["scale"], fit["street_y"]
        th = -math.radians(fit["rotation_deg"])
        self.c, self.sn = math.cos(th), math.sin(th)
        self.ox, self.oz = fit["offset"]
        anchors = sorted([(self.street, 0.0)] + [(a["model_y"], a["m"]) for a in cfg["depth_anchors"]])
        self.ay, self.am = np.array([a[0] for a in anchors]), np.array([a[1] for a in anchors])

    def plan(self, p: np.ndarray) -> np.ndarray:
        x, z = p[..., 0] * self.s, p[..., 2] * self.s
        return np.stack([x * self.c + z * self.sn + self.ox, -x * self.sn + z * self.c + self.oz], -1)

    def depth(self, y: np.ndarray) -> np.ndarray:
        """Piecewise-linear through the anchors; beyond them, the model's own scale."""
        y = np.asarray(y, float)
        out = np.interp(y, self.ay, self.am)
        lo, hi = y < self.ay[0], y > self.ay[-1]
        out[lo] = self.am[0] + (y[lo] - self.ay[0]) * self.s
        out[hi] = self.am[-1] + (y[hi] - self.ay[-1]) * self.s
        return out


# ---------- walkable samples ----------

def sample_surface(part: dict, pl: Placement) -> np.ndarray:
    """Points on a part's upward faces on a GRID_M grid in plan: rows of (x, z, real height)."""
    P = part["pos"]
    out = []
    for t in part["tri"]:
        a, b, c = P[t]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-9 or n[1] / np.linalg.norm(n) < 0.3:
            continue
        A, B, C = pl.plan(np.array([a, b, c]))
        ys = pl.depth(np.array([a[1], b[1], c[1]]))
        lo, hi = np.floor(np.minimum(np.minimum(A, B), C) / GRID_M), np.ceil(np.maximum(np.maximum(A, B), C) / GRID_M)
        gx, gz = np.meshgrid(np.arange(lo[0], hi[0] + 1) * GRID_M, np.arange(lo[1], hi[1] + 1) * GRID_M)
        q = np.c_[gx.ravel(), gz.ravel()]
        # Barycentric coordinates of the grid points in the triangle's plan projection.
        v0, v1, v2 = B - A, C - A, q - A
        den = v0[0] * v1[1] - v1[0] * v0[1]
        if abs(den) < 1e-9:
            continue
        u = (v2[:, 0] * v1[1] - v1[0] * v2[:, 1]) / den
        v = (v0[0] * v2[:, 1] - v2[:, 0] * v0[1]) / den
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        if inside.any():
            h = ys[0] + u[inside] * (ys[1] - ys[0]) + v[inside] * (ys[2] - ys[0])
            out.append(np.c_[q[inside], h])
    if not out:
        return np.zeros((0, 3))
    pts = np.vstack(out)
    # One sample per grid cell and height (a cell can hold a floor and a stair above it).
    key = np.c_[np.round(pts[:, :2] / GRID_M), np.round(pts[:, 2] / 0.5)]
    _, keep = np.unique(key, axis=0, return_index=True)
    return pts[np.sort(keep)]


def build(cfg: dict, station: dict, parts: list[dict] | None = None) -> dict:
    """Walking graph and routes. `parts` defaults to the config's glTF model; station_graph_authored.py passes its
    own: parts with ready-made "samples" (x, z, height rows), a fixed "kind", and a "line" on platforms."""
    pl = Placement(cfg)
    if parts is None:
        parts = load_gltf(ROOT / cfg["model"])
    track_lines = cfg.get("track_lines", TRACK_LINE)
    for p in parts:  # each model has its own track colours (station_model_fit.py matches them to lines)
        if p["colour"] in track_lines:
            p["kind"] = "track"
    nodes, node_part = [], []
    part_info = []
    for i, p in enumerate(parts):
        if p["kind"] not in WALKABLE:
            continue
        s = p["samples"] if "samples" in p else sample_surface(p, pl)
        rise = float(np.ptp(s[:, 2])) if len(s) else 0.0
        kind = p["kind"]
        if kind == "stairs" and not p.get("fixed_kind"):
            kind = "escalator" if rise >= ESCALATOR_RISE_M else "stairs"
        part_info.append({"part": i, "name": p["name"], "kind": kind, "rise": round(rise, 2)})
        nodes.append(s)
        node_part += [len(part_info) - 1] * len(s)
    X = np.vstack(nodes)
    node_part = np.array(node_part)
    kinds = np.array([part_info[k]["kind"] for k in node_part])

    # Rails: his platform slabs run under the tracks, so drop walkable points on or between a line's rails.
    rails = {}
    for p in parts:
        if p["kind"] == "track":
            r = sample_surface(p, pl)
            if len(r):
                rails.setdefault(track_lines.get(p["colour"], "?"), []).append(r)
    rails = {line: np.vstack(rs) for line, rs in rails.items()}
    drop = np.zeros(len(X), bool)
    for line, R in rails.items():
        rt = cKDTree(R[:, :2])
        d, k = rt.query(X[:, :2])
        same_level = np.abs(X[:, 2] - R[k, 2]) < 1.5
        drop |= same_level & (d < RAIL_CLEAR_M)
        # Between two rails of the line: rail points within 4 m on opposite sides.
        for i in np.where(same_level & (d < 4))[0]:
            near = R[rt.query_ball_point(X[i, :2], 4.0), :2] - X[i, :2]
            if len(near) > 1:
                u = near / (np.linalg.norm(near, axis=1, keepdims=True) + 1e-9)
                if (u @ u.T).min() < -0.8:
                    drop[i] = True
    X, node_part, kinds = X[~drop], node_part[~drop], kinds[~drop]

    # ---------- edges between neighbouring samples ----------
    tree = cKDTree(X[:, :2])
    edges = {}
    for i, j in tree.query_pairs(LINK_M):
        d = math.hypot(*(X[i, :2] - X[j, :2]))
        dy = X[j, 2] - X[i, 2]
        on_stairs = kinds[i] in ("stairs", "escalator") or kinds[j] in ("stairs", "escalator")
        if abs(dy) > (MAX_SLOPE * d if on_stairs else MAX_STEP):
            continue
        edges[(i, j)] = (d, dy)
    adj = [[] for _ in range(len(X))]

    def cost(i, j, d, dy):
        length = math.hypot(d, dy)
        k = kinds[i] if kinds[i] in ("stairs", "escalator") else kinds[j]
        if k == "escalator":
            return length / SPEEDS["escalator"]
        if k == "stairs" and abs(dy) > 0.05:
            return length / (SPEEDS["stairs_up"] if dy > 0 else SPEEDS["stairs_down"])
        return length / SPEEDS["walk"]

    for (i, j), (d, dy) in edges.items():
        adj[i].append((j, cost(i, j, d, dy), "walk"))
        adj[j].append((i, cost(j, i, d, -dy), "walk"))
    # Authored flights ("chain"): consecutive points are joined whatever their slope, timed as if no steeper than
    # 30 degrees (a drawing can make a flight look steeper than it is).
    for k, pi in enumerate(part_info):
        if parts[pi["part"]].get("chain"):
            ids = np.where(node_part == k)[0]
            for i, j in zip(ids, ids[1:]):
                d = math.hypot(*(X[i, :2] - X[j, :2]))
                dy = X[j, 2] - X[i, 2]
                d_eff = max(d, abs(dy) / 0.58)
                adj[i].append((j, cost(i, j, d_eff, dy), "walk"))
                adj[j].append((i, cost(j, i, d_eff, -dy), "walk"))

    # ---------- lifts ----------
    lifts, lift_street = [], []
    for p in parts:
        if p["kind"] != "lift":
            continue
        c = pl.plan(p["pos"]).mean(0)
        y0, y1 = pl.depth(np.array([p["pos"][:, 1].min(), p["pos"][:, 1].max()]))
        near = tree.query_ball_point(c, 3.5)
        stops = {}
        for k in near:
            if kinds[k] in ("floor", "passage") and y0 - 1.5 <= X[k, 2] <= y1 + 1.5:
                lvl = round(X[k, 2] * 2) / 2
                if lvl not in stops or math.hypot(*(X[k, :2] - c)) < math.hypot(*(X[stops[lvl], :2] - c)):
                    stops[lvl] = k
        stop_ids = sorted(stops.values(), key=lambda k: X[k, 2])
        # Merge stops within 2 m of height (one floor sampled at two heights).
        merged = []
        for k in stop_ids:
            if not merged or X[k, 2] - X[merged[-1], 2] > 2:
                merged.append(k)
        for a in merged:
            for b in merged:
                if a != b:
                    adj[a].append((b, LIFT["wait_s"] + LIFT["doors_s"] + abs(X[b, 2] - X[a, 2]) / LIFT["speed"], "lift"))
        lifts.append({"x": round(float(c[0]), 2), "z": round(float(c[1]), 2), "top": round(float(y1), 2), "bottom": round(float(y0), 2),
                      "stops": [round(float(X[k, 2]), 2) for k in merged],
                      "to_street": to_street(cfg, c, float(y1))})
        if lifts[-1]["to_street"]:
            lift_street.append((lifts[-1], merged))

    # ---------- platforms: given (authored), or each strip of floor alongside a line's rails ----------
    platforms = []
    info_of = {pi["part"]: k for k, pi in enumerate(part_info)}
    for i, p in enumerate(parts):
        if p.get("line") and i in info_of:
            ids = np.where(node_part == info_of[i])[0]
            if len(ids):
                platforms.append({"id": p.get("platform_id") or f"L{p['line']}-{chr(ord('a') + sum(q['line'] == p['line'] for q in platforms))}",
                                  "line": p["line"], "nodes": ids.tolist(), "y": round(float(np.median(X[ids, 2])), 2),
                                  "centre": [round(float(v), 2) for v in X[ids, :2].mean(0)]})
    for line, R in sorted(rails.items()) if not platforms else []:
        d, k = cKDTree(R[:, :2]).query(X[:, :2])
        # Stair landings at platform height count too: a platform with stairs set into it isn't split by them.
        cand = np.where((d <= PLATFORM_REACH_M) & (np.abs(X[:, 2] - R[k, 2]) < 1.5) & np.isin(kinds, ["floor", "passage", "stairs", "escalator"])
                        & ~((kinds == "stairs") | (kinds == "escalator")) | ((d <= PLATFORM_REACH_M) & (np.abs(X[:, 2] - R[k, 2]) < 0.4)))[0]
        # 2.5 m joins a platform across a stairwell opening; sides of a track are at least 2 * RAIL_CLEAR_M apart.
        pieces = [cand[g] for g in cluster(X[cand, :2], 2.5) if len(g) >= 10]
        # Only this station's platforms: a model can run on to the next station along the line.
        own = [np.array(q["pos"]) for q in station["platforms"] if q["line"] == line]
        if own:
            near_own = [ids for ids in pieces if min(math.dist(X[ids, :2].mean(0), o) for o in own) <= cfg.get("platform_max_m", 120)]
            pieces = near_own or pieces  # CRTM's platform points can be far off; never drop every platform of a line
        # One platform split along its length (a stair landing or openings): join pieces in line with each other
        # (less than 2.5 m apart across the track) with no rail between them.
        rail_tree = cKDTree(R[:, :2])
        rc = R[:, :2].mean(0)
        rail_axis = np.linalg.svd(R[:, :2] - rc, full_matrices=False)[2][0]
        across = np.array([-rail_axis[1], rail_axis[0]])
        merged = True
        while merged:
            merged = False
            for a in range(len(pieces)):
                for b in range(a + 1, len(pieces)):
                    A, B = X[pieces[a], :2], X[pieces[b], :2]
                    d, k = cKDTree(A).query(B)
                    j = int(np.argmin(d))
                    if d[j] > 15 or abs((A.mean(0) - B.mean(0)) @ across) > 2.5:
                        continue
                    seg = A[k[j]] + np.linspace(0, 1, max(2, int(d[j] / 0.5)))[:, None] * (B[j] - A[k[j]])
                    if rail_tree.query(seg)[0].min() > 1.0:
                        pieces[a] = np.concatenate([pieces[a], pieces[b]])
                        del pieces[b]
                        merged = True
                        break
                if merged:
                    break
        for ids in pieces:
            platforms.append({"id": f"L{line}-{chr(ord('a') + sum(p['line'] == line for p in platforms))}", "line": line,
                              "nodes": ids.tolist(), "y": round(float(np.median(X[ids, 2])), 2),
                              "centre": [round(float(v), 2) for v in X[ids, :2].mean(0)]})

    # ---------- street entrances: walkable points at street level, and lifts that reach it ----------
    # Within the tolerance either side of street level: an elevated platform (Aluche's viaduct) is not street.
    street = np.where(np.abs(X[:, 2] - street_level(cfg, X[:, :2])) <= cfg.get("street_tolerance_m", 1.5))[0]
    if cfg.get("street_points") and len(street):
        # Hand-authored: a flight passing street level (up to Aluche's viaduct) is street only at a listed entrance
        # top; street-level floors (Moncloa's interchange building) still are.
        at_top = cKDTree(np.array(cfg["street_points"])).query(X[street, :2])[0] <= 3.0
        street = street[at_top | ~np.isin(kinds[street], ["stairs", "escalator"])]
    ents = [{"nodes": street[g].tolist(), "centre": X[street[g], :2].mean(0), "lift": False} for g in cluster(X[street, :2], 8.0)] if len(street) else []
    for lift, stop_ids in lift_street:
        top = float(street_level(cfg, np.array([[lift["x"], lift["z"]]]))[0])
        X = np.vstack([X, [lift["x"], lift["z"], top]])
        kinds = np.append(kinds, "street")
        adj.append([])
        k = len(X) - 1
        for s_ in stop_ids:
            t = LIFT["wait_s"] + LIFT["doors_s"] + abs(X[s_, 2] - top) / LIFT["speed"]
            adj[k].append((s_, t, "lift"))
            adj[s_].append((k, t, "lift"))
        ents.append({"nodes": [k], "centre": np.array([lift["x"], lift["z"]]), "lift": True})
    # Name each after a CRTM entrance: closest pairs first, each CRTM entrance used once, lifts with lifts.
    pairs = sorted((math.dist(e["centre"], c["pos"]), i, j) for i, e in enumerate(ents) for j, c in enumerate(station["entrances"])
                   if e["lift"] == c["lift"])
    used_e, used_c = set(), set()
    for dist_m, i, j in pairs:
        if i in used_e or j in used_c or dist_m > cfg.get("entrance_match_m", 45):
            continue
        used_e.add(i)
        used_c.add(j)
        ents[i]["name"], ents[i]["crtm_m"] = station["entrances"][j]["name"], round(dist_m, 1)
    for i, e in enumerate(ents):
        e["id"] = f"E{i}"
        e.setdefault("name", None)
        e["centre"] = [round(float(v), 2) for v in e["centre"]]

    # ---------- walking times ----------
    targets = {**{p["id"]: p["nodes"] for p in platforms}, **{e["id"]: e["nodes"] for e in ents}}
    results = []
    for src_id, src in targets.items():
        searches = {mode: dijkstra(adj, src, lifts=(mode == "any")) for mode in ("any", "no_lift")}
        for dst_id, dst in targets.items():
            if dst_id == src_id or same_line(src_id, dst_id, platforms):
                continue
            row = {"from": src_id, "to": dst_id}
            for mode, (dist, prev) in searches.items():
                j = min(dst, key=lambda k: dist.get(k, math.inf))
                if j not in dist:
                    row[mode] = None
                    continue
                path = [j]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                path.reverse()
                row[mode] = {**straighten(path, X, kinds, adj, tree), "grid_seconds": round(dist[j], 1)}
            results.append(row)

    comps = components(adj)
    # Which parts each disconnected group is made of (for fixing authored stations).
    label = np.full(len(adj), -1)
    for i in range(len(adj)):
        if label[i] < 0:
            stack, label[i] = [i], i
            while stack:
                u = stack.pop()
                for v, _, _ in adj[u]:
                    if label[v] < 0:
                        label[v] = i
                        stack.append(v)
    groups = sorted(np.unique(label[:len(node_part)], return_counts=True)[1].tolist(), reverse=True)
    stray = []
    for lab, n in zip(*np.unique(label[:len(node_part)], return_counts=True)):
        if n < max(groups) and n >= 5:
            names = sorted({part_info[node_part[k]]["name"] for k in np.where(label[:len(node_part)] == lab)[0]})
            stray.append({"samples": int(n), "parts": names})
    return {
        "model": cfg["model"], "credit": cfg["credit"],
        "nodes": [[round(float(v), 2) for v in row] for row in X], "node_kind": kinds.tolist(),
        "parts": part_info, "lifts": lifts, "platforms": platforms, "entrances": ents, "routes": results,
        "checks": {"walkable_samples": int(len(X)), "links": len(edges), "pieces_not_connected": comps[1],
                   "stray_groups": sorted(stray, key=lambda g: -g["samples"]),
                   "largest_connected_share": comps[0]},
        "assumptions": {"speeds_m_per_s": SPEEDS, "lift": LIFT, "escalator_if_rise_at_least_m": ESCALATOR_RISE_M,
                        "depth_anchors": cfg["depth_anchors"], "grid_m": GRID_M},
    }


def street_level(cfg: dict, P: np.ndarray) -> np.ndarray:
    """Height of the street above each plan point (x, z): 0 (the config's street_y), except within a "street_marks"
    point's radius, where the model puts the street at that mark's height. A model can follow the terrain: Albert's
    Sol model has its Gran Via end at street_y and the Puerta del Sol entrances, marked by his "Acces" labels, some
    11-14 m lower."""
    out = np.zeros(len(P))
    for m in cfg.get("street_marks", []):
        out[np.hypot(P[:, 0] - m["pos"][0], P[:, 1] - m["pos"][1]) <= m.get("radius_m", 12.0)] = m["height"]
    return out


def to_street(cfg: dict, c: np.ndarray, top: float) -> bool:
    """Does a lift shaft reach the street? Its top at or above street level (a model's shafts can stick up past it).
    Hand-authored (street_points given), a shaft topping out well above the street goes up to a raised floor
    instead: Aluche's viaduct, Chamartín's Renfe platforms; its street entrance lifts end exactly at street level."""
    street, tol = street_level(cfg, c[None])[0], cfg.get("street_tolerance_m", 1.5)
    return bool(top >= street - tol and (not cfg.get("street_points") or top <= street + tol))


def same_line(a: str, b: str, platforms: list[dict]) -> bool:
    la = next((p["line"] for p in platforms if p["id"] == a), None)
    lb = next((p["line"] for p in platforms if p["id"] == b), None)
    return la is not None and la == lb


def cluster(P: np.ndarray, r: float) -> list[np.ndarray]:
    tree = cKDTree(P)
    seen, groups = np.zeros(len(P), bool), []
    for i in range(len(P)):
        if seen[i]:
            continue
        stack, g = [i], []
        seen[i] = True
        while stack:
            k = stack.pop()
            g.append(k)
            for m in tree.query_ball_point(P[k], r):
                if not seen[m]:
                    seen[m] = True
                    stack.append(m)
        groups.append(np.array(g))
    return groups


def dijkstra(adj, sources, lifts=True):
    dist, prev, heap = {}, {}, [(0.0, s) for s in sources]
    for s in sources:
        dist[s] = 0.0
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, math.inf):
            continue
        for v, w, how in adj[u]:
            if how == "lift" and not lifts:
                continue
            nd = d + w
            if nd < dist.get(v, math.inf):
                dist[v], prev[v] = nd, u
                heapq.heappush(heap, (nd, v))
    return dist, prev


def components(adj) -> tuple[float, int]:
    seen, sizes = [False] * len(adj), []
    for i in range(len(adj)):
        if seen[i]:
            continue
        stack, n = [i], 0
        seen[i] = True
        while stack:
            u = stack.pop()
            n += 1
            for v, _, _ in adj[u]:
                if not seen[v]:
                    seen[v] = True
                    stack.append(v)
        sizes.append(n)
    sizes.sort(reverse=True)
    return round(sizes[0] / len(adj), 3), sum(1 for s in sizes[1:] if s >= 5)


def straighten(path: list[int], X: np.ndarray, kinds: np.ndarray, adj, tree: cKDTree) -> dict:
    """Pull a grid route taut and time it. The grid only steps in 8 directions, so a route found on it zig-zags;
    from each point, jump to the furthest later point reachable in a straight line, i.e. every 0.5 m along the line
    there is walkable ground within 0.75 m at the line's height (so it can't cut through a wall, off a landing, or
    across a change between floor and stairs). Lift rides are kept as they are. Each straight piece is timed at the
    speed for what it crosses (walk, stairs up or down, escalator)."""
    def clear(a: np.ndarray, b: np.ndarray) -> bool:
        # Never steeper than a walkable slope (stacked floors are directly above each other), and checked every
        # 0.5 m of 3D length, so a drop between floors can't pass on its two end points alone.
        if abs(b[2] - a[2]) > MAX_SLOPE * math.dist(a[:2], b[:2]) + MAX_STEP:
            return False
        n = max(2, int(math.dist(a, b) / 0.5) + 1)
        q = a + np.linspace(0, 1, n)[:, None] * (b - a)
        for k, near in enumerate(tree.query_ball_point(q[:, :2], 0.75)):
            if not near or np.min(np.abs(X[near, 2] - q[k, 2])) > 0.5:
                return False
        return True

    def piece_time(i: int, j: int) -> float:
        """Straight piece from path[i] to path[j], timed by what most of the grid route between them was."""
        by = {"walk": 0.0, "up": 0.0, "down": 0.0, "escalator": 0.0}
        for a, b in zip(path[i:j], path[i + 1:j + 1]):
            k = {kinds[a], kinds[b]}
            dy = X[b, 2] - X[a, 2]
            cls = "escalator" if "escalator" in k else ("up" if dy > 0.05 else "down" if dy < -0.05 else "walk") if "stairs" in k else "walk"
            by[cls] += math.dist(X[a], X[b])
        cls = max(by, key=by.get)
        speed = {"walk": SPEEDS["walk"], "up": SPEEDS["stairs_up"], "down": SPEEDS["stairs_down"], "escalator": SPEEDS["escalator"]}[cls]
        return math.dist(X[path[i]], X[path[j]]) / speed

    keep, seconds, lift_steps = [0], 0.0, set()
    i = 0
    while i < len(path) - 1:
        a, b = path[i], path[i + 1]
        lift = next((w for v, w, how in adj[a] if v == b and how == "lift"), None)
        if lift is not None and not any(v == b and how == "walk" for v, _, how in adj[a]):
            seconds += lift
            lift_steps.add(len(keep) - 1)
            i += 1
            keep.append(i)
            continue
        # Furthest later point in a straight line, stopping at the next lift ride.
        j = i + 1
        end = next((k for k in range(i + 1, len(path) - 1)
                    if not any(v == path[k + 1] and how == "walk" for v, _, how in adj[path[k]])), len(path) - 1)
        for k in range(end, i + 1, -1):
            if clear(X[path[i]], X[path[k]]):
                j = k
                break
        seconds += piece_time(i, j)
        i = j
        keep.append(i)
    P = X[[path[k] for k in keep]]
    steps = np.diff(P, axis=0)
    walked = [k for k in range(len(steps)) if k not in lift_steps]
    return {"seconds": round(seconds, 1),
            "metres": round(float(sum(np.linalg.norm(steps[k]) for k in walked)), 1),
            "up_m": round(float(np.clip(steps[:, 2], 0, None).sum()), 1),
            "down_m": round(float(np.clip(-steps[:, 2], 0, None).sum()), 1),
            "uses_lift": bool(lift_steps), "path": [[round(float(v), 2) for v in row] for row in P]}


def simplify(path: list[int], X: np.ndarray) -> list[int]:
    """Drop points that lie on a straight run, to keep routes small for the page."""
    if len(path) < 3:
        return path
    keep = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        u, v = X[b] - X[a], X[c] - X[b]
        if np.linalg.norm(np.cross(u, v)) > 0.05 * np.linalg.norm(u) * np.linalg.norm(v):
            keep.append(b)
    keep.append(path[-1])
    return keep


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    cfg = json.loads(a.config.read_text())
    station = json.loads((ROOT / cfg["station_file"]).read_text())
    data = build(cfg, station)
    a.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    ch = data["checks"]
    print(f"{ch['walkable_samples']} samples, {ch['links']} links, {ch['largest_connected_share'] * 100:.0f}% in one connected piece "
          f"({ch['pieces_not_connected']} other pieces); {len(data['platforms'])} platforms, {len(data['entrances'])} entrances, "
          f"{len(data['lifts'])} lifts -> {a.out}")
