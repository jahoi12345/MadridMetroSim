#!/usr/bin/env python3
"""Convert a SketchUp COLLADA export of a Madrid Metro train into one compact GLB.

    uv run python scripts/convert_train_model.py [SRC_DIR] [--out web/public/intro/train.glb]

SRC_DIR holds ``model.dae`` plus its ``model/`` texture folder (default shown in --help).
The .dae and its images are treated as untrusted data: they are only parsed with
xml.etree and numpy, texture paths must stay inside SRC_DIR, nothing is executed.

What it does (numpy only, no loops over triangles):

1. Bakes the whole scene graph (matrices, instance_node, instance_geometry and the
   per-instance bind_material symbol -> material mapping) into world space, converts
   inches -> metres and Z-up -> Y-up, transforms normals by the inverse transpose.
2. SketchUp exports every face twice (front and back, opposite winding, opposite
   normal, often a different "back" material, exactly coincident).  Rendered with a
   double sided material they would z-fight, so exactly coincident triangles
   (same three vertices at 1 mm) are collapsed to one, keeping the side with a real
   (non default) material that faces away from the train's long axis.  Winding is then
   made to agree with the vertex normal so double sided lighting is correct.
3. Orients the train (min-area horizontal bounding rectangle, long side along +X),
   centres it on X/Z and puts the lowest point at y = 0.
4. Welds vertices (1 mm positions, int8 normals, 1/4096 uvs) into one primitive per
   resolved material; uint16 indices where a primitive has < 65536 vertices.
5. Computes crease (> 30 deg) and open-boundary edges from the final mesh and stores
   them as one LINES primitive in a node named ``edges`` (shortest dropped first when
   there are more than --max-edges).
6. If the file is bigger than --max-mb it is reduced in this order: (a) drop tiny pieces
   (instance bounding box diagonal below a growing threshold, no further than
   --max-drop-cm), (b) store normals as normalised int8 (KHR_mesh_quantization, which
   three.js GLTFLoader reads natively, no decoder needed; --float-normals disables it),
   (c) uint16 indices wherever a primitive has fewer than 65536 vertices (always on).
7. Writes the GLB by hand (struct + json) and re-reads it with an independent parser.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import struct
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
DEFAULT_SRC = REPO / "train-src"  # the unpacked COLLADA source of the train model
DEFAULT_OUT = REPO / "web" / "public" / "intro" / "train.glb"

# (x, y, z) -> (x, z, -y): COLLADA Z-up to glTF Y-up (a proper rotation, det = +1)
Z_TO_Y = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=np.float64)

GRID_MM = 1000.0          # positions are welded/quantised to 1 mm
UV_GRID = 4096.0          # uv quantisation (1/4096 of a texture repeat)
KEY_BITS = 21             # 21 bits per axis in packed position keys (2.1 km at 1 mm)
DEFAULT_MATERIAL_NAME = "material"   # SketchUp's name for its unpainted default material
T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:6.1f}s] {msg}", flush=True)


# --------------------------------------------------------------------------- parsing
def nums(text: str | None, dtype=np.float64) -> np.ndarray:
    if not text or not text.strip():
        return np.zeros(0, dtype=dtype)
    return np.fromstring(text, dtype=dtype, sep=" ")


def load_dae(path: Path) -> ET.Element:
    root = ET.parse(path).getroot()
    for el in root.iter():  # drop the XML namespace so tags are plain names
        if isinstance(el.tag, str) and el.tag.startswith("{"):
            el.tag = el.tag.rsplit("}", 1)[1]
    return root


def sniff_image(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def parse_materials(root: ET.Element, src_dir: Path) -> dict[str, dict]:
    """Resolve library_materials -> effect -> diffuse colour or texture image."""
    effects = {e.get("id"): e for e in root.find("library_effects")}
    images = {i.get("id"): (i.findtext("init_from") or "").strip() for i in root.find("library_images")}
    base = src_dir.resolve()
    out: dict[str, dict] = {}
    for m in root.find("library_materials"):
        rec = {"id": m.get("id"), "name": m.get("name") or m.get("id"), "rgba": [0.8, 0.8, 0.8, 1.0],
               "image": None, "mime": None, "image_name": None, "note": ""}
        out[m.get("id")] = rec
        eff = effects.get(m.find("instance_effect").get("url")[1:])
        prof = eff.find("profile_COMMON") if eff is not None else None
        tech = prof.find("technique") if prof is not None else None
        shader = next((c for c in tech if c.tag in ("lambert", "phong", "blinn", "constant")), None) if tech is not None else None
        if shader is None:
            rec["note"] = "no shader, default grey"
            continue
        params = {p.get("sid"): p for p in prof.findall("newparam")}
        diffuse = shader.find("diffuse")
        if diffuse is not None and diffuse.find("color") is not None:
            rec["rgba"] = [float(v) for v in nums(diffuse.findtext("color"))[:4]]
        elif diffuse is not None and diffuse.find("texture") is not None:
            sid = diffuse.find("texture").get("texture")
            img_id = sid
            p = params.get(sid)
            if p is not None and p.find("sampler2D") is not None:
                p = params.get((p.find("sampler2D").findtext("source") or "").strip())
            if p is not None and p.find("surface") is not None:
                img_id = (p.find("surface").findtext("init_from") or "").strip()
            rel = images.get(img_id)
            rec["rgba"] = [1.0, 1.0, 1.0, 1.0]
            if rel:
                f = (base / urllib.parse.unquote(rel)).resolve()
                if base not in f.parents or not f.is_file():
                    rec["note"] = f"texture {rel!r} missing or outside the source folder"
                else:
                    data = f.read_bytes()
                    mime = sniff_image(data)
                    if mime is None or len(data) > 8_000_000:
                        rec["note"] = f"texture {rel!r} is not a small png/jpeg"
                    else:
                        rec["image"], rec["mime"], rec["image_name"] = data, mime, f.name
            else:
                rec["note"] = "texture reference could not be resolved"
        elif shader.tag == "constant" and shader.find("transparent/color") is not None:
            # SketchUp edge colours: constant shading, colour stored in <transparent>
            rec["rgba"] = [float(v) for v in nums(shader.findtext("transparent/color"))[:3]] + [1.0]
        if len(rec["rgba"]) < 4:
            rec["rgba"] = (rec["rgba"] + [1.0] * 4)[:4]
    return out


def parse_geometries(root: ET.Element) -> dict[str, dict]:
    """geometry id -> {'tris': [(symbol, pos(T,3,3), nrm(T,3,3)|None, uv(T,3,2)|None)], 'lines': n}.
    Positions/normals/uvs are expanded per triangle corner in the file's own (inch, Z-up) space."""
    geoms: dict[str, dict] = {}
    for g in root.find("library_geometries"):
        mesh = g.find("mesh")
        rec = {"tris": [], "lines": 0, "skipped": 0}
        geoms[g.get("id")] = rec
        if mesh is None:
            continue
        src: dict[str, np.ndarray] = {}
        for s in mesh.findall("source"):
            fa = s.find("float_array")
            if fa is None or not (fa.text or "").strip():
                continue
            acc = s.find("technique_common/accessor")
            stride = int(acc.get("stride", 1)) if acc is not None else 1
            arr = nums(fa.text)
            if len(arr) != int(fa.get("count", len(arr))):
                raise ValueError(f"float_array count mismatch in {g.get('id')}")
            src[s.get("id")] = arr.reshape(-1, stride)
        vtx = mesh.find("vertices")
        vin = {i.get("semantic"): i.get("source")[1:] for i in vtx.findall("input")}
        for p in mesh:
            if p.tag == "lines":
                rec["lines"] += int(p.get("count", 0))
                continue
            if p.tag != "triangles":
                if p.tag in ("polylist", "polygons", "tristrips", "trifans", "linestrips"):
                    rec["skipped"] += int(p.get("count", 0))
                continue
            if not (p.findtext("p") or "").strip():
                continue
            ins = p.findall("input")
            stride = max(int(i.get("offset")) for i in ins) + 1
            idx = nums(p.findtext("p"), np.int64).reshape(-1, stride)
            if len(idx) != 3 * int(p.get("count")):
                raise ValueError(f"triangle count mismatch in {g.get('id')}")
            pos = nrm = uv = None
            for i in ins:
                sem, off, sid = i.get("semantic"), int(i.get("offset")), i.get("source")[1:]
                if sem == "VERTEX":
                    pos = src[vin["POSITION"]][idx[:, off]][:, :3]
                    if "NORMAL" in vin:
                        nrm = src[vin["NORMAL"]][idx[:, off]][:, :3]
                elif sem == "NORMAL":
                    nrm = src[sid][idx[:, off]][:, :3]
                elif sem == "TEXCOORD" and uv is None:
                    uv = src[sid][idx[:, off]][:, :2]
            rec["tris"].append((p.get("material"), pos.reshape(-1, 3, 3),
                                None if nrm is None else nrm.reshape(-1, 3, 3),
                                None if uv is None else uv.reshape(-1, 3, 2)))
    return geoms


def _local_matrix(node: ET.Element) -> np.ndarray:
    M = np.eye(4)
    for c in node:
        if c.tag == "matrix":
            M = M @ nums(c.text).reshape(4, 4)
        elif c.tag == "translate":
            T = np.eye(4); T[:3, 3] = nums(c.text)[:3]; M = M @ T
        elif c.tag == "scale":
            S = np.eye(4); S[0, 0], S[1, 1], S[2, 2] = nums(c.text)[:3]; M = M @ S
        elif c.tag == "rotate":
            x, y, z, deg = nums(c.text)[:4]
            a = np.array([x, y, z]) / (np.linalg.norm([x, y, z]) or 1.0)
            t = math.radians(deg); K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
            R = np.eye(4); R[:3, :3] = np.eye(3) + math.sin(t) * K + (1 - math.cos(t)) * (K @ K); M = M @ R
    return M


def collect_instances(root: ET.Element):
    """Walk the visual scene; returns [(geometry_id, 4x4 world matrix, {symbol: material_id}, name path)]."""
    lib_nodes = {n.get("id"): n for n in root.find("library_nodes")}
    scene_id = root.find("scene/instance_visual_scene").get("url")[1:]
    vscene = next(v for v in root.find("library_visual_scenes") if v.get("id") == scene_id)
    instances, counts = [], collections.Counter()
    node_uses: collections.Counter = collections.Counter()

    def visit(node, M, stack, path):
        for c in node:
            if c.tag == "node":
                if c.find("instance_camera") is not None or (c.get("name") or "").startswith("skp_camera"):
                    counts["camera nodes ignored"] += 1
                    continue
                visit(c, M @ _local_matrix(c), stack, path + [c.get("name") or c.get("id") or "?"])
            elif c.tag == "instance_node":
                tid = c.get("url")[1:]
                if tid in stack or tid not in lib_nodes:
                    counts["instance_node skipped (cycle/missing)"] += 1
                    continue
                counts["instance_node"] += 1
                t = lib_nodes[tid]
                node_uses[t.get("name") or tid] += 1
                visit(t, M @ _local_matrix(t), stack | {tid}, path + ["<" + (t.get("name") or tid) + ">"])
            elif c.tag == "instance_geometry":
                counts["instance_geometry"] += 1
                bind = {im.get("symbol"): im.get("target")[1:] for im in c.iter("instance_material")}
                instances.append((c.get("url")[1:], M, bind, "/".join(path)))
            elif c.tag in ("instance_controller", "instance_light"):
                counts[c.tag + " ignored"] += 1

    for n in vscene.findall("node"):
        visit(n, _local_matrix(n), frozenset(), [n.get("name") or n.get("id") or "?"])
    return instances, counts, node_uses


# --------------------------------------------------------------------------- baking
def bake(instances, geoms, materials, unit: float):
    """Expand every instance into world-space (metre, Y-up) triangles.  Returns a dict of per-corner arrays."""
    mat_ids: dict[str, int] = {}
    P, N, UV, MI, II = [], [], [], [], []
    n_unbound = 0
    S = np.diag([unit, unit, unit, 1.0])
    ntri = 0
    for k, (gid, M, bind, _path) in enumerate(instances):
        W = Z_TO_Y @ S @ M
        W3 = W[:3, :3]
        det = np.linalg.det(W3)
        Winv = np.linalg.inv(W3)
        for sym, pos, nrm, uv in geoms[gid]["tris"]:
            mid = bind.get(sym)
            if mid is None or mid not in materials:
                n_unbound += len(pos)
                mid = next(iter(materials))
            mi = mat_ids.setdefault(mid, len(mat_ids))
            T = len(pos)
            pw = pos.reshape(-1, 3) @ W3.T + W[:3, 3]
            if nrm is not None:
                nw = nrm.reshape(-1, 3) @ Winv
                ln = np.linalg.norm(nw, axis=1, keepdims=True)
                nw = np.where(ln > 1e-12, nw / np.maximum(ln, 1e-300), np.nan)
            else:
                nw = np.full((3 * T, 3), np.nan)
            pw, nw = pw.reshape(T, 3, 3), nw.reshape(T, 3, 3)
            uw = np.full((T, 3, 2), np.nan, dtype=np.float32) if uv is None else uv.astype(np.float32)
            if det < 0:  # mirrored instance: keep triangles' winding pointing the same way as their normals
                pw, nw, uw = pw[:, [0, 2, 1]], nw[:, [0, 2, 1]], uw[:, [0, 2, 1]]
            P.append(pw); N.append(nw.astype(np.float32)); UV.append(uw)
            MI.append(np.full(T, mi, np.int16)); II.append(np.full(T, k, np.int32))
            ntri += T
    mats = [None] * len(mat_ids)
    for mid, i in mat_ids.items():
        mats[i] = mid
    return {"P": np.concatenate(P), "N": np.concatenate(N), "UV": np.concatenate(UV),
            "M": np.concatenate(MI), "I": np.concatenate(II), "mat_ids": mats,
            "unbound": n_unbound}


def orient(P: np.ndarray, N: np.ndarray):
    """Rotate about Y so the long side of the minimum-area horizontal rectangle runs along +X;
    centre X/Z on 0 and put the lowest point at y = 0.  Works in place on P and N."""
    xz = P[:, :, [0, 2]].reshape(-1, 2)
    pts = xz[:: max(1, len(xz) // 300_000)]

    def extents(deg):
        a = math.radians(deg); c, s = math.cos(a), math.sin(a)
        u = pts[:, 0] * c + pts[:, 1] * s
        w = -pts[:, 0] * s + pts[:, 1] * c
        return u.max() - u.min(), w.max() - w.min()

    coarse = np.arange(0, 180, 0.5)
    d0 = coarse[int(np.argmin([np.prod(extents(d)) for d in coarse]))]
    fine = np.arange(d0 - 0.5, d0 + 0.5, 0.01)
    deg = float(fine[int(np.argmin([np.prod(extents(d)) for d in fine]))])
    eu, ew = extents(deg)
    if ew > eu:
        deg += 90.0
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    for A in (P, N):
        x, z = A[..., 0].copy(), A[..., 2].copy()
        A[..., 0] = x * c + z * s
        A[..., 2] = -x * s + z * c
    lo, hi = P.reshape(-1, 3).min(0), P.reshape(-1, 3).max(0)
    shift = np.array([-(lo[0] + hi[0]) / 2, -lo[1], -(lo[2] + hi[2]) / 2])
    P += shift
    return deg % 360.0, lo + shift, hi + shift


def corner_keys(P: np.ndarray, origin_mm: np.ndarray) -> np.ndarray:
    q = np.rint(P * GRID_MM).astype(np.int64) - origin_mm
    if q.min() < 0 or q.max() >= (1 << KEY_BITS):
        raise ValueError("model too large for 21 bit position keys")
    return (q[..., 0] << (2 * KEY_BITS)) | (q[..., 1] << KEY_BITS) | q[..., 2]


def face_normals(P: np.ndarray) -> np.ndarray:
    return np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])


def dedupe_two_sided(T: dict, is_default_mat: np.ndarray, centre_yz: np.ndarray):
    """Collapse exactly coincident triangles (same 3 vertices at 1 mm, any winding) to one.
    Returns (keep_index, stats).  Prefers a real material over SketchUp's default one, then the
    triangle facing away from the train's long axis."""
    P, N = T["P"], T["N"]
    n = len(P)
    ck = corner_keys(P, np.rint(P.reshape(-1, 3).min(0) * GRID_MM).astype(np.int64))
    sk = np.sort(ck, axis=1)
    cross = face_normals(P)
    area2 = np.linalg.norm(cross, axis=1)
    degenerate = (sk[:, 0] == sk[:, 1]) | (sk[:, 1] == sk[:, 2]) | (area2 < 1e-9)
    nv = np.nan_to_num(N.sum(axis=1), nan=0.0)
    nref = np.where((np.abs(nv).sum(1) > 0)[:, None], nv, cross)
    centroid = P.mean(axis=1)
    away = centroid[:, 1:] - centre_yz
    outward = (nref[:, 1:] * away).sum(1) > 0
    score = (~is_default_mat[T["M"]]).astype(np.int8) * 2 + outward.astype(np.int8)
    order = np.lexsort((-score.astype(np.int16), sk[:, 2], sk[:, 1], sk[:, 0]))
    s = sk[order]
    first = np.ones(n, bool)
    first[1:] = (s[1:] != s[:-1]).any(axis=1)
    keep = np.sort(order[first & ~degenerate[order]])
    stats = {"degenerate": int(degenerate.sum()),
             "groups_with_twins": int(n - first.sum()),
             "removed_coincident": int(n - first.sum())}
    return keep, stats


def fix_winding_and_normals(T: dict):
    """Make each triangle's winding agree with its vertex normal; fill missing normals (flat)."""
    P, N = T["P"], T["N"]
    fn = face_normals(P)
    ln = np.linalg.norm(fn, axis=1, keepdims=True)
    fnu = (fn / np.maximum(ln, 1e-30)).astype(np.float32)
    nsum = N.sum(axis=1)
    has = np.isfinite(nsum).all(1) & (np.abs(nsum).sum(1) > 0)
    flip = has & ((fn * np.nan_to_num(nsum)).sum(1) < 0)
    for key in ("P", "N", "UV"):
        A = T[key]
        A[flip] = A[flip][:, [0, 2, 1]]
    nmiss = ~np.isfinite(T["N"]).all(axis=(1, 2))
    T["N"][nmiss] = fnu[nmiss][:, None, :]
    return int(flip.sum()), int(nmiss.sum())


# --------------------------------------------------------------------------- welding
def weld_material(P, N, UV, textured: bool):
    """P (3T,3) float64 corners (metres), N (3T,3) float32, UV (3T,2) float32 or None.
    Returns (pos_mm int32 (V,3), nrm float32 (V,3), nq int8 (V,3), uv float32 (V,2)|None, idx uint32 (T,3))."""
    qp = np.rint(P * GRID_MM).astype(np.int64)
    org = qp.min(0)
    qp -= org
    if qp.max() >= (1 << KEY_BITS):
        raise ValueError("position range too large")
    k1 = (qp[:, 0] << (2 * KEY_BITS)) | (qp[:, 1] << KEY_BITS) | qp[:, 2]
    qn = np.rint(np.clip(N, -1, 1) * 127.0).astype(np.int64) + 127
    k2 = (qn[:, 0] << 16) | (qn[:, 1] << 8) | qn[:, 2]
    keys = [k1, k2]
    if textured:
        uv = np.nan_to_num(UV.astype(np.float64), nan=0.0)
        qu = np.rint(np.stack([uv[:, 0], 1.0 - uv[:, 1]], 1) * UV_GRID).astype(np.int64)  # glTF v is flipped
        keys += [qu[:, 0], qu[:, 1]]
    order = np.lexsort(keys[::-1])
    srt = [k[order] for k in keys]
    newv = np.ones(len(order), bool)
    newv[1:] = np.logical_or.reduce([s[1:] != s[:-1] for s in srt])
    vid_sorted = np.cumsum(newv) - 1
    idx = np.empty(len(order), np.int64)
    idx[order] = vid_sorted
    rep = order[newv]
    pos_mm = (qp[rep] + org).astype(np.int32)
    nq = (qn[rep] - 127).astype(np.float64)
    nl = np.linalg.norm(nq, axis=1, keepdims=True)
    nrm = (nq / np.maximum(nl, 1e-9)).astype(np.float32)
    uvo = None
    if textured:
        uvo = (qu[rep] / UV_GRID).astype(np.float32)
    return pos_mm, nrm, (qn[rep] - 127).astype(np.int8), uvo, idx.reshape(-1, 3).astype(np.uint32)


# --------------------------------------------------------------------------- edges
def build_edges(prims: list[dict], max_edges: int, crease_deg: float):
    """Crease + open-boundary edges of the position-welded final mesh as an indexed LINES set."""
    pos_all = np.concatenate([p["pos_mm"].astype(np.int64) for p in prims])
    org = pos_all.min(0)
    q = pos_all - org
    vkey = (q[:, 0] << (2 * KEY_BITS)) | (q[:, 1] << KEY_BITS) | q[:, 2]
    ukey, first_idx, pid = np.unique(vkey, return_index=True, return_inverse=True)
    pid = pid.ravel()
    upos = pos_all[first_idx].astype(np.float64) / GRID_MM
    tri_list, off = [], 0
    for p in prims:
        tri_list.append(p["idx"].astype(np.int64) + off)
        off += len(p["pos_mm"])
    tri = pid[np.concatenate(tri_list)]                      # (T,3) welded position ids
    corners = upos[tri]
    fn = face_normals(corners)
    fl = np.linalg.norm(fn, axis=1)
    fn = fn / np.maximum(fl, 1e-30)[:, None]
    nT, nV = len(tri), len(upos)
    a = np.concatenate([tri[:, 0], tri[:, 1], tri[:, 2]])
    b = np.concatenate([tri[:, 1], tri[:, 2], tri[:, 0]])
    tid = np.tile(np.arange(nT), 3)
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    ok = lo != hi
    lo, hi, tid = lo[ok], hi[ok], tid[ok]
    key = lo * nV + hi
    order = np.argsort(key, kind="stable")
    key, lo, hi, tid = key[order], lo[order], hi[order], tid[order]
    start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    cnt = np.diff(np.r_[start, len(key)])
    elo, ehi = lo[start], hi[start]
    cos_t = math.cos(math.radians(crease_deg))
    is_edge = cnt != 2                                       # boundary (1) or non-manifold (>2)
    two = np.flatnonzero(cnt == 2)
    d = np.abs((fn[tid[start[two]]] * fn[tid[start[two] + 1]]).sum(1))   # orientation independent
    is_edge[two[d < cos_t]] = True
    n_boundary, n_nonman = int((cnt == 1).sum()), int((cnt > 2).sum())
    n_crease = int(is_edge[two].sum())
    elo, ehi = elo[is_edge], ehi[is_edge]
    length = np.linalg.norm(upos[elo] - upos[ehi], axis=1)
    total = len(elo)
    if total > max_edges:
        keep = np.sort(np.argsort(-length, kind="stable")[:max_edges])
        elo, ehi, length = elo[keep], ehi[keep], length[keep]
    used, inv = np.unique(np.concatenate([elo, ehi]), return_inverse=True)
    inv = inv.ravel()
    seg = np.stack([inv[: len(elo)], inv[len(elo):]], 1).astype(np.uint32)
    info = {"crease": n_crease, "boundary": n_boundary, "nonmanifold": n_nonman, "candidates": int(total),
            "kept": int(len(elo)), "min_kept_len_m": float(length.min()) if len(length) else 0.0}
    return upos[used].astype(np.float32), seg, info


# --------------------------------------------------------------------------- GLB writer
class Bin:
    def __init__(self):
        self.parts, self.size, self.views, self.accessors = [], 0, [], []

    def view(self, data: bytes, target: int | None = None, stride: int | None = None) -> int:
        pad = (-self.size) % 4
        if pad:
            self.parts.append(b"\0" * pad); self.size += pad
        v = {"buffer": 0, "byteOffset": self.size, "byteLength": len(data)}
        if target:
            v["target"] = target
        if stride:
            v["byteStride"] = stride
        self.parts.append(data); self.size += len(data)
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, arr: np.ndarray, ctype: int, atype: str, target: int, minmax=False,
                 normalized=False, stride=None) -> int:
        a = {"bufferView": self.view(arr.tobytes(), target, stride), "componentType": ctype,
             "count": int(len(arr)), "type": atype}
        if normalized:
            a["normalized"] = True
        if minmax:
            a["min"] = [float(x) for x in arr.min(0)]
            a["max"] = [float(x) for x in arr.max(0)]
        self.accessors.append(a)
        return len(self.accessors) - 1

    def bytes(self) -> bytes:
        return b"".join(self.parts) + b"\0" * ((-self.size) % 4)


def srgb_to_linear(c):
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def estimate_size(prims, edges, images, int8_normals=False) -> int:
    n = sum(len(p["pos_mm"]) * (12 + (4 if int8_normals else 12) + (8 if p["uv"] is not None else 0)) +
            len(p["idx"]) * 3 * (2 if len(p["pos_mm"]) < 65536 else 4) for p in prims)
    if edges is not None:
        epos, eseg, _ = edges
        n += len(epos) * 12 + len(eseg) * 2 * (2 if len(epos) < 65536 else 4)
    return n + sum(len(i) for i in images) + 40_000


def write_glb(path: Path, prims, edges, materials, extras, raw_colours=False, int8_normals=False) -> int:
    b = Bin()
    gl_mats, gl_tex, gl_img, gl_samplers = [], [], [], [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
    img_by_hash: dict[str, int] = {}
    prim_json = []
    for p in prims:
        m = materials[p["mat_id"]]
        pbr = {"metallicFactor": 0.1, "roughnessFactor": 0.7}
        rgba = np.array(m["rgba"], dtype=np.float64)
        lin = rgba[:3] if raw_colours else srgb_to_linear(rgba[:3])
        pbr["baseColorFactor"] = [round(float(x), 5) for x in (*lin, rgba[3])]
        gm = {"name": m["name"], "doubleSided": True, "pbrMetallicRoughness": pbr}
        if rgba[3] < 0.999:
            gm["alphaMode"] = "BLEND"
        if p["uv"] is not None and m["image"] is not None:
            h = hashlib.sha1(m["image"]).hexdigest()
            if h not in img_by_hash:
                gl_img.append({"bufferView": b.view(m["image"]), "mimeType": m["mime"], "name": m["image_name"]})
                img_by_hash[h] = len(gl_img) - 1
            gl_tex.append({"sampler": 0, "source": img_by_hash[h]})
            pbr["baseColorTexture"] = {"index": len(gl_tex) - 1}
        gl_mats.append(gm)
        attrs = {"POSITION": b.accessor((p["pos_mm"] / GRID_MM).astype(np.float32), 5126, "VEC3", 34962, True),
                 "NORMAL": (b.accessor(np.pad(p["nq"], ((0, 0), (0, 1))), 5120, "VEC3", 34962, normalized=True, stride=4)
                            if int8_normals else b.accessor(p["nrm"], 5126, "VEC3", 34962))}
        if p["uv"] is not None:
            attrs["TEXCOORD_0"] = b.accessor(p["uv"], 5126, "VEC2", 34962)
        small = len(p["pos_mm"]) < 65536
        ind = p["idx"].reshape(-1).astype(np.uint16 if small else np.uint32)
        iacc = b.accessor(ind, 5123 if small else 5125, "SCALAR", 34963)
        prim_json.append({"attributes": attrs, "indices": iacc, "material": len(gl_mats) - 1})
    meshes = [{"name": "train", "primitives": prim_json}]
    nodes = [{"name": "train", "mesh": 0}]
    if edges is not None and len(edges[1]):
        epos, eseg, _ = edges
        small = len(epos) < 65536
        pa = b.accessor(epos, 5126, "VEC3", 34962, True)
        ia = b.accessor(eseg.reshape(-1).astype(np.uint16 if small else np.uint32), 5123 if small else 5125, "SCALAR", 34963)
        meshes.append({"name": "edges", "primitives": [{"attributes": {"POSITION": pa}, "indices": ia, "mode": 1}]})
        nodes.append({"name": "edges", "mesh": 1})
    gltf = {"asset": {"version": "2.0", "generator": "scripts/convert_train_model.py"},
            "extras": extras, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
            "nodes": nodes, "meshes": meshes, "materials": gl_mats, "accessors": b.accessors,
            "bufferViews": b.views, "buffers": [{"byteLength": len(b.bytes())}]}
    if gl_tex:
        gltf.update({"textures": gl_tex, "images": gl_img, "samplers": gl_samplers})
    if int8_normals:
        gltf["extensionsUsed"] = gltf["extensionsRequired"] = ["KHR_mesh_quantization"]
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    bin_ = b.bytes()
    total = 12 + 8 + len(js) + 8 + len(bin_)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total))
        f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\0")); f.write(bin_)
    return total


# --------------------------------------------------------------------------- verification
def verify_glb(path: Path) -> dict:
    """Independent re-read: struct + json + numpy only, nothing shared with the writer."""
    raw = Path(path).read_bytes()
    magic, ver, length = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF" and ver == 2 and length == len(raw), "bad GLB header"
    off, js, binb = 12, None, b""
    while off < len(raw):
        clen, ctype = struct.unpack_from("<I4s", raw, off)
        body = raw[off + 8: off + 8 + clen]
        if ctype == b"JSON":
            js = json.loads(body)
        elif ctype == b"BIN\0":
            binb = body
        off += 8 + clen
    ctypes = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    problems, acc_data = [], []
    for i, a in enumerate(js["accessors"]):
        v = js["bufferViews"][a["bufferView"]]
        dt = np.dtype(ctypes[a["componentType"]])
        n = a["count"] * ncomp[a["type"]]
        start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        elem = ncomp[a["type"]] * dt.itemsize
        stride = v.get("byteStride", elem)
        span = stride * (a["count"] - 1) + elem
        assert start + span <= len(binb), f"accessor {i} overruns the buffer"
        rawb = np.frombuffer(binb, dtype=np.uint8, count=span, offset=start)
        arr = np.lib.stride_tricks.as_strided(rawb, shape=(a["count"], elem), strides=(stride, 1)).copy().view(dt)
        arr = arr.reshape(a["count"], ncomp[a["type"]])
        if a.get("normalized"):
            arr = np.maximum(arr.astype(np.float64) / np.iinfo(dt).max, -1.0)
            ln = np.linalg.norm(arr, axis=1)
            if not (np.abs(ln - 1.0) < 0.05).all():
                problems.append(f"accessor {i}: normalised normals are not unit length")
        acc_data.append(arr)
        if arr.dtype.kind == "f" and not np.isfinite(arr).all():
            problems.append(f"accessor {i} has NaN/inf")
        if "min" in a and not (np.allclose(arr.min(0), a["min"], atol=1e-4) and np.allclose(arr.max(0), a["max"], atol=1e-4)):
            problems.append(f"accessor {i} min/max do not match its data")
    tris, lines, nprim = 0, 0, 0
    per_mat = collections.Counter()
    for m in js["meshes"]:
        for p in m["primitives"]:
            nprim += 1
            nvert = js["accessors"][p["attributes"]["POSITION"]]["count"]
            for sem, ai in p["attributes"].items():
                if js["accessors"][ai]["count"] != nvert:
                    problems.append(f"{m['name']}: attribute {sem} count differs from POSITION")
            ind = acc_data[p["indices"]].reshape(-1)
            if ind.size and int(ind.max()) >= nvert:
                problems.append(f"{m['name']}: index out of range")
            if p.get("mode", 4) == 4:
                if ind.size % 3:
                    problems.append("triangle index count not a multiple of 3")
                tris += ind.size // 3
                per_mat[js["materials"][p["material"]]["name"]] += ind.size // 3
            elif p["mode"] == 1:
                lines += ind.size // 2
    for t in js.get("textures", []):
        assert t["source"] < len(js["images"])
    for im in js.get("images", []):
        v = js["bufferViews"][im["bufferView"]]
        head = binb[v["byteOffset"]: v["byteOffset"] + 8]
        assert head[:4] in (b"\x89PNG", ) or head[:3] == b"\xff\xd8\xff", "embedded image is not png/jpeg"
    pos_acc = [js["accessors"][p["attributes"]["POSITION"]] for m in js["meshes"] for p in m["primitives"]]
    return {"file_bytes": len(raw), "nodes": len(js["nodes"]), "meshes": len(js["meshes"]), "primitives": nprim,
            "materials": len(js["materials"]), "textures": len(js.get("textures", [])), "images": len(js.get("images", [])),
            "accessors": len(js["accessors"]), "triangles": tris, "line_segments": lines,
            "pos_min": np.min([a["min"] for a in pos_acc], axis=0).tolist(),
            "pos_max": np.max([a["max"] for a in pos_acc], axis=0).tolist(),
            "index_types": dict(collections.Counter(js["accessors"][p["indices"]]["componentType"] for m in js["meshes"] for p in m["primitives"])),
            "extensions": js.get("extensionsRequired", []),
            "problems": problems, "extras": js.get("extras"), "bin_bytes": len(binb), "json_bytes": len(raw) - len(binb)}


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("src", nargs="?", default=DEFAULT_SRC, help="folder with model.dae and model/ textures")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output GLB")
    ap.add_argument("--max-mb", type=float, default=12.0, help="size target; reduced in the order tiny pieces, int8 normals")
    ap.add_argument("--max-edges", type=int, default=250_000)
    ap.add_argument("--crease-deg", type=float, default=30.0)
    ap.add_argument("--max-drop-cm", type=float, default=5.0, help="never drop pieces larger than this bbox diagonal")
    ap.add_argument("--float-normals", action="store_true", help="never use int8 normals (no KHR_mesh_quantization)")
    ap.add_argument("--raw-colours", action="store_true", help="write sRGB colours as-is into baseColorFactor (default converts to linear)")
    args = ap.parse_args()

    src = Path(args.src)
    dae = src / "model.dae"
    try:
        root = load_dae(dae)
    except PermissionError as e:
        print(f"Cannot read {dae}: {e}", file=sys.stderr)
        return 2
    unit_el = root.find("asset/unit")
    unit = float(unit_el.get("meter", 1.0)) if unit_el is not None else 1.0
    unit_name = unit_el.get("name", "meter") if unit_el is not None else "meter"
    up = (root.findtext("asset/up_axis") or "Y_UP").strip()
    if up != "Z_UP":
        print(f"warning: up_axis is {up}, this script assumes Z_UP", file=sys.stderr)
    log(f"parsed {dae.name}: unit {unit_name}={unit} m, up_axis {up}")

    materials = parse_materials(root, src)
    geoms = parse_geometries(root)
    instances, counts, node_uses = collect_instances(root)
    defined_tris = sum(len(t[1]) for g in geoms.values() for t in g["tris"])
    used = {i[0] for i in instances}
    log(f"{len(geoms)} geometries ({defined_tris} triangles, {sum(g['lines'] for g in geoms.values())} edge lines ignored), "
        f"{len(materials)} materials, {dict(counts)}")
    skipped = sum(g["skipped"] for g in geoms.values())
    if skipped:
        print(f"warning: {skipped} polylist/polygon primitives were skipped (unsupported)", file=sys.stderr)
    log(f"unused geometries: {len(set(geoms) - used)}; library nodes instanced: {dict(node_uses)}")

    T = bake(instances, geoms, materials, unit)
    n_baked = len(T["P"])
    log(f"baked {n_baked} triangles from {len(instances)} instance_geometry ({T['unbound']} with unbound material)")

    heading, lo, hi = orient(T["P"], T["N"])
    log(f"heading {heading:.2f} deg; bbox before drops: size {hi - lo} m")
    is_default = np.array([materials[m]["name"] == DEFAULT_MATERIAL_NAME for m in T["mat_ids"]])
    centre_yz = np.array([(lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2])
    keep, dstat = dedupe_two_sided(T, is_default, centre_yz)
    for k in ("P", "N", "UV", "M", "I"):
        T[k] = T[k][keep]
    nflip, nmiss = fix_winding_and_normals(T)
    n_dedup = len(T["P"])
    log(f"two-sided dedupe: {n_baked} -> {n_dedup} triangles ({dstat}); winding flipped to match normal: {nflip}; flat normals made: {nmiss}")

    # per-instance world bbox diagonals (instances own contiguous triangle ranges of the baked arrays)
    tri_min, tri_max = T["P"].min(axis=1), T["P"].max(axis=1)
    inst_of = T["I"]
    cut = np.flatnonzero(np.r_[True, inst_of[1:] != inst_of[:-1]])
    inst_ids = inst_of[cut]
    diag = np.zeros(len(instances))
    diag[inst_ids] = np.linalg.norm(np.maximum.reduceat(tri_max, cut) - np.minimum.reduceat(tri_min, cut), axis=1)
    tri_diag = diag[inst_of]

    target = int(args.max_mb * 1e6)
    thresholds_cm = [t for t in (0, 1, 2, 3, 5, 8, 12, 16, 20) if t <= max(args.max_drop_cm, 0)] or [0]
    int8 = False
    for thr_cm in thresholds_cm:
        sel = tri_diag >= thr_cm / 100.0
        prims = []
        for mi, mid in enumerate(T["mat_ids"]):
            s = sel & (T["M"] == mi)
            if not s.any():
                continue
            textured = materials[mid]["image"] is not None
            pos_mm, nrm, nq, uv, idx = weld_material(T["P"][s].reshape(-1, 3), T["N"][s].reshape(-1, 3),
                                                     T["UV"][s].reshape(-1, 2), textured)
            prims.append({"mat_id": mid, "pos_mm": pos_mm, "nrm": nrm, "nq": nq, "uv": uv, "idx": idx})
        edges = build_edges(prims, args.max_edges, args.crease_deg)
        imgs = list({hashlib.sha1(materials[p["mat_id"]]["image"]).hexdigest(): materials[p["mat_id"]]["image"]
                     for p in prims if p["uv"] is not None}.values())
        est_f, est_i = estimate_size(prims, edges, imgs), estimate_size(prims, edges, imgs, True)
        log(f"drop pieces < {thr_cm:>2} cm: {int(sel.sum())} triangles, {sum(len(p['pos_mm']) for p in prims)} vertices, "
            f"{len(edges[1])} edges, ~{est_f / 1e6:.1f} MB (~{est_i / 1e6:.1f} MB with int8 normals)")
        if est_f <= target:
            break
        if not args.float_normals and est_i <= target:
            int8 = True
            break
    est = est_f
    if est > target and not args.float_normals:
        int8 = True   # not enough, but still the smaller file
        est = est_i
    if est > target:
        print(f"warning: still above the {args.max_mb} MB target (~{est / 1e6:.1f} MB) after dropping pieces < {thr_cm} cm"
              f"{' and int8 normals' if int8 else ''}; see --max-drop-cm", file=sys.stderr)

    # final bbox, from the quantised vertices actually written
    allpos = np.concatenate([p["pos_mm"] for p in prims]) / GRID_MM
    bb_min, bb_max = allpos.min(0), allpos.max(0)
    names: dict[str, int] = {}
    mat_tris = collections.OrderedDict()
    for p in prims:
        nm = materials[p["mat_id"]]["name"]
        key = nm if nm not in names else f"{nm} [{p['mat_id']}]"
        names[nm] = 1
        mat_tris[key] = int(len(p["idx"]))
    n_final = int(sum(mat_tris.values()))
    dropped = int((~sel).sum())
    extras = {
        "bbox": {"min": [round(float(x), 3) for x in bb_min], "max": [round(float(x), 3) for x in bb_max], "unit": "m"},
        "triangles": n_final,
        "originalUnit": {"name": unit_name, "meter": unit},
        "materialTriangles": mat_tris,
        "source": {"triangles_baked": int(n_baked), "triangles_after_two_sided_dedupe": int(n_dedup),
                   "dropped_tiny_triangles": dropped, "drop_threshold_cm": thr_cm, "int8_normals": int8,
                   "edge_segments": int(len(edges[1]))},
    }
    out = Path(args.out)
    size = write_glb(out, prims, edges, materials, extras, args.raw_colours, int8)
    log(f"wrote {out} ({size / 1e6:.2f} MB)")

    v = verify_glb(out)
    print("\n=== verification (independent re-read) ===")
    for k in ("file_bytes", "json_bytes", "bin_bytes", "nodes", "meshes", "primitives", "materials", "textures", "images",
              "accessors", "triangles", "line_segments", "index_types", "extensions"):
        print(f"{k:>14}: {v[k]}")
    print(f"{'POSITION min':>14}: {np.round(v['pos_min'], 3).tolist()}\n{'POSITION max':>14}: {np.round(v['pos_max'], 3).tolist()}")
    print("problems:", v["problems"] or "none (no NaN, indices in range, min/max match)")
    sz = bb_max - bb_min
    print(f"\nbbox (m): length {sz[0]:.3f} x height {sz[1]:.3f} x width {sz[2]:.3f}; min {bb_min.tolist()} max {bb_max.tolist()}")
    print(f"triangles: defined {defined_tris}, baked {n_baked}, after two-sided dedupe {n_dedup}, "
          f"after tiny-piece drop ({thr_cm} cm) {n_final} (dropped {dropped}); edges: {edges[2]}")
    print("materials (draw calls):")
    for p in prims:
        m = materials[p["mat_id"]]
        what = f"texture {m['image_name']}" if p["uv"] is not None else "colour " + " ".join(f"{c:.3f}" for c in m["rgba"])
        print(f"  {m['name']:<34} {len(p['idx']):>8} tris {len(p['pos_mm']):>8} verts  {what}"
              + (f"  [{m['note']}]" if m["note"] else ""))
    return 1 if v["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
