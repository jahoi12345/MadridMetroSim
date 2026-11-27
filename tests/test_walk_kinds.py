"""Street kinds in the walking graph: carriageways beside a footpath cost more (more still with footpaths on both
sides), tunnels / slip roads / trunk roads / roads with no pavement are never walked, mapped pavements that stop short
are joined to the next street, keeping to pavements never loses a walk that is in range, and points join a footpath
first. Small made-up graphs near Sol, no downloaded data."""
import math
import random

import numpy as np

from madridsim.routing import walk
from madridsim.routing.walk import NO_WALK, PATH, ROAD, ROAD_BESIDE_PATH, ROAD_BETWEEN_PATHS

LAT0, LON0 = 40.4168, -3.7038


def pt(x, y):
    """(lat, lon) of a point x metres east and y metres north of Sol."""
    return LAT0 + y / 111_320, LON0 + x / (111_320 * math.cos(math.radians(LAT0)))


def north(p):
    return (p[0] - LAT0) * 111_320


def build(tmp_path, nodes, streets, mark=True, kinds=True, bridge=False):
    """A WalkGraph from nodes {name: (x, y)} and streets [(a, b, highway, tags)]. tags: tunnel, sidewalk (list),
    lanes, footway, way_m (the OSM way's length, default the street's), level (a bridge or tunnel), ring (a
    roundabout's ring)."""
    names = list(nodes)
    idx = {n: i for i, n in enumerate(names)}
    lat = [pt(*nodes[n])[0] for n in names]
    lon = [pt(*nodes[n])[1] for n in names]
    out = {}
    for a, b, highway, *extra in streets:
        tags = extra[0] if extra else {}
        i, j = idx[a], idx[b]
        length = walk._metres(lat[i], lon[i], lat[j], lon[j])
        kind = walk.classify_street(highway, tags.get("tunnel"), set(tags.get("sidewalk", ())))
        ex = {"way_m": tags.get("way_m", length), "lanes": tags.get("lanes", 0.0), "footway": tags.get("footway"),
              "level": bool(tags.get("level") or tags.get("tunnel")), "ring": bool(tags.get("ring"))}
        out[(i, j) if i < j else (j, i)] = [length, [], kind, highway, ex]
    if bridge:
        walk.bridge_sidewalk_ends(lat, lon, out)
    if mark:
        walk.mark_beside_path(lat, lon, out)
    arrays = walk.pack(lat, lon, out)
    if not kinds:
        del arrays["kind"]
    np.savez(tmp_path / "g.npz", **arrays)
    return walk.WalkGraph(tmp_path / "g.npz")


def kinds_of(g):
    """{(from, to): kind} by node index for the first direction of each street."""
    return {(int(g.src[k]), int(g.indices[k])): int(g.kind[k]) for k in range(len(g.indices)) if g.src[k] < g.indices[k]}


# A 200 m street along y = 0 with a pavement mapped as its own footway 8 m north, joined to it at both ends.
PAVEMENT = ({"A": (0, 0), "B": (200, 0), "E": (0, 8), "F": (200, 8)},
            [("A", "B", "tertiary"), ("E", "F", "footway"), ("A", "E", "footway"), ("B", "F", "footway")])


def test_street_kinds_from_osm_tags():
    c = walk.classify_street
    assert c("footway", None, set()) == c("steps", "yes", set()) == c("track", None, set()) == PATH  # an underpass is fine
    assert c("residential", None, set()) == c("residential", "building_passage", set()) == ROAD
    assert c("residential", "yes", set()) == c("primary", "culvert", set()) == NO_WALK
    assert c("secondary_link", None, set()) == c("trunk_link", None, set()) == NO_WALK
    assert c("primary", None, {"no"}) == c("primary", None, {"no", "none"}) == NO_WALK
    assert c("primary", None, {"yes", "no"}) == c("primary", None, {"separate"}) == c("primary", None, {"both"}) == ROAD
    assert c("primary", None, set()) == ROAD  # untagged is not the same as no pavement
    assert c("trunk", None, set()) == c("trunk", None, {"no"}) == NO_WALK  # a trunk road only with a pavement
    assert c("trunk", None, {"both"}) == c("trunk", None, {"right"}) == ROAD
    assert c("busway", None, set()) == ROAD  # a bus-only carriageway is a carriageway


def test_a_carriageway_with_a_footpath_alongside_is_marked(tmp_path):
    g = build(tmp_path, *PAVEMENT)
    k = kinds_of(g)
    assert k[(0, 1)] == ROAD_BESIDE_PATH  # A-B
    assert k[(2, 3)] == k[(0, 2)] == k[(1, 3)] == PATH


def test_what_does_not_run_alongside_does_not_count(tmp_path):
    nodes = {"A": (0, 0), "B": (200, 0)}
    far = {**nodes, "E": (0, 45), "F": (200, 45)}  # 45 m away: too far even for a wide road
    assert kinds_of(build(tmp_path, far, [("A", "B", "tertiary"), ("E", "F", "footway")]))[(0, 1)] == ROAD
    side = {**nodes, "E": (100, 3), "F": (100, 80)}  # a side street's pavement, at right angles: not alongside
    assert kinds_of(build(tmp_path, side, [("A", "B", "residential"), ("E", "F", "footway")]))[(0, 1)] == ROAD
    crossing = {**nodes, "C": (100, -5), "D": (100, 15)}  # a 20 m crossing is a link, not a pavement
    assert kinds_of(build(tmp_path, crossing, [("A", "B", "tertiary"), ("C", "D", "footway")]))[(0, 1)] == ROAD
    short = {**nodes, "E": (0, 8), "F": (60, 8)}  # alongside the first quarter only: one of three points
    assert kinds_of(build(tmp_path, short, [("A", "B", "tertiary"), ("E", "F", "footway")]))[(0, 1)] == ROAD
    stairs = {**nodes, "E": (0, 8), "F": (200, 8)}  # steps are not a pavement
    assert kinds_of(build(tmp_path, stairs, [("A", "B", "tertiary"), ("E", "F", "steps")]))[(0, 1)] == ROAD


def test_near_agrees_with_a_brute_force_check():
    rng = random.Random(4)
    px, py = np.array([rng.uniform(0, 400) for _ in range(300)]), np.array([rng.uniform(0, 400) for _ in range(300)])
    qx, qy = np.array([rng.uniform(-30, 430) for _ in range(500)]), np.array([rng.uniform(-30, 430) for _ in range(500)])
    expected = [bool((((px - x) ** 2 + (py - y) ** 2) <= 400).any()) for x, y in zip(qx, qy)]
    assert walk._near(qx, qy, px, py, 20.0).tolist() == expected


def _walk(g, monkeypatch, a, b, max_m=400):
    monkeypatch.setattr(walk, "graph", lambda: g)
    return walk.walks_from(*pt(*a), [("x", *pt(*b))], max_m).get("x")


def test_a_walk_takes_the_pavement_not_the_carriageway(tmp_path, monkeypatch):
    start, end = (0, 4), (200, 4)  # on the links at either end
    metres, path, on = _walk(build(tmp_path, *PAVEMENT), monkeypatch, start, end)
    assert on and 205 <= metres <= 215  # the same distance either way, but along the footway
    assert max(north(p) for p in path) >= 7.5  # it reaches the footway's line, 8 m north; the road's never leaves 4 m
    # without the footpath the carriageway is the only way, and is walked
    nodes, streets = PAVEMENT[0], [s for s in PAVEMENT[1] if s[2] != "footway" or s[:2] != ("E", "F")]
    metres, path, on = _walk(build(tmp_path, nodes, streets), monkeypatch, (0, 0), (200, 0))
    assert on and 195 <= metres <= 205
    # a graph from before street kinds were kept walks every street at its length
    metres, path, on = _walk(build(tmp_path, *PAVEMENT, kinds=False), monkeypatch, (0, 0), (200, 0))
    assert on and 195 <= metres <= 205 and abs(north(path[len(path) // 2])) < 1


def test_a_tunnel_slip_road_or_road_with_no_pavement_is_never_walked(tmp_path, monkeypatch):
    for tags, highway in (({"tunnel": "yes"}, "primary"), ({}, "primary_link"), ({"sidewalk": ["no"]}, "primary")):
        nodes = {"A": (0, 0), "B": (200, 0), "C": (100, 120)}
        around = [("A", "B", highway, tags), ("A", "C", "footway"), ("C", "B", "footway")]  # 312 m round
        g = build(tmp_path, nodes, around)
        assert kinds_of(g)[(0, 1)] == NO_WALK
        metres, path, on = _walk(g, monkeypatch, (0, 0), (200, 0), max_m=500)
        assert on and metres > 300 and max(north(p) for p in path) > 100  # the long way round
        # two footways joined only by the street that is not walked: no walk, not a way through it
        apart = {"A": (0, 0), "B": (200, 0), "P": (0, 20), "Q": (200, 20)}
        g = build(tmp_path, apart, [("A", "B", highway, tags), ("A", "P", "footway"), ("B", "Q", "footway")])
        assert _walk(g, monkeypatch, (0, 5), (200, 5)) is None


def test_a_point_joins_a_footpath_if_one_is_nearly_as_close(tmp_path):
    nodes = {"A": (-100, 0), "B": (100, 0), "E": (-100, 10), "F": (100, 10)}
    g = build(tmp_path, nodes, [("A", "B", "tertiary"), ("E", "F", "footway")])
    s = g.snap(*pt(0, 3))  # 3 m from the carriageway, 7 m from the footpath
    assert g.kind[s.k] == PATH and 6.5 < s.perp < 7.5
    # a footpath much further than the carriageway is not worth the walk across
    far = build(tmp_path, {**nodes, "E": (-100, 50), "F": (100, 50)}, [("A", "B", "tertiary"), ("E", "F", "footway")])
    s = far.snap(*pt(0, 3))
    assert far.kind[s.k] == ROAD and s.perp < 3.5


def test_a_point_never_joins_a_street_that_is_not_walked(tmp_path):
    nodes = {"A": (-100, 0), "B": (100, 0), "E": (-100, 30), "F": (100, 30)}
    g = build(tmp_path, nodes, [("A", "B", "primary", {"tunnel": "yes"}), ("E", "F", "footway")])
    s = g.snap(*pt(0, 1))  # right on the tunnel
    assert g.kind[s.k] == PATH and 28 < s.perp < 31
    only = build(tmp_path, {"A": (-100, 0), "B": (100, 0)}, [("A", "B", "primary", {"tunnel": "yes"})])
    assert only.snap(*pt(0, 1)) is None


def test_route_edges_name_the_streets_and_the_metres_walked(tmp_path):
    g = build(tmp_path, *PAVEMENT)
    a, b = g.snap(*pt(0, 4)), g.snap(*pt(200, 4))
    dist, prev = g.shortest({int(g.src[a.k]): a.along * g.factor(a.k), int(g.indices[a.k]): (float(g.lengths[a.k]) - a.along) * g.factor(a.k)}, 2000)
    edges = g.route_edges(a, b, dist, prev)
    assert {int(g.kind[k]) for k, _ in edges} == {PATH}
    assert abs(sum(m for _, m in edges) - 208) < 3


def test_a_wide_road_counts_a_pavement_further_out(tmp_path):
    nodes = {"A": (0, 0), "B": (200, 0), "E": (0, 30), "F": (200, 30)}  # a footway 30 m from the centreline
    assert kinds_of(build(tmp_path, nodes, [("A", "B", "tertiary"), ("E", "F", "footway")]))[(0, 1)] == ROAD_BESIDE_PATH
    assert kinds_of(build(tmp_path, nodes, [("A", "B", "residential"), ("E", "F", "footway")]))[(0, 1)] == ROAD
    lanes = [("A", "B", "residential", {"lanes": 3.0}), ("E", "F", "footway")]
    assert kinds_of(build(tmp_path, nodes, lanes))[(0, 1)] == ROAD_BESIDE_PATH


def test_a_pavement_split_at_every_crossing_still_counts(tmp_path):
    nodes = {"A": (0, 0), "B": (200, 0), **{f"P{i}": (20 * i, 8) for i in range(11)}}
    pieces = [(f"P{i}", f"P{i + 1}", "footway") for i in range(10)]  # 20 m pieces
    one_way = [("A", "B", "tertiary")] + [(*p, {"way_m": 200.0}) for p in pieces]  # of one 200 m OSM way
    assert kinds_of(build(tmp_path, nodes, one_way))[(0, 1)] == ROAD_BESIDE_PATH
    separate = [("A", "B", "tertiary")] + [(*p, {"way_m": 20.0}) for p in pieces]  # ten 20 m ways: links
    assert kinds_of(build(tmp_path, nodes, separate))[(0, 1)] == ROAD


def test_pavements_on_both_sides(tmp_path):
    nodes = {"A": (0, 0), "B": (200, 0), "E": (0, 8), "F": (200, 8), "G": (0, -8), "H": (200, -8)}
    both = [("A", "B", "residential"), ("E", "F", "footway"), ("G", "H", "footway")]
    assert kinds_of(build(tmp_path, nodes, both))[(0, 1)] == ROAD_BETWEEN_PATHS
    one = [("A", "B", "residential"), ("G", "H", "footway")]
    assert kinds_of(build(tmp_path, nodes, one))[(0, 1)] == ROAD_BESIDE_PATH
    g = build(tmp_path, nodes, both)
    k = next(k for k in range(len(g.indices)) if g.kind[k] == ROAD_BETWEEN_PATHS)
    assert g.factor(k) == walk.BOTH_SIDES_PENALTY > walk.PAVEMENT_PENALTY


def test_near_sides_agrees_with_a_brute_force_check():
    rng = random.Random(5)
    n, q = 300, 400
    px, py = np.array([rng.uniform(0, 300) for _ in range(n)]), np.array([rng.uniform(0, 300) for _ in range(n)])
    pa = np.array([rng.uniform(-math.pi, math.pi) for _ in range(n)])
    qx, qy = np.array([rng.uniform(-20, 320) for _ in range(q)]), np.array([rng.uniform(-20, 320) for _ in range(q)])
    qa = np.array([rng.uniform(-math.pi, math.pi) for _ in range(q)])
    qr = np.array([rng.choice((20.0, 40.0)) for _ in range(q)])
    left, right = walk._near_sides(qx, qy, qa, qr, px, py, pa, 30.0)
    for i in range(q):
        d = np.hypot(px - qx[i], py - qy[i])
        par = np.abs(np.cos(pa - qa[i])) >= math.cos(math.radians(30))
        side = np.cos(qa[i]) * (py - qy[i]) - np.sin(qa[i]) * (px - qx[i])
        ok = (d <= qr[i]) & par
        assert left[i] == bool((ok & (side >= 0)).any()) and right[i] == bool((ok & (side <= 0)).any())


# A street along y = 0 with a sidewalk 12 m north that stops 6 m short of a footway leaving the street at x = 106.
GAP = ({"A": (0, 0), "B": (200, 0), "E": (0, 12), "F": (100, 12), "X": (106, 0), "D": (106, 40)},
       [("A", "X", "residential"), ("X", "B", "residential"), ("A", "E", "footway"),
        ("E", "F", "footway", {"footway": "sidewalk"}), ("X", "D", "footway")])


def test_a_pavement_that_stops_short_is_joined_to_the_next_street(tmp_path, monkeypatch):
    g = build(tmp_path, *GAP, bridge=True)
    assert len(g.lat) == 7  # a junction added where the join meets X-D
    metres, path, on = _walk(g, monkeypatch, (0, 12), (106, 30))
    assert on and 120 <= metres <= 128  # along the sidewalk, across the 6 m gap, up X-D: not back to the road
    assert min(north(p) for p in path) > 10
    assert abs(sum(walk._metres(*p, *q) for p, q in zip(path, path[1:])) - metres) < 1
    # without the join the walk has to go back to the road
    metres, path, on = _walk(build(tmp_path, *GAP), monkeypatch, (0, 12), (106, 30))
    assert on and metres > 140 and min(north(p) for p in path) < 5  # back on the road's pavement (drawn 4 m out)


def test_a_pavement_is_never_joined_to_a_tunnel_a_bridge_or_a_street_too_far(tmp_path):
    nodes, streets = GAP
    for tags in ({"level": True}, {"tunnel": "yes"}):
        g = build(tmp_path, nodes, streets[:4] + [("X", "D", "footway", tags)], bridge=True)
        assert len(g.lat) == 6  # no junction added
    far = {**nodes, "X": (112, 0), "D": (112, 40)}  # 12 m away
    assert len(build(tmp_path, far, streets, bridge=True).lat) == 6
    level = streets[:3] + [("E", "F", "footway", {"footway": "sidewalk", "level": True}), streets[4]]
    assert len(build(tmp_path, nodes, level, bridge=True).lat) == 6  # a sidewalk on a bridge stays as it is
    # nor is one joined onto a street that is never walked
    assert len(build(tmp_path, nodes, streets[:4] + [("X", "D", "trunk")], bridge=True).lat) == 6


def test_keeping_to_pavements_never_loses_a_walk_in_range(tmp_path, monkeypatch):
    # A 200 m street with a footpath alongside (x3; 18 m off, so the ends join the street), and a 256 m way round.
    nodes = {"A": (0, 0), "B": (200, 0), "C": (100, 80), "E": (0, 18), "F": (200, 18)}
    streets = [("A", "B", "tertiary"), ("A", "C", "footway"), ("C", "B", "footway"), ("E", "F", "footway")]
    g = build(tmp_path, nodes, streets)
    assert kinds_of(g)[(0, 1)] == ROAD_BESIDE_PATH
    metres, path, on = _walk(g, monkeypatch, (0, 0), (200, 0), max_m=300)  # in range: the way round
    assert on and 250 <= metres <= 260
    metres, path, on = _walk(g, monkeypatch, (0, 0), (200, 0), max_m=205)  # the way round is over the 246 m limit
    assert on and 195 <= metres <= 205  # so the street, not no walk
    # the search stops on metres walked, not on cost: a walk along a x3 street is found up to the limit
    only = build(tmp_path, nodes, [("A", "B", "tertiary"), ("E", "F", "footway")])
    metres, path, on = _walk(only, monkeypatch, (0, 0), (200, 0), max_m=205)  # cost 600, over 1.6 x the 246 m limit
    assert on and 195 <= metres <= 205


# ---------- carriageways, rings and major roads cost more; walks along them are drawn on the pavement ----------

def test_a_mapped_footpath_nearly_as_short_beats_the_carriageway(tmp_path, monkeypatch):
    # a 200 m street, and a footpath 22 m north of it (too far to be its pavement), 244 m from end to end
    nodes = {"A": (0, 0), "B": (200, 0), "E": (0, 22), "F": (200, 22)}
    streets = [("A", "B", "residential"), ("A", "E", "footway"), ("E", "F", "footway"), ("F", "B", "footway")]
    g = build(tmp_path, nodes, streets)
    assert kinds_of(g)[(0, 1)] == ROAD and g.factor(g.entry(0, 1)) == walk.ROAD_PENALTY
    metres, path, on = _walk(g, monkeypatch, (0, -3), (200, -3))
    assert on and 240 <= metres <= 255 and max(north(p) for p in path) > 20  # the footpath, 1.22 x as long
    # a footpath twice as long is not worth it: the street is walked
    far = build(tmp_path, {**nodes, "E": (0, 100), "F": (200, 100)}, streets)
    metres, path, on = _walk(far, monkeypatch, (0, -3), (200, -3), max_m=500)
    assert on and 195 <= metres <= 210


def test_a_roundabout_ring_or_major_road_costs_like_a_road_beside_a_footpath(tmp_path):
    nodes = {"A": (0, 0), "B": (200, 0), "C": (0, 300), "D": (200, 300), "E": (0, 600), "F": (200, 600)}
    g = build(tmp_path, nodes, [("A", "B", "tertiary", {"ring": True}), ("C", "D", "primary"), ("E", "F", "tertiary")])
    assert g.factor(g.entry(0, 1)) == walk.RING_PENALTY
    assert g.factor(g.entry(2, 3)) == walk.MAJOR_ROAD_PENALTY
    assert g.factor(g.entry(4, 5)) == walk.ROAD_PENALTY
    # a footpath ring (a path round a square) is still a footpath
    path_ring = build(tmp_path, nodes, [("A", "B", "footway", {"ring": True})])
    assert path_ring.factor(path_ring.entry(0, 1)) == 1.0


def test_a_walk_along_a_carriageway_is_drawn_on_its_pavement(tmp_path, monkeypatch):
    # a 200 m two-lane street; the walk leaves it up a footway to the north at its east end
    nodes = {"A": (0, 0), "B": (200, 0), "N": (200, 60)}
    g = build(tmp_path, nodes, [("A", "B", "residential"), ("B", "N", "footway")])
    metres, path, on = _walk(g, monkeypatch, (0, 0), (200, 60))
    assert on and 255 <= metres <= 265  # metres along the centreline
    along = [p for p in path[1:-1] if north(p) < 50]
    assert along and all(3.5 <= north(p) <= 4.5 for p in along)  # 2 lanes x 1.5 m + 1 m, on the north side
    assert abs(sum(walk._metres(*p, *q) for p, q in zip(path, path[1:])) - metres) < 0.01 * metres + 1
    # leaving to the south, it keeps to the south pavement
    g = build(tmp_path, {**nodes, "N": (200, -60)}, [("A", "B", "residential"), ("B", "N", "footway")])
    metres, path, on = _walk(g, monkeypatch, (0, 0), (200, -60))
    assert all(-4.5 <= north(p) <= -3.5 for p in path[1:-1] if north(p) > -50)
    # a short hop along a carriageway (a crossing) is left on the centreline
    hop = {"A": (0, 0), "B": (10, 0), "P": (0, 50), "Q": (10, -50)}
    g = build(tmp_path, hop, [("A", "B", "residential"), ("P", "A", "footway"), ("B", "Q", "footway")])
    metres, path, on = _walk(g, monkeypatch, (0, 50), (10, -50))
    assert on and any(abs(north(p)) < 0.01 for p in path)


def test_offset_line_mitres_its_corners():
    line = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0)]  # east, then north: a left turn
    left = walk._offset_line(line, 4.0)
    assert [tuple(round(v, 6) for v in p) for p in left] == [(0.0, 4.0), (96.0, 4.0), (96.0, 100.0)]  # inside the turn
    right = walk._offset_line(line, -4.0)
    assert [tuple(round(v, 6) for v in p) for p in right] == [(0.0, -4.0), (104.0, -4.0), (104.0, 100.0)]
    back = walk._offset_line([(0.0, 0.0), (100.0, 0.0), (0.0, 1.0)], 4.0)  # a U-turn is cut, not a spike
    assert len(back) == 4 and max(abs(x) for x, _ in back) < 105


def test_a_roundabout_ring_is_drawn_round_its_outside(tmp_path, monkeypatch):
    # a 12-sided ring of radius 30 m (two lanes), a street from the north and a footway leaving to the east
    ring = {f"R{i}": (30 * math.sin(math.radians(30 * i)), 30 * math.cos(math.radians(30 * i))) for i in range(12)}
    nodes = {**ring, "N": (0, 150), "E": (150, 0)}
    streets = [(f"R{i}", f"R{(i + 1) % 12}", "tertiary", {"ring": True}) for i in range(12)]
    streets += [("N", "R0", "residential"), ("R3", "E", "footway")]
    g = build(tmp_path, nodes, streets)
    for a, b in (((0, 150), (150, 0)), ((150, 0), (0, 150))):  # either way round
        metres, path, on = _walk(g, monkeypatch, a, b)
        assert on and 240 + 45 <= metres <= 240 + 50  # 120 m each of street and footway, a quarter of the ring
        radii = [math.hypot((p[1] - LON0) * 111_320 * math.cos(math.radians(LAT0)), north(p)) for p in path]
        assert min(radii) >= 30  # never inside the ring (its centreline is at 30 m; the street's pavement meets it there)
        assert any(33 <= r <= 35 for r in radii)  # its pavement: 2 lanes x 1.5 m + 1 m outside
