import math
import random

import numpy as np
import pytest

from madridsim.routing import walk

pytestmark = pytest.mark.skipif(not (walk.NPZ.exists() or walk.GRAPHML.exists()),
                                reason="needs `madridsim download` (walking network)")


def _length(path):
    return sum(walk._metres(*p, *q) for p, q in zip(path, path[1:]))


def _middle(g, k):
    pts = g.polyline(k)
    return (pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2


def test_point_on_a_street_snaps_onto_it():
    g = walk.graph()
    # a footpath (every street, in a network converted before street kinds)
    k = next(k for k in range(int(g.indptr[1000]), len(g.indices)) if g.kind[k] == walk.PATH)
    s = g.snap(*_middle(g, k))
    assert s is not None and s.perp < 0.5
    # a carriageway: itself, or a footpath at most PREFER_PATH_M further away
    k = next((k for k in range(int(g.indptr[1000]), len(g.indices)) if g.kind[k] in (walk.ROAD, walk.ROAD_BESIDE_PATH)), None)
    if k is not None:
        s = g.snap(*_middle(g, k))
        assert s is not None and (s.perp < 0.5 or (g.kind[s.k] == walk.PATH and s.perp <= walk.PREFER_PATH_M + 0.5))


def test_walk_follows_streets_end_to_end():
    """The drawn path is the walk: it starts and ends at the two points, and its length is the distance (stretches
    along a carriageway are drawn on its pavement, a few metres off the centreline the metres are measured on: stepping
    onto it and round the outside of corners adds a little)."""
    from madridsim.gtfs.network import load_exits

    g = walk.graph()
    rng = random.Random(2)
    exits = [e for e in load_exits()[0] if g.snap(e["lat"], e["lon"])]
    checked, off = 0, []
    for _ in range(40):
        e = rng.choice(exits)
        ang, r = rng.uniform(0, 2 * math.pi), rng.uniform(200, 900)
        lat = e["lat"] + r * math.sin(ang) / 111_320
        lon = e["lon"] + r * math.cos(ang) / (111_320 * math.cos(math.radians(e["lat"])))
        w = walk.walks_from(lat, lon, [("exit", e["lat"], e["lon"])], 1200, reverse=True).get("exit")
        if not w or not w[2]:
            continue
        metres, path, _ = w
        checked += 1
        assert path[0] == (e["lat"], e["lon"]) and path[-1] == (lat, lon)
        assert metres >= walk._metres(lat, lon, e["lat"], e["lon"]) - 1
        assert abs(_length(path) - metres) <= 0.05 * metres + 2
        off.append(abs(_length(path) - metres) / metres)
    assert checked >= 20
    assert sum(off) / len(off) < 0.01


def test_too_far_on_the_network_is_not_a_straight_line():
    g = walk.graph()
    a, b = (40.4168, -3.7038), (40.4239, -3.7122)  # Sol -> Plaza de España, ~1.1 km crow-fly
    assert g.snap(*a) and g.snap(*b)
    w = walk.walks_from(*a, [("x", *b)], 1000).get("x")  # its street walk is over 1.2 km
    assert w is None or w[2]


# ---------- street kinds on the downloaded network ----------

def _kinds_graph():
    g = walk.graph()
    if not g.kind.any():
        pytest.skip("walking network converted before street kinds were kept")
    return g


def _sample_routes(g, n, seed):
    """Streets followed by walks from random points within 200-900 m of a Metro exit, like the planner's."""
    from madridsim.gtfs.network import load_exits

    rng = random.Random(seed)
    exits = [e for e in load_exits()[0] if g.snap(e["lat"], e["lon"])]
    for _ in range(n):
        e = rng.choice(exits)
        ang, r = rng.uniform(0, 2 * math.pi), rng.uniform(200, 900)
        lat = e["lat"] + r * math.sin(ang) / 111_320
        lon = e["lon"] + r * math.cos(ang) / (111_320 * math.cos(math.radians(e["lat"])))
        src, dst = g.snap(lat, lon), g.snap(e["lat"], e["lon"])
        if not src or not dst:
            continue
        L, f = float(g.lengths[src.k]), g.factor(src.k)
        heads = {int(g.src[src.k]): src.along, int(g.indices[src.k]): L - src.along}
        dist, prev = g.shortest({n: m * f for n, m in heads.items()}, max_metres=1440, start_metres=heads)
        edges = g.route_edges(src, dst, dist, prev)
        if edges:
            yield edges


def test_every_kind_of_street_is_in_the_network():
    g = _kinds_graph()
    assert {walk.PATH, walk.ROAD, walk.ROAD_BESIDE_PATH, walk.NO_WALK, walk.ROAD_BETWEEN_PATHS} <= set(np.unique(g.kind).tolist())


def test_walks_never_use_a_tunnel_slip_road_or_road_with_no_pavement():
    g = _kinds_graph()
    routes = list(_sample_routes(g, 200, 5))
    assert len(routes) >= 100
    assert not [k for edges in routes for k, m in edges if g.kind[k] == walk.NO_WALK and m > 0]


def test_walks_keep_off_carriageways_that_have_a_footpath_beside_them():
    g = _kinds_graph()
    plain = walk.WalkGraph()  # the same streets, all costed by length alone
    plain._factor = np.ones(len(plain._factor))
    plain.cost = plain.lengths.astype(float)
    beside = (walk.ROAD_BESIDE_PATH, walk.ROAD_BETWEEN_PATHS)

    def share(graph):
        edges = [e for r in _sample_routes(graph, 200, 6) for e in r]
        return sum(m for k, m in edges if g.kind[k] in beside) / sum(m for _, m in edges)

    assert share(g) < 0.5 * share(plain)


def test_metro_exits_join_a_footpath_where_there_is_one():
    from madridsim.gtfs.network import load_exits

    g = _kinds_graph()
    snaps = [s for s in (g.snap(e["lat"], e["lon"]) for e in load_exits()[0]) if s]
    on_road = sum(g.kind[s.k] in (walk.ROAD, walk.ROAD_BESIDE_PATH, walk.ROAD_BETWEEN_PATHS) for s in snaps) / len(snaps)
    assert on_road < 0.08  # 11.5% joined a carriageway before street kinds, 3.2% after
