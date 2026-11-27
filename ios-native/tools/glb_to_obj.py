"""web/public/intro/train.glb -> an OBJ + MTL + textures, for tools/convert_train.swift to turn into train.usdz.

Leaves out what the web's loader leaves out (web/src/intro/stage/loadModel.js): the line-art edges, the yellow
interior handrails and the bogies' aluminium (75% of the triangles, unseen in a track-level pass), and stands the
train 3.7 m tall, centred, floor on y = 0, running along X.
    uv run python ios-native/tools/glb_to_obj.py web/public/intro/train.glb <out dir>"""
import json, os, struct, sys
import numpy as np

HIDDEN = {"Color_D04", "__Metal_Aluminum_Anodized_1", "__Metal_Aluminum_Anodized_1_0"}
HEIGHT = 3.7
TYPES = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
data = open(src, "rb").read()
jlen = struct.unpack("<I", data[12:16])[0]
js = json.loads(data[20:20 + jlen])
bin_start = 20 + jlen + 8
binary = data[bin_start:]


def accessor(i):
    a = js["accessors"][i]
    bv = js["bufferViews"][a["bufferView"]]
    dt = TYPES[a["componentType"]]
    n, k = a["count"], SIZES[a["type"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride", 0)
    item = np.dtype(dt).itemsize * k
    if stride and stride != item:
        raw = np.frombuffer(binary, dtype=np.uint8, count=stride * (n - 1) + item, offset=off)
        arr = np.lib.stride_tricks.as_strided(raw, shape=(n, item), strides=(stride, 1)).copy().view(dt).reshape(n, k)
    else:
        arr = np.frombuffer(binary, dtype=dt, count=n * k, offset=off).reshape(n, k)
    arr = arr.astype(np.float64)
    if a.get("normalized"):
        arr = np.maximum(arr / {np.int8: 127, np.uint8: 255, np.int16: 32767, np.uint16: 65535}[dt], -1)
    return arr


# Textures, written out as files.
tex_files = {}
for i, img in enumerate(js.get("images", [])):
    bv = js["bufferViews"][img["bufferView"]]
    ext = "png" if img.get("mimeType") == "image/png" else "jpg"
    name = f"tex{i}.{ext}"
    with open(os.path.join(out, name), "wb") as f:
        f.write(binary[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]])
    tex_files[i] = name

node = next(n for n in js["nodes"] if n.get("name") == "train")
mesh = js["meshes"][node["mesh"]]
groups = []
for p in mesh["primitives"]:
    if p.get("mode", 4) != 4:
        continue
    mat = js["materials"][p["material"]]
    if mat.get("name") in HIDDEN:
        continue
    pos = accessor(p["attributes"]["POSITION"])
    nor = accessor(p["attributes"]["NORMAL"]) if "NORMAL" in p["attributes"] else None
    uv = accessor(p["attributes"]["TEXCOORD_0"]) if "TEXCOORD_0" in p["attributes"] else None
    idx = accessor(p["indices"]).astype(np.int64).reshape(-1, 3) if "indices" in p else np.arange(len(pos)).reshape(-1, 3)
    groups.append((mat, pos, nor, uv, idx))

allpos = np.concatenate([g[1] for g in groups])
lo, hi = allpos.min(0), allpos.max(0)
scale = HEIGHT / (hi[1] - lo[1])
centre = (lo + hi) / 2

with open(os.path.join(out, "train.mtl"), "w") as m:
    for mat, *_ in groups:
        pbr = mat.get("pbrMetallicRoughness", {})
        r, g, b, a = pbr.get("baseColorFactor", [1, 1, 1, 1])
        m.write(f"newmtl {mat['name'].replace(' ', '_')}\nKd {r:.4f} {g:.4f} {b:.4f}\nd {a:.4f}\nNs 40\n")
        if "baseColorTexture" in pbr:
            t = js["textures"][pbr["baseColorTexture"]["index"]]
            m.write(f"map_Kd {tex_files[t['source']]}\n")
        m.write("\n")

tris = 0
with open(os.path.join(out, "train.obj"), "w") as o:
    o.write("mtllib train.mtl\n")
    base = 1
    for mat, pos, nor, uv, idx in groups:
        p = (pos - centre) * scale
        p[:, 1] = (pos[:, 1] - lo[1]) * scale
        o.write("".join(f"v {x:.4f} {y:.4f} {z:.4f}\n" for x, y, z in p))
        if nor is not None:
            o.write("".join(f"vn {x:.3f} {y:.3f} {z:.3f}\n" for x, y, z in nor))
        if uv is not None:
            o.write("".join(f"vt {u:.4f} {1 - v:.4f}\n" for u, v in uv))
        o.write(f"usemtl {mat['name'].replace(' ', '_')}\n")
        for a, b, c in idx + base:
            if nor is not None and uv is not None:
                o.write(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}\n")
            elif nor is not None:
                o.write(f"f {a}//{a} {b}//{b} {c}//{c}\n")
            else:
                o.write(f"f {a} {b} {c}\n")
        base += len(pos)
        tris += len(idx)
print(f"{len(groups)} materials, {tris} triangles, {(hi - lo) * scale} m")
