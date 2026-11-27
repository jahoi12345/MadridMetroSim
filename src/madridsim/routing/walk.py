"""Walking distances on the OpenStreetMap footpath network: the Madrid municipality plus the area around
every Metro, Metro Ligero and Cercanías station outside it (Metrosur, Line 9 to Arganda, ...).

The OSM graph (downloaded with osmnx) is converted once to compact arrays: node coordinates, an
adjacency list with edge lengths, and each edge's shape (49% of streets bend between junctions; drawing
them junction to junction cut corners). A point (an exit, a stop, the destination) joins the network
at the nearest point on the nearest street, not at the nearest junction, and the walk starts from both
ends of that street. Shortest walks use Dijkstra with a distance cutoff.

The OSM "walk" network holds every street a pedestrian may use, carriageways included. Costed by length alone,
a walk would take a carriageway whenever it is shorter than the pavement beside it, and go through road
tunnels. So converting gives each street a kind (PATH, ROAD, ROAD_BESIDE_PATH, ROAD_BETWEEN_PATHS, NO_WALK):
carriageways cost ROAD_PENALTY times their length, with a footpath running parallel alongside PAVEMENT_PENALTY
(with one on each side, BOTH_SIDES_PENALTY), roundabout rings and major roads at least RING_PENALTY /
MAJOR_ROAD_PENALTY; road tunnels, slip roads, trunk roads and roads tagged with no pavement are never
walked, mapped pavements that stop a few metres short of the next street are joined to it, and a point joins a
footpath rather than a carriageway when one is close. A walk keeps to pavements unless that makes it longer than
its limit; then it takes the shortest way, so no walk in range is lost. (Roads tagged sidewalk=separate are not in
the graph at all: osmnx's walk network leaves them out, their pavements being footways of their own.)

Where a walk does follow a carriageway (its pavement isn't mapped), it is drawn on the pavement beside it, offset
from the centreline (see `_on_pavement`); its metres are the centreline's.

Only a point outside the graph's coverage falls back to crow-fly distance x a street detour factor. Each
area of the graph is connected (stray fragments are dropped when converting), so two points on it with
no street walk within range are too far apart, or in towns the network doesn't link: they get no walk,
not a straight line.
"""

import ast
import bisect
import heapq
import math
import time
from collections import defaultdict
from functools import lru_cache

import numpy as np

from madridsim import config
from madridsim.routing import transfers

OSM_DIR = config.DATA_DIR / "osm"
GRAPHML = OSM_DIR / "madrid_walk.graphml"
NPZ = OSM_DIR / "madrid_walk.npz"
CELL = 0.002  # grid index cell (~170 m east-west, ~220 m north-south)
MAX_SNAP_M = 250  # further than this from any street: use crow-fly instead
# Around each station: its exits (up to 400 m away) plus the longest access walk (1.2 x 1,200 m), with
# room for streets that wander.
STATION_AREA_M = 2500
MIN_AREA_NODES = 200  # smaller disconnected pieces are mapping fragments, not places you can walk from

# Street kinds, one per adjacency entry (see the module docstring).
PATH = 0  # footway, path, pedestrian street, steps ...: walked at its length
ROAD = 1  # carriageway with no footpath beside it (its pavement isn't a separate way): walked at its length
ROAD_BESIDE_PATH = 2  # carriageway with a footpath alongside: costs PAVEMENT_PENALTY x its length
NO_WALK = 3  # road tunnel, slip road, trunk road, or a road OSM tags with no pavement: never walked
ROAD_BETWEEN_PATHS = 4  # carriageway with footpaths alongside on both sides: costs BOTH_SIDES_PENALTY x its length
ROAD_KINDS = (ROAD, ROAD_BESIDE_PATH, ROAD_BETWEEN_PATHS)  # carriageways that are walked
# A carriageway with no footpath beside it is walked on its pavement, which OSM doesn't map separately (most streets
# outside central Madrid: 36% of walked metres around suburban stations). It costs a little more than a footpath, so a
# mapped footpath nearly as short wins (it used to lose any tie). x1.25 rather than x1.5: 1.5 took 1 walk in 40 around
# suburban stations over 15% longer, for little less carriageway.
ROAD_PENALTY = 1.25
PAVEMENT_PENALTY = 3.0
BOTH_SIDES_PENALTY = 6.0
# Roundabout rings and major roads are never a pedestrian's way while anything else is about as short: they cost at
# least this per metre (more if they also have a footpath beside them).
RING_PENALTY = PAVEMENT_PENALTY
MAJOR_ROAD_PENALTY = PAVEMENT_PENALTY
MAJOR_ROADS = {"trunk", "primary", "secondary"}
RINGS = {"roundabout", "circular"}  # OSM junction values of a roundabout's ring
RING, MAJOR = 1, 2  # bits of a street's flags in the npz
# Drawing: a walk along a carriageway is drawn on the pavement beside it, not on the centreline: offset by half the
# carriageway's width plus half a pavement, on the side the walk leaves it by (else the side it came from).
LANE_M = 1.5  # half a lane: the offset per lane from the centreline
PAVEMENT_HALF_M = 1.0
DEFAULT_LANES = {"service": 1, "living_street": 1, "busway": 1, "primary": 3, "trunk": 4}  # else 2
MAX_OFFSET_M = 12.0
MIN_PAVEMENT_RUN_M = 15.0  # shorter stretches of carriageway (crossings, hops between footpaths) stay as they are
SHARP_TURN = 120.0  # degrees: a walk along carriageways turning back more sharply than this changes pavement there
BESIDE_PATH_M = 20.0  # a footpath this close to a carriageway (at 2 of 3 points along it) runs alongside it
WIDE_BESIDE_PATH_M = 40.0  # the same for a wide road (WIDE_ROADS, or WIDE_LANES lanes): its pavements are further out
WIDE_ROADS = {"trunk", "primary", "secondary", "tertiary"}
WIDE_LANES = 3
BESIDE_ANGLE = 30.0  # a footpath runs alongside a carriageway if it is within this many degrees of parallel to it
MIN_BESIDE_PATH_M = 25.0  # footways (OSM ways) shorter than this are crossings and links, not pavements
PATH_SAMPLE_M = 8.0  # footpaths are checked for being alongside a carriageway at points this far apart
BRIDGE_M = 10.0  # a mapped pavement that stops short of the next street (a gap in the mapping) is joined to it if this close
PREFER_PATH_M = 15.0  # a point joins a footpath rather than the nearest carriageway if it is at most this much further

ROAD_TYPES = {"residential", "living_street", "service", "unclassified", "tertiary", "secondary", "primary", "trunk",
              "tertiary_link", "secondary_link", "primary_link", "trunk_link", "road",
              "busway"}  # a bus-only carriageway; anything else is a PATH
BESIDE_PATH_TYPES = {"footway", "path", "pedestrian"}  # footpaths that can be a carriageway's pavement
SIDEWALK_KEYS = ("sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right")
NOT_TUNNELS = {"", "no", "building_passage", "passage"}
HAS_PAVEMENT = {"both", "left", "right", "yes"}  # sidewalk values saying a road has a pavement on it


def _station_points() -> list[tuple[float, float]]:
    """Every Metro, Metro Ligero and Cercanías station (the modes the planner walks to, besides city buses)."""
    import csv

    from madridsim.gtfs.network import load_network

    pts = [(s.lat, s.lon) for s in load_network().stations.values()]
    with open(config.GTFS_DIR / "cercanias" / "stops.txt", encoding="utf-8-sig", newline="") as f:
        pts += [(float(r["stop_lat"]), float(r["stop_lon"])) for r in csv.DictReader(f)]
    return pts


def download(place: str = "Madrid, Spain") -> None:
    """The municipality's walking network plus STATION_AREA_M around every station outside it."""
    import geopandas as gpd
    import osmnx as ox
    from shapely.geometry import Point

    OSM_DIR.mkdir(parents=True, exist_ok=True)
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(OSM_DIR / "cache")
    # Keep the pavement tags on the graph (osmnx's short default list drops them): convert() needs them.
    ox.settings.useful_tags_way = sorted(set(ox.settings.useful_tags_way) | set(SIDEWALK_KEYS))
    city = ox.geocode_to_gdf(place).geometry.iloc[0]
    around = (gpd.GeoSeries([Point(lon, lat) for lat, lon in _station_points()], crs=4326)
              .to_crs(25830).buffer(STATION_AREA_M).union_all())  # buffer in metres (UTM 30N)
    area = gpd.GeoSeries([around], crs=25830).to_crs(4326).iloc[0].union(city)
    # retain_all: towns along the lines (Getafe, Arganda, ...) aren't linked to Madrid inside this area.
    # The area takes several Overpass requests; the public server sometimes answers one with 502/504.
    # Successful responses are cached, so a retry only fetches what failed.
    for attempt in range(1, 6):
        try:
            graph = ox.graph_from_polygon(area, network_type="walk", simplify=True, retain_all=True)
            break
        except Exception as exc:  # noqa: BLE001 - osmnx raises several error types for a busy server
            if attempt == 5:
                raise
            print(f"Overpass request failed ({exc!r:.120}); retrying in {60 * attempt} s")
            time.sleep(60 * attempt)
    ox.save_graphml(graph, GRAPHML)
    convert()


def _linestring(wkt: str | None) -> list[tuple[float, float]]:
    """'LINESTRING (lon lat, lon lat, ...)' -> [(lat, lon), ...]."""
    if not wkt or "(" not in wkt:
        return []
    pts = []
    for pair in wkt[wkt.index("(") + 1:wkt.rindex(")")].split(","):
        x, y = pair.split()[:2]
        pts.append((float(y), float(x)))
    return pts


def _values(text: str | None) -> list[str]:
    """osmnx writes a street with several OSM values as a list in text form: ['a', 'b']."""
    if text and text.startswith("["):
        try:
            return [str(v) for v in ast.literal_eval(text)]
        except (ValueError, SyntaxError):
            return [text]
    return [text] if text else []


def classify_street(highway: str, tunnel: str | None, pavement: set[str]) -> int:
    """PATH, ROAD or NO_WALK from a street's OSM tags. `pavement`: its sidewalk tag values (empty if untagged).
    A road is NO_WALK when it is a tunnel (but not a passage under a building), a slip road, has only
    sidewalk=no/none, or is a trunk road not tagged with a pavement (in Madrid: the M-30 / A-road surface
    sections, the M-50x roads, the central carriageway of the Castellana); anything that is not a road type
    (footway, path, steps, ...) is a PATH."""
    if highway not in ROAD_TYPES:
        return PATH
    if (tunnel or "") not in NOT_TUNNELS or highway.endswith("_link") or (pavement and pavement <= {"no", "none"}):
        return NO_WALK
    if highway == "trunk" and not pavement & HAS_PAVEMENT:
        return NO_WALK
    return ROAD


def _cached_tags() -> dict[int, tuple[set[str], str | None]]:
    """OSM way id -> (sidewalk tag values, footway tag), from the osmnx cache of the Overpass responses download()
    made. A graph saved with osmnx's short default tag list has lost them; the responses still hold every tag."""
    import json

    out: dict[int, tuple[set[str], str | None]] = {}
    for f in (OSM_DIR / "cache").glob("*.json"):
        try:
            response = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for e in response.get("elements", []) if isinstance(response, dict) else []:  # the cache holds geocoder replies too
            if e.get("type") == "way":
                tags = e.get("tags", {})
                values = {str(v) for k, v in tags.items() if k in SIDEWALK_KEYS}
                if values or tags.get("footway"):
                    out[e["id"]] = (values, tags.get("footway"))
    return out


def _number(text: str | None) -> float:
    """The largest number in an OSM value such as '3', '2;3' or a list of them (0 if none)."""
    best = 0.0
    for v in _values(text):
        for part in v.replace(",", ";").split(";"):
            try:
                best = max(best, float(part))
            except ValueError:
                pass
    return best


def _sample(xy: list[tuple[float, float]], every: float | None = None, fractions: tuple = (),
            angles: bool = False) -> list[tuple]:
    """Points on a polyline (metres): every `every` metres and at its end, or at the given fractions of its length.
    angles=True: (x, y, direction) with the direction of the polyline there, in radians."""
    cum = [0.0]
    for p, q in zip(xy, xy[1:]):
        cum.append(cum[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
    total = cum[-1]
    dists = [f * total for f in fractions] if fractions else [*np.arange(0.0, total, every).tolist(), total]
    out = []
    for d in dists:
        i = min(max(bisect.bisect_right(cum, d) - 1, 0), len(xy) - 2)
        span = cum[i + 1] - cum[i]
        if span <= 0 and total > 0:  # a repeated shape point: take the nearest real segment
            i = next((j for j in range(len(xy) - 1) if cum[j + 1] > cum[j] and cum[j + 1] >= d), i)
            span = cum[i + 1] - cum[i]
        t = (d - cum[i]) / span if span > 0 else 0.0
        x, y = xy[i][0] + t * (xy[i + 1][0] - xy[i][0]), xy[i][1] + t * (xy[i + 1][1] - xy[i][1])
        out.append((x, y, math.atan2(xy[i + 1][1] - xy[i][1], xy[i + 1][0] - xy[i][0])) if angles else (x, y))
    return out


def _near(qx, qy, px, py, radius: float) -> np.ndarray:
    """For each query point, is any of the points (px, py) within `radius` metres?"""
    found = np.zeros(len(qx), dtype=bool)
    if not len(px) or not len(qx):
        return found
    x0, y0 = min(px.min(), qx.min()) - radius, min(py.min(), qy.min()) - radius
    m = 1 << 21

    def cells(x, y):
        return np.floor((x - x0) / radius).astype(np.int64) * m + np.floor((y - y0) / radius).astype(np.int64)

    order = np.argsort(cells(px, py), kind="stable")
    keys, xs, ys = cells(px, py)[order], px[order], py[order]
    qk = cells(qx, qy)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            nk = qk + dx * m + dy
            lo, hi = np.searchsorted(keys, nk, "left"), np.searchsorted(keys, nk, "right")
            for j in range(int((hi - lo).max())):
                todo = np.flatnonzero(~found & (hi - lo > j))
                if not len(todo):
                    break
                i = lo[todo] + j
                found[todo[(xs[i] - qx[todo]) ** 2 + (ys[i] - qy[todo]) ** 2 <= radius * radius]] = True
    return found


def _near_sides(qx, qy, qa, qr, px, py, pa, max_angle: float) -> tuple[np.ndarray, np.ndarray]:
    """For each query point (qx, qy) on a line in direction qa (radians), is there a point (px, py) on a line within
    max_angle degrees of parallel to it (direction pa), within qr metres, on its left? On its right?"""
    left, right = np.zeros(len(qx), dtype=bool), np.zeros(len(qx), dtype=bool)
    if not len(px) or not len(qx):
        return left, right
    radius = float(np.max(qr))
    x0, y0 = min(px.min(), qx.min()) - radius, min(py.min(), qy.min()) - radius
    m = 1 << 21
    cos_max = math.cos(math.radians(max_angle))

    def cells(x, y):
        return np.floor((x - x0) / radius).astype(np.int64) * m + np.floor((y - y0) / radius).astype(np.int64)

    order = np.argsort(cells(px, py), kind="stable")
    keys, xs, ys = cells(px, py)[order], px[order], py[order]
    ux, uy = np.cos(pa[order]), np.sin(pa[order])  # footpath directions
    qk, qux, quy = cells(qx, qy), np.cos(qa), np.sin(qa)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            nk = qk + dx * m + dy
            lo, hi = np.searchsorted(keys, nk, "left"), np.searchsorted(keys, nk, "right")
            for j in range(int((hi - lo).max())):
                todo = np.flatnonzero(~(left & right) & (hi - lo > j))
                if not len(todo):
                    break
                i = lo[todo] + j
                vx, vy = xs[i] - qx[todo], ys[i] - qy[todo]
                close = vx * vx + vy * vy <= qr[todo] ** 2
                parallel = np.abs(ux[i] * qux[todo] + uy[i] * quy[todo]) >= cos_max  # either way along it
                side = qux[todo] * vy - quy[todo] * vx  # > 0: on the left
                ok = close & parallel
                left[todo[ok & (side >= 0)]] = True
                right[todo[ok & (side <= 0)]] = True
    return left, right


def _is_wide(highway: str, lanes: float) -> bool:
    return highway in WIDE_ROADS or lanes >= WIDE_LANES


def mark_beside_path(lat, lon, streets: dict) -> int:
    """Turn the ROAD streets that have a footpath alongside into ROAD_BESIDE_PATH; returns how many.
    streets: (a, b) -> [length, interior shape, kind, highway, extra (optional dict: "way_m" length of the
    footpath's OSM way, "lanes")]. A road has one when, at two of three points along it (its middle, for a
    street under 30 m), a footpath point lies within BESIDE_PATH_M (WIDE_BESIDE_PATH_M for a wide road) and runs
    within BESIDE_ANGLE of parallel to it, on either side. Footpath points are taken every PATH_SAMPLE_M along each
    footway, path or pedestrian street whose OSM way is MIN_BESIDE_PATH_M or longer (a sidewalk split into short
    pieces at every crossing still counts; a short crossing or link does not, nor does a side street's pavement
    meeting it at right angles)."""
    ky = 111_320.0
    kx = ky * math.cos(math.radians(40.4))
    px, py, pa, qx, qy, qa, qr, owner = [], [], [], [], [], [], [], []
    for key, (length, inner, kind, highway, *rest) in streets.items():
        extra = rest[0] if rest else {}
        a, b = key
        xy = [(lon[a] * kx, lat[a] * ky)] + [(lo * kx, la * ky) for la, lo in inner] + [(lon[b] * kx, lat[b] * ky)]
        if kind == PATH and highway in BESIDE_PATH_TYPES and extra.get("way_m", length) >= MIN_BESIDE_PATH_M:
            for x, y, ang in _sample(xy, every=PATH_SAMPLE_M, angles=True):
                px.append(x); py.append(y); pa.append(ang)
        elif kind == ROAD:
            r = WIDE_BESIDE_PATH_M if _is_wide(highway, extra.get("lanes", 0.0)) else BESIDE_PATH_M
            for x, y, ang in _sample(xy, fractions=(0.25, 0.5, 0.75) if length >= 30 else (0.5,), angles=True):
                qx.append(x); qy.append(y); qa.append(ang); qr.append(r)
                owner.append(key)
    left, right = _near_sides(*map(np.array, (qx, qy, qa, qr, px, py, pa)), BESIDE_ANGLE)
    hits: dict[tuple, int] = defaultdict(int)
    total: dict[tuple, int] = defaultdict(int)
    on_left: dict[tuple, int] = defaultdict(int)
    on_right: dict[tuple, int] = defaultdict(int)
    for key, lt, rt in zip(owner, left.tolist(), right.tolist()):
        total[key] += 1
        hits[key] += lt or rt
        on_left[key] += lt
        on_right[key] += rt
    marked = 0
    for key, n in total.items():
        need = 2 if n == 3 else 1
        if hits[key] >= need:
            both = on_left[key] >= need and on_right[key] >= need
            streets[key][2] = ROAD_BETWEEN_PATHS if both else ROAD_BESIDE_PATH
            marked += 1
    return marked


def bridge_sidewalk_ends(lat: list, lon: list, streets: dict) -> int:
    """Join each dead end of a mapped pavement (footway=sidewalk) to the nearest street within BRIDGE_M: mapped
    pavements often stop a few metres short of the crossing or the next pavement, which left the carriageway as
    the only way on. The join is a footpath to the nearest point of that street (split there, a new junction),
    preferring a footpath to a carriageway; never to or from a tunnel or bridge, nor onto a street that is never
    walked. streets as in mark_beside_path; lat/lon get the new junctions. Returns how many ends were joined."""
    ky = 111_320.0
    kx = ky * math.cos(math.radians(40.4))
    deg: dict[int, int] = defaultdict(int)
    own: dict[int, tuple] = {}
    for key in streets:
        for n in key:
            deg[n] += 1
            own[n] = key

    def extra(key):
        st = streets[key]
        return st[4] if len(st) > 4 else {}

    ends = [n for n, d in deg.items() if d == 1 and streets[own[n]][2] == PATH
            and extra(own[n]).get("footway") == "sidewalk" and not extra(own[n]).get("level")]
    if not ends:
        return 0
    # Every straight piece of every street a join may land on, on a grid of BRIDGE_M cells.
    seg_key, seg_i, ax, ay, bx, by = [], [], [], [], [], []
    shapes: dict[tuple, list] = {}
    for key, (length, inner, kind, highway, *rest) in streets.items():
        if kind == NO_WALK or (rest and rest[0].get("level")):
            continue
        a, b = key
        pts = [(lon[a] * kx, lat[a] * ky)] + [(lo * kx, la * ky) for la, lo in inner] + [(lon[b] * kx, lat[b] * ky)]
        shapes[key] = pts
        for i, (p, q) in enumerate(zip(pts, pts[1:])):
            seg_key.append(key); seg_i.append(i)
            ax.append(p[0]); ay.append(p[1]); bx.append(q[0]); by.append(q[1])
    ax, ay, bx, by = map(np.array, (ax, ay, bx, by))
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    c0x, c1x = np.floor(np.minimum(ax, bx) / BRIDGE_M).astype(int), np.floor(np.maximum(ax, bx) / BRIDGE_M).astype(int)
    c0y, c1y = np.floor(np.minimum(ay, by) / BRIDGE_M).astype(int), np.floor(np.maximum(ay, by) / BRIDGE_M).astype(int)
    for n, (i0, i1, j0, j1) in enumerate(zip(c0x.tolist(), c1x.tolist(), c0y.tolist(), c1y.tolist())):
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                grid[(i, j)].append(n)
    joins: dict[tuple, list[tuple[float, int, tuple[float, float], float]]] = defaultdict(list)  # target -> (along, end, point, gap)
    for n in ends:
        x, y = lon[n] * kx, lat[n] * ky
        ci, cj = int(math.floor(x / BRIDGE_M)), int(math.floor(y / BRIDGE_M))
        cand = {c for di in (-1, 0, 1) for dj in (-1, 0, 1) for c in grid.get((ci + di, cj + dj), ())}
        best = {True: None, False: None}  # nearest footpath, nearest carriageway: (gap, segment, t)
        for c in cand:
            key = seg_key[c]
            if key == own[n] or n in key:
                continue
            dx, dy = bx[c] - ax[c], by[c] - ay[c]
            s2 = dx * dx + dy * dy
            t = min(max(((x - ax[c]) * dx + (y - ay[c]) * dy) / s2, 0.0), 1.0) if s2 > 0 else 0.0
            gap = math.hypot(ax[c] + t * dx - x, ay[c] + t * dy - y)
            is_path = streets[key][2] == PATH
            if gap <= BRIDGE_M and (best[is_path] is None or gap < best[is_path][0]):
                best[is_path] = (gap, c, t)
        pick = best[True] or best[False]
        if pick is None:
            continue
        gap, c, t = pick
        key, pts = seg_key[c], shapes[seg_key[c]]
        along = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts[:seg_i[c]], pts[1:seg_i[c] + 1]))
        along += t * math.hypot(bx[c] - ax[c], by[c] - ay[c])
        joins[key].append((along, n, (ay[c] + t * (by[c] - ay[c])) / ky, (ax[c] + t * (bx[c] - ax[c])) / kx, gap))

    def add(i, j, length, inner_i_to_j, kind, highway, ex):
        key, inner = ((i, j), inner_i_to_j) if i < j else ((j, i), inner_i_to_j[::-1])
        if key not in streets:
            streets[key] = [length, inner, kind, highway, ex]

    joined = 0
    for key, js in joins.items():
        length, inner, kind, highway, *rest = streets[key]
        ex = rest[0] if rest else {}
        a, b = key
        pts = shapes[key]
        geo = [(lat[a], lon[a])] + list(inner) + [(lat[b], lon[b])]
        cum = [0.0]
        for p, q in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
        total = cum[-1]
        cuts: list[tuple[float, int]] = []  # (along, junction) where the street is split
        for along, n, la, lo, gap in sorted(js):
            if along < 1.0 or along > total - 1.0:
                node = a if along < 1.0 else b
            elif cuts and along - cuts[-1][0] < 1.0:
                node = cuts[-1][1]
            else:
                node = len(lat)
                lat.append(la)
                lon.append(lo)
                cuts.append((along, node))
            add(n, node, max(gap, 0.1), [], PATH, "footway", {"way_m": gap, "footway": "gap_link"})
            joined += 1
        if not cuts:
            continue
        del streets[key]
        scale = length / total if total > 0 else 1.0
        prev_node, prev_along, i = a, 0.0, 1
        for along, node in cuts + [(total, b)]:
            mid = []
            while i < len(geo) - 1 and cum[i] < along:
                mid.append(geo[i])
                i += 1
            add(prev_node, node, (along - prev_along) * scale, mid, kind, highway, ex)
            prev_node, prev_along = node, along
    return joined


def pavement_offset(highway: str, lanes: float) -> float:
    """How far a carriageway's pavement runs from its centreline, in metres (from its lanes, or its type's usual)."""
    n = lanes if lanes > 0 else DEFAULT_LANES.get(highway, 2)
    return min(n * LANE_M + PAVEMENT_HALF_M, MAX_OFFSET_M)


def pack(lat, lon, streets: dict) -> dict[str, np.ndarray]:
    """The npz arrays of a graph: node coordinates and a CSR adjacency (lengths, shapes, kinds, flags: RING / MAJOR,
    offset: where a carriageway's pavement is drawn, 0 for a footpath). streets: (a, b) with a < b -> [length, interior
    shape in a -> b order, kind, highway, extra (optional dict: "lanes", "ring")]."""
    adj: dict[int, list[tuple[int, float, list, int, int, float]]] = defaultdict(list)
    for (a, b), (length, inner, kind, highway, *rest) in streets.items():
        extra = rest[0] if rest else {}
        road = kind in ROAD_KINDS
        flags = (RING if road and extra.get("ring") else 0) | (MAJOR if road and highway in MAJOR_ROADS else 0)
        offset = pavement_offset(highway, extra.get("lanes", 0.0)) if road else 0.0
        adj[a].append((b, length, inner, kind, flags, offset))
        adj[b].append((a, length, inner[::-1], kind, flags, offset))
    indptr = np.zeros(len(lat) + 1, dtype=np.int64)
    indices, lengths, kinds, flag, offsets, gptr, glat, glon = [], [], [], [], [], [0], [], []
    for i in range(len(lat)):
        for j, length, inner, kind, flags, offset in adj.get(i, ()):
            indices.append(j)
            lengths.append(length)
            kinds.append(kind)
            flag.append(flags)
            offsets.append(offset)
            glat.extend(p[0] for p in inner)
            glon.extend(p[1] for p in inner)
            gptr.append(len(glat))
        indptr[i + 1] = len(indices)
    return dict(lat=np.array(lat), lon=np.array(lon), indptr=indptr, indices=np.array(indices, dtype=np.int32),
                lengths=np.array(lengths, dtype=np.float32), kind=np.array(kinds, dtype=np.uint8),
                flags=np.array(flag, dtype=np.uint8), offset=np.array(offsets, dtype=np.float32),
                geom_ptr=np.array(gptr, dtype=np.int64), geom_lat=np.array(glat), geom_lon=np.array(glon))


def convert() -> None:
    """graphml -> npz arrays: node lat/lon, CSR adjacency with lengths in metres, per adjacency entry the
    street's interior shape points in walking order (geom_ptr into geom_lat/geom_lon) and its kind. Sidewalk
    tags come from the graph if it kept them, else from the osmnx cache (see `_cached_tags`)."""
    import xml.etree.ElementTree as ET

    ns = "{http://graphml.graphdrawing.org/xmlns}"
    keys: dict[str, str] = {}
    ids: dict[str, int] = {}
    lat: list[float] = []
    lon: list[float] = []
    edges: list[tuple[str, str, float, str | None, tuple]] = []
    for _, el in ET.iterparse(GRAPHML, events=("end",)):
        tag = el.tag.removeprefix(ns)
        if tag == "key":
            keys[el.get("id")] = el.get("attr.name")
        elif tag == "node":
            data = {keys.get(d.get("key")): d.text for d in el.findall(f"{ns}data")}
            ids[el.get("id")] = len(lat)
            lat.append(float(data["y"]))
            lon.append(float(data["x"]))
            el.clear()
        elif tag == "edge":
            data = {keys.get(d.get("key")): d.text for d in el.findall(f"{ns}data")}
            tags = (_values(data.get("highway"))[:1] or [""])[0], (_values(data.get("tunnel"))[:1] or [""])[0], \
                data.get("osmid"), {v for k in SIDEWALK_KEYS for v in _values(data.get(k))}, \
                (_values(data.get("bridge"))[:1] or [""])[0], _number(data.get("lanes")), \
                bool(set(_values(data.get("junction"))) & RINGS)
            edges.append((el.get("source"), el.get("target"), float(data.get("length") or 0), data.get("geometry"), tags))
            el.clear()
    cached = _cached_tags()
    if not cached:
        print("no osmnx cache of the Overpass responses: roads tagged with no pavement are not told apart")
    # One street per pair of junctions (the shortest if there are several); walking is two-way.
    best: dict[tuple[int, int], tuple[float, list, tuple]] = {}
    for u, v, length, wkt, tags in edges:
        a, b = ids[u], ids[v]
        if a == b:
            continue  # loops (e.g. a closed path round a square) never shorten a walk
        pts = _linestring(wkt)
        if pts and _metres(*pts[0], lat[b], lon[b]) < _metres(*pts[0], lat[a], lon[a]):
            pts.reverse()  # orient a -> b
        interior = pts[1:-1]
        key, inner = ((a, b), interior) if a < b else ((b, a), interior[::-1])
        if length < best.get(key, (math.inf,))[0]:
            best[key] = (length, inner, tags)
    # Keep each connected area; drop fragments (a footway round a courtyard, a gap in the mapping): a
    # point snapped onto one couldn't walk anywhere.
    nbrs: dict[int, list[int]] = defaultdict(list)
    for a, b in best:
        nbrs[a].append(b)
        nbrs[b].append(a)
    comp: dict[int, int] = {}
    sizes: list[int] = []
    for s in nbrs:
        if s in comp:
            continue
        comp[s], stack, n = len(sizes), [s], 0
        while stack:
            u = stack.pop()
            n += 1
            for v in nbrs[u]:
                if v not in comp:
                    comp[v] = comp[s]
                    stack.append(v)
        sizes.append(n)
    keep = [i for i in range(len(lat)) if i in comp and sizes[comp[i]] >= MIN_AREA_NODES]
    new_id = {old: new for new, old in enumerate(keep)}  # increasing, so a < b still holds
    lat, lon = [lat[i] for i in keep], [lon[i] for i in keep]
    # Each OSM way's length (a pavement split at every crossing is still one long footway).
    way_m: dict[str, float] = defaultdict(float)
    for length, _, tags in best.values():
        for i in _values(tags[2]):
            way_m[i] += length
    streets: dict[tuple[int, int], list] = {}
    for (a, b), (length, inner, (highway, tunnel, osmid, sidewalk, bridge, lanes, ring)) in best.items():
        if a in new_id:
            ways = [i for i in _values(osmid) if i.isdigit()]
            pavement = sidewalk or {v for i in ways for v in cached.get(int(i), ((), None))[0]}
            footway = next((cached[int(i)][1] for i in ways if int(i) in cached and cached[int(i)][1]), None)
            extra = {"way_m": max((way_m[i] for i in ways), default=length), "lanes": lanes, "footway": footway,
                     "level": (tunnel or "") not in NOT_TUNNELS or (bridge or "") not in ("", "no"), "ring": ring}
            streets[(new_id[a], new_id[b])] = [length, inner, classify_street(highway, tunnel, pavement), highway, extra]
    joined = bridge_sidewalk_ends(lat, lon, streets)
    beside = mark_beside_path(lat, lon, streets)
    km = lambda kind: sum(s[0] for s in streets.values() if s[2] == kind) / 1000  # noqa: E731
    print(f"{len(streets)} streets: {km(PATH):.0f} km footpaths, {km(ROAD):.0f} km carriageways, "
          f"{km(ROAD_BESIDE_PATH):.0f} km carriageways with a footpath alongside and {km(ROAD_BETWEEN_PATHS):.0f} km "
          f"with footpaths on both sides ({beside} streets), "
          f"{km(NO_WALK):.0f} km never walked; {joined} pavement dead ends joined to the next street; "
          f"{sum(s[0] for s in streets.values() if s[2] in ROAD_KINDS and s[4].get('ring')) / 1000:.0f} km of "
          f"roundabout rings")
    np.savez_compressed(NPZ, **pack(lat, lon, streets))


class Snap:
    """Where a point joins the network: on street `k` (adjacency entry u -> v, u < v), `along` metres
    from u, `perp` metres from the point, at `at`; `piece` = index of the street's shape segment."""

    __slots__ = ("k", "along", "perp", "at", "piece")

    def __init__(self, k, along, perp, at, piece):
        self.k, self.along, self.perp, self.at, self.piece = k, along, perp, at, piece


class WalkGraph:
    def __init__(self, path=NPZ):
        d = np.load(path)
        self.lat, self.lon = d["lat"], d["lon"]
        self.indptr, self.indices, self.lengths = d["indptr"], d["indices"], d["lengths"]
        if "geom_ptr" in d.files:
            self.gptr, self.glat, self.glon = d["geom_ptr"], d["geom_lat"], d["geom_lon"]
        else:  # an npz from before shapes were kept: streets are straight lines
            self.gptr, self.glat, self.glon = np.zeros(len(self.indices) + 1, dtype=np.int64), np.zeros(0), np.zeros(0)
        self.src = np.repeat(np.arange(len(self.lat), dtype=np.int32), np.diff(self.indptr))
        # Street kinds; a graph converted before they existed has none, and every street is walked at its length.
        self.kind = d["kind"] if "kind" in d.files else np.zeros(len(self.indices), dtype=np.uint8)
        # Rings / major roads, and where a carriageway's pavement is drawn (none in a graph from before they were kept).
        self.flags = d["flags"] if "flags" in d.files else np.zeros(len(self.indices), dtype=np.uint8)
        self.offset = d["offset"] if "offset" in d.files else np.zeros(len(self.indices), dtype=np.float32)
        self._factor = np.array([1.0, ROAD_PENALTY, PAVEMENT_PENALTY, math.inf, BOTH_SIDES_PENALTY])  # cost per metre, by kind
        per_m = self._factor[self.kind]
        road = np.isin(self.kind, ROAD_KINDS)
        per_m = np.where(road & (self.flags & RING > 0), np.maximum(per_m, RING_PENALTY), per_m)
        self._per_m = np.where(road & (self.flags & MAJOR > 0), np.maximum(per_m, MAJOR_ROAD_PENALTY), per_m)
        self.cost = self.lengths * self._per_m  # what the search minimises; inf = never walked
        # When keeping to pavements makes a walk too long: softer penalties, then none (see walks_from).
        self.fallback_costs = [self.lengths * np.sqrt(self._per_m), np.where(self.kind == NO_WALK, np.inf, self.lengths)]
        self._grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, (a, b) in enumerate(zip(self.lat, self.lon)):
            self._grid[(int(a / CELL), int(b / CELL))].append(i)
        self._pieces = None

    # ---------- shapes ----------
    def polyline(self, k: int) -> list[tuple[float, float]]:
        """Street k's shape from its start junction to its end junction."""
        u, v, a, b = self.src[k], self.indices[k], self.gptr[k], self.gptr[k + 1]
        return ([(float(self.lat[u]), float(self.lon[u]))] + list(zip(self.glat[a:b].tolist(), self.glon[a:b].tolist()))
                + [(float(self.lat[v]), float(self.lon[v]))])

    def entry(self, u: int, v: int) -> int:
        lo, hi = self.indptr[u], self.indptr[u + 1]
        return int(lo + np.flatnonzero(self.indices[lo:hi] == v)[0])

    def factor(self, k: int, cost: np.ndarray | None = None) -> float:
        """Cost per metre of street k (under `cost`, an alternative to self.cost)."""
        if cost is None:
            return float(self._per_m[k])
        return float(cost[k] / self.lengths[k]) if self.lengths[k] > 0 else 1.0

    def _build_pieces(self) -> None:
        """Every straight segment of every street (once, from its u < v entry), and a grid of them."""
        a_lat, a_lon, b_lat, b_lon, edge, start = [], [], [], [], [], []
        self.geo_len = np.zeros(len(self.indices))
        for k in range(len(self.indices)):
            if self.src[k] > self.indices[k]:
                continue
            pts, acc = self.polyline(k), 0.0
            for p, q in zip(pts, pts[1:]):
                a_lat.append(p[0]); a_lon.append(p[1]); b_lat.append(q[0]); b_lon.append(q[1])
                edge.append(k); start.append(acc)
                acc += _metres(*p, *q)
            self.geo_len[k] = acc
        P = self._pieces = {"a_lat": np.array(a_lat), "a_lon": np.array(a_lon), "b_lat": np.array(b_lat),
                            "b_lon": np.array(b_lon), "edge": np.array(edge), "start": np.array(start)}
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        i0 = (np.minimum(P["a_lat"], P["b_lat"]) / CELL).astype(int)
        i1 = (np.maximum(P["a_lat"], P["b_lat"]) / CELL).astype(int)
        j0 = (np.minimum(P["a_lon"], P["b_lon"]) / CELL).astype(int)
        j1 = (np.maximum(P["a_lon"], P["b_lon"]) / CELL).astype(int)
        for n, (a, b, c, e) in enumerate(zip(i0.tolist(), i1.tolist(), j0.tolist(), j1.tolist())):
            for i in range(a, b + 1):
                for j in range(c, e + 1):
                    grid[(i, j)].append(n)
        self._piece_grid = {cell: np.array(v) for cell, v in grid.items()}
        self._piece_kind = self.kind[P["edge"]]

    def snap(self, lat: float, lon: float) -> Snap | None:
        """The nearest point on a walkable street within MAX_SNAP_M, or None. A footpath is preferred to a
        carriageway when it is at most PREFER_PATH_M further than the nearest street."""
        if self._pieces is None:
            self._build_pieces()
        P, ci, cj = self._pieces, int(lat / CELL), int(lon / CELL)
        kx, ky = 111_320 * math.cos(math.radians(lat)), 111_320
        best = None
        for r in (1, 2):  # ring 1 is complete out to ~170 m, ring 2 to ~340 m
            cells = [self._piece_grid.get((ci + di, cj + dj)) for di in range(-r, r + 1) for dj in range(-r, r + 1)]
            cand = [c for c in cells if c is not None]
            if not cand:
                continue
            idx = np.unique(np.concatenate(cand))
            ax, ay = (P["a_lon"][idx] - lon) * kx, (P["a_lat"][idx] - lat) * ky
            dx, dy = (P["b_lon"][idx] - lon) * kx - ax, (P["b_lat"][idx] - lat) * ky - ay
            seg2 = dx * dx + dy * dy
            t = np.clip(-(ax * dx + ay * dy) / np.where(seg2 > 0, seg2, 1), 0, 1)
            kind = self._piece_kind[idx]
            d = np.where(kind == NO_WALK, np.inf, np.hypot(ax + t * dx, ay + t * dy))
            m = int(np.argmin(d))
            if not np.isfinite(d[m]):
                continue
            if kind[m] != PATH:
                paths = np.flatnonzero(kind == PATH)
                if len(paths):
                    p = int(paths[np.argmin(d[paths])])
                    if d[p] <= d[m] + PREFER_PATH_M:
                        m = p
            best = (float(d[m]), int(idx[m]), float(t[m]), math.sqrt(float(seg2[m])))
            if best[0] + PREFER_PATH_M <= r * CELL * kx:
                break
        if best is None or best[0] > MAX_SNAP_M:
            return None
        perp, n, t, seg = best
        k = int(P["edge"][n])
        at = (float(P["a_lat"][n] + t * (P["b_lat"][n] - P["a_lat"][n])), float(P["a_lon"][n] + t * (P["b_lon"][n] - P["a_lon"][n])))
        geo = self.geo_len[k]
        along = (float(P["start"][n]) + t * seg) * (float(self.lengths[k]) / geo if geo > 0 else 1.0)
        piece = n - int(np.searchsorted(P["edge"], k))  # index of this segment within street k
        return Snap(k, along, perp, at, piece)

    # ---------- search ----------
    def nearest(self, lat: float, lon: float) -> tuple[int | None, float]:
        """Nearest junction (kept for diagnostics; walks join the network with `snap`)."""
        ci, cj = int(lat / CELL), int(lon / CELL)
        best, best_d = None, math.inf
        for r in range(0, 3):
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    if max(abs(di), abs(dj)) != r:
                        continue
                    for n in self._grid.get((ci + di, cj + dj), ()):
                        d = _metres(lat, lon, self.lat[n], self.lon[n])
                        if d < best_d:
                            best, best_d = n, d
            if best is not None and best_d < r * CELL * 80_000:
                break
        return best, best_d

    def shortest(self, starts: dict[int, float], cutoff: float = math.inf, max_metres: float | None = None,
                 start_metres: dict[int, float] | None = None,
                 cost: np.ndarray | None = None) -> tuple[dict[int, float], dict[int, int]]:
        """Dijkstra from several start junctions, each with a head start (cost already walked: a street's metres
        times its factor), over the cost of each street. Streets that are never walked are skipped. The search
        stops at `cutoff` in cost and, with max_metres, wherever the cheapest way there is longer than that many
        metres (start_metres: the head starts in metres). cost: per street, instead of self.cost."""
        dist, prev = dict(starts), {}
        walked = dict(start_metres or starts) if max_metres is not None else None
        heap = [(d, u) for u, d in starts.items()]
        heapq.heapify(heap)
        indptr, indices, lengths = self.indptr, self.indices, self.lengths
        cost = self.cost if cost is None else cost
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, math.inf) or d > cutoff:
                continue
            mu = walked[u] if walked is not None else 0.0
            for k in range(indptr[u], indptr[u + 1]):
                c = float(cost[k])
                if c == math.inf:
                    continue
                v, nd = int(indices[k]), d + c
                if nd < dist.get(v, math.inf) and nd <= cutoff:
                    if walked is not None:
                        nm = mu + float(lengths[k])
                        if nm > max_metres:
                            continue  # too far this way; a costlier but shorter way may still reach v
                        walked[v] = nm
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(heap, (nd, v))
        return dist, prev

    def _nodes(self, prev: dict[int, int], target: int) -> list[int]:
        out = [target]
        while out[-1] in prev:
            out.append(prev[out[-1]])
        return out[::-1]

    def _along(self, s: Snap, to_end: bool) -> list[tuple[float, float]]:
        """Shape from the snap point to street s.k's start (to_end False) or end junction (True)."""
        pts = self.polyline(s.k)
        return [s.at] + (pts[s.piece + 1:] if to_end else pts[:s.piece + 1][::-1])

    def _route(self, a: Snap, b: Snap, dist: dict[int, float], prev: dict[int, int], factor: float | None = None):
        """How the cheapest walk from a's point to b's point goes: ("same", []) along one street, else
        ("start" or "end", junctions from a's street to the end of b's street it reaches), or None. Uses a
        Dijkstra run from a's street (factor: b's street's cost per metre in that run, if not the graph's)."""
        ub, vb = self.src[b.k], self.indices[b.k]
        Lb, fb = float(self.lengths[b.k]), (factor if factor is not None else self.factor(b.k))
        options = []
        if ub in dist:
            options.append((dist[ub] + b.along * fb, "start"))
        if vb in dist:
            options.append((dist[vb] + (Lb - b.along) * fb, "end"))
        if a.k == b.k:
            options.append((abs(a.along - b.along) * fb, "same"))
        if not options:
            return None
        _, how = min(options)
        return how, ([] if how == "same" else self._nodes(prev, ub if how == "start" else vb))

    def _edges(self, a: Snap, b: Snap, how: str, nodes: list[int]) -> list[tuple[int, float]]:
        """(street, metres walked along it) for a route, the partial first and last streets included."""
        if how == "same":
            return [(a.k, abs(a.along - b.along))]
        La, Lb = float(self.lengths[a.k]), float(self.lengths[b.k])
        out = [(a.k, La - a.along if nodes[0] == self.indices[a.k] else a.along)]
        for x, y in zip(nodes, nodes[1:]):
            k = self.entry(x, y)
            out.append((k, float(self.lengths[k])))
        out.append((b.k, b.along if how == "start" else Lb - b.along))
        return out

    def route_edges(self, a: Snap, b: Snap, dist: dict[int, float], prev: dict[int, int],
                    factor: float | None = None) -> list[tuple[int, float]] | None:
        """The streets a walk from a to b follows, with the metres walked on each (None if there is no walk)."""
        r = self._route(a, b, dist, prev, factor)
        return self._edges(a, b, *r) if r else None

    def walk(self, a: Snap, b: Snap, dist: dict[int, float], prev: dict[int, int], factor: float | None = None,
             ends: tuple | None = None):
        """(metres from a's point to b's point along streets, shape), using a Dijkstra run from a's street.
        ends: the points the walk really starts and ends at (before a, after b); with them, stretches along a
        carriageway are drawn on its pavement (`_on_pavement`)."""
        r = self._route(a, b, dist, prev, factor)
        if r is None:
            return None
        how, nodes = r
        metres = sum(m for _, m in self._edges(a, b, how, nodes))
        if how == "same":
            pts = self.polyline(a.k)
            fwd = (a.piece, a.along) <= (b.piece, b.along)
            mid = pts[a.piece + 1:b.piece + 1] if fwd else pts[b.piece + 1:a.piece + 1][::-1]
            pieces = [([a.at] + mid + [b.at], a.k)]
        else:
            pieces = [(self._along(a, to_end=nodes[0] == self.indices[a.k]), a.k)]
            for x, y in zip(nodes, nodes[1:]):
                k = self.entry(x, y)
                pieces.append((self.polyline(k), k))
            pieces.append((self._along(b, to_end=how == "end")[::-1], b.k))
        if ends is not None:
            return metres, self._on_pavement(pieces, *ends)
        shape = list(pieces[0][0])
        for pts, _ in pieces[1:]:
            shape.extend(pts[1:])
        return metres, shape

    def _on_pavement(self, pieces: list[tuple[list, int]], before, after) -> list[tuple[float, float]]:
        """The shape of a walk made of `pieces` ([(points, street)], each starting where the last ended), between the
        points `before` and `after`, with each stretch of carriageway of MIN_PAVEMENT_RUN_M or more drawn on the
        pavement beside it: offset from the centreline by the streets' `offset`, on the side the walk leaves it by
        (it turns that way, or the destination is on that side), else the side it came from, else the right; round
        the outside of a roundabout's ring. The
        centreline junctions at either end are left out, so the walk steps straight onto (or off) the pavement."""
        kx, ky = 111_320.0 * math.cos(math.radians(float(pieces[0][0][0][0]))), 111_320.0

        def xy(p):
            return p[1] * kx, p[0] * ky

        def u_turn(done: list, pts: list) -> bool:
            """Does the walk turn back on itself (by more than SHARP_TURN degrees) where pts follows done?"""
            end = _dedupe_xy([xy(p) for p in done[-6:]])
            nxt = _dedupe_xy([xy(p) for p in pts[:6]])
            if len(end) < 2 or len(nxt) < 2:
                return False
            (ax, ay), (bx, by) = end[-1], end[-2]
            (cx, cy), (dx, dy) = nxt[0], nxt[1]
            u, v = (ax - bx, ay - by), (dx - cx, dy - cy)
            cos = (u[0] * v[0] + u[1] * v[1]) / (math.hypot(*u) * math.hypot(*v))
            return cos < math.cos(math.radians(SHARP_TURN))

        groups: list[list] = []  # [along a carriageway, points, [(street, metres)], on a roundabout's ring]
        for pts, k in pieces:
            road = bool(self.kind[k] in ROAD_KINDS and self.offset[k] > 0)
            ring = road and bool(self.flags[k] & RING)
            # a stretch of carriageway that turns back on itself is two (keeping to one side of the walk would cross
            # the road at the turn), and so is one that joins or leaves a roundabout (its ring is walked outside)
            if groups and groups[-1][0] == road and not (road and (groups[-1][3] != ring or u_turn(groups[-1][1], pts))):
                groups[-1][1].extend(pts[1:])
            else:
                groups.append([road, list(pts), [], ring])
            groups[-1][2].append((k, sum(_metres(*p, *q) for p, q in zip(pts, pts[1:]))))

        drawn: list[tuple[bool, list]] = []  # (offset, points) per group
        for gi, (road, pts, parts, ring) in enumerate(groups):
            run_m = sum(m for _, m in parts)
            line = _dedupe_xy([xy(p) for p in pts])
            if not road or run_m < MIN_PAVEMENT_RUN_M or len(line) < 2:
                drawn.append((False, pts))
                continue
            # the points before and after the stretch (2 m or more from its ends) tell which side to keep to
            earlier = [p for g in groups[:gi][::-1] for p in g[1][::-1]] + [before]
            later = [p for g in groups[gi + 1:] for p in g[1]] + [after]
            p_before = next((q for q in map(xy, earlier) if math.dist(q, line[0]) >= 2), None)
            p_after = next((q for q in map(xy, later) if math.dist(q, line[-1]) >= 2), None)
            side = -1.0  # right
            for p, (s, e) in ((p_after, (line[-2], line[-1])), (p_before, (line[0], line[1]))):
                sin = _side(s, e, p) if p is not None else 0.0
                if abs(sin) > 0.25:
                    side = math.copysign(1.0, sin)
                    break
            if ring:  # outside the ring: away from the side it turns to
                turn = sum((q[0] - p[0]) * (r[1] - q[1]) - (q[1] - p[1]) * (r[0] - q[0]) for p, q, r in zip(line, line[1:], line[2:]))
                if turn:
                    side = -math.copysign(1.0, turn)
            width = sum(float(self.offset[k]) * m for k, m in parts) / run_m
            drawn.append((True, [(y / ky, x / kx) for x, y in _offset_line(line, side * width)]))
        shape = list(drawn[0][1])
        for (was_offset, _), (offset, pts) in zip(drawn, drawn[1:]):
            if offset:  # leave out the centreline junction the stretch starts at
                if not was_offset and len(shape) > 1:
                    shape.pop()
                shape.extend(pts)
            else:  # pts[0] is the junction the last group ended at (left out if that was drawn on the pavement)
                shape.extend(pts[1:])
        return shape


def _metres(lat1, lon1, lat2, lon2) -> float:
    return math.hypot((lat1 - lat2) * 111_320, (lon1 - lon2) * 111_320 * math.cos(math.radians(lat1)))


def _dedupe(path: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return [p for i, p in enumerate(path) if i == 0 or p != path[i - 1]]


def _dedupe_xy(line: list[tuple[float, float]], min_m: float = 0.3) -> list[tuple[float, float]]:
    """A polyline in metres without points closer than min_m to the last one kept (its last point kept)."""
    out = line[:1]
    for p in line[1:]:
        if math.dist(p, out[-1]) >= min_m:
            out.append(p)
    if len(out) > 1 and out[-1] != line[-1]:
        out[-1] = line[-1]
    return out


def _side(s, e, p) -> float:
    """Sine of the angle at s between the line s -> e and the point p: > 0 if p is to its left."""
    dx, dy, px, py = e[0] - s[0], e[1] - s[1], p[0] - s[0], p[1] - s[1]
    n = math.hypot(dx, dy) * math.hypot(px, py)
    return (dx * py - dy * px) / n if n > 0 else 0.0


def _offset_line(line: list[tuple[float, float]], d: float) -> list[tuple[float, float]]:
    """A polyline in metres moved d metres to its left (d < 0: right), corners mitred; a corner sharper than about
    140 degrees is cut (two points) rather than drawn as a long spike."""
    def normal(p, q):
        dx, dy = q[0] - p[0], q[1] - p[1]
        n = math.hypot(dx, dy)
        return -dy / n, dx / n

    ns = [normal(p, q) for p, q in zip(line, line[1:])]
    out = [(line[0][0] + d * ns[0][0], line[0][1] + d * ns[0][1])]
    for i in range(1, len(line) - 1):
        (ax, ay), (bx, by), (x, y) = ns[i - 1], ns[i], line[i]
        mx, my = ax + bx, ay + by
        m = math.hypot(mx, my)
        cos_half = m / 2  # cosine of half the turn
        if cos_half < 0.35:
            out += [(x + d * ax, y + d * ay), (x + d * bx, y + d * by)]
        else:
            scale = d / cos_half / m
            out.append((x + mx * scale, y + my * scale))
    out.append((line[-1][0] + d * ns[-1][0], line[-1][1] + d * ns[-1][1]))
    return out


@lru_cache(maxsize=1)
def graph() -> WalkGraph | None:
    # Build the arrays if missing, or rebuild ones from before street shapes or kinds were kept.
    if GRAPHML.exists() and (not NPZ.exists() or not {"geom_ptr", "kind"} <= set(np.load(NPZ).files)):
        convert()
    return WalkGraph() if NPZ.exists() else None


def walks_from(lat: float, lon: float, targets: list[tuple[str, float, float]], max_m: float,
               reverse: bool = False) -> dict[str, tuple[float, list[tuple[float, float]], bool]]:
    """Walking distance from (lat, lon) to each target within max_m: key -> (metres, path, on_network).
    reverse=True returns paths ending at (lat, lon) (for the walk from the last stop to the destination).
    A walk keeps to pavements (the graph's costs); where that makes it longer than the limit, it takes softer
    penalties, then the shortest way (g.fallback_costs), so keeping to pavements never loses a walk in range."""
    near = [(k, a, b) for k, a, b in targets if _metres(lat, lon, a, b) <= max_m]
    limit = max_m * 1.2  # a walk counts up to this long (targets are picked by crow-fly <= max_m)
    out: dict[str, tuple[float, list, bool]] = {}
    g = graph()
    src = g.snap(lat, lon) if g and near else None
    costs = [g.cost, *g.fallback_costs] if src is not None else []
    runs: list = [None] * len(costs)  # Dijkstra from the start under each cost, run when first needed
    if src is not None:
        L = float(g.lengths[src.k])
        heads = {int(g.src[src.k]): src.along, int(g.indices[src.k]): L - src.along}  # metres to the street's ends

    def run(i):
        if runs[i] is None:
            f = g.factor(src.k, costs[i])
            # cost is minimised; the search stops where the cheapest way is longer than the limit in metres
            runs[i] = g.shortest({n: m * f for n, m in heads.items()}, max_metres=limit, start_metres=heads, cost=costs[i])
        return runs[i]

    for k, a, b in near:
        dst = g.snap(a, b) if g else None
        if src is not None and dst is not None:
            w = None
            for i, cost in enumerate(costs):
                w = g.walk(src, dst, *run(i), factor=g.factor(dst.k, cost), ends=((lat, lon), (a, b)))
                if w is not None and src.perp + w[0] + dst.perp <= limit:
                    break
            if w is None:
                continue  # both ends are on the street network: its walk is longer than the limit
            metres, shape = w
            result = (src.perp + metres + dst.perp, _dedupe([(lat, lon)] + shape + [(a, b)]), True)
        else:
            result = (_metres(lat, lon, a, b) * transfers.STREET_DETOUR, [(lat, lon), (a, b)], False)
        if result[0] <= limit:
            m, path, on = result
            out[k] = (m, path[::-1] if reverse else path, on)
    return out
