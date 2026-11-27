"""Ride geometry: cutting a trip's GTFS shape into per-hop paths at its stops (model.slice_shape and friends)."""

import math

import pytest

from madridsim.routing.model import (FreqBand, FreqRoute, Model, Stop, _along, _metres, hop_shapes, project_stops,
                                     slice_shape, track_hops)
from madridsim.routing.planner import _ride_path

LAT0, LON0 = 40.4, -3.7


def _pt(east_m, north_m=0.0):
    return (LAT0 + north_m / 111_320, LON0 + east_m / (111_320 * math.cos(math.radians(LAT0))))


def test_slice_interpolates_its_ends():
    pts = [_pt(x) for x in (0, 100, 200, 300, 400)]
    cum = _along(pts)
    cut = slice_shape(pts, cum, 150, 320)
    assert _metres(cut[0], _pt(150)) < 0.5 and _metres(cut[-1], _pt(320)) < 0.5
    assert cut[1:-1] == [pts[2], pts[3]]  # the shape points strictly between the two cuts


def test_projection_follows_an_out_and_back_shape_in_order():
    # Out east along a street and back west 8 m north of it: the return stops are nearer the outbound pass
    # by the crow flies, but they come after it, so they must land on the way back.
    out = [_pt(x) for x in range(0, 1001, 50)]
    back = [_pt(x, 8) for x in range(1000, -1, -50)]
    pts = out + back
    cum = _along(pts)
    stops = [_pt(200), _pt(800), _pt(600, 3), _pt(200, 3)]
    along = project_stops(pts, cum, stops)
    total = cum[-1]
    assert along[0] == pytest.approx(200, abs=1) and along[1] == pytest.approx(800, abs=1)
    assert along[2] == pytest.approx(total - 600, abs=1) and along[3] == pytest.approx(total - 200, abs=1)


def test_projection_on_a_loop_puts_the_last_stop_at_the_end():
    loop = [_pt(500 * math.sin(a), 500 * math.cos(a)) for a in (i * 2 * math.pi / 60 for i in range(61))]
    cum = _along(loop)
    along = project_stops(loop, cum, [loop[0], loop[15], loop[30], loop[0]])
    assert along[0] == pytest.approx(0, abs=1) and along[-1] == pytest.approx(cum[-1], abs=1)


def test_hops_join_on_the_shape_and_fall_back_straight():
    # A street with a 3 km detour between stops 200 m apart (a bad projection), and a stop 400 m off the shape.
    pts = [_pt(0), _pt(500), _pt(500, 1500), _pt(700, 1500), _pt(700), _pt(2000)]
    cum = _along(pts)
    stops = [_pt(0, 10), _pt(400, 10), _pt(800, -10), _pt(1500, 400)]
    along = project_stops(pts, cum, stops)
    assert along[3] is None  # too far off the shape
    hops, straight = hop_shapes(pts, cum, stops, along)
    assert hops[0] == []
    assert _metres(hops[1][0], _pt(0)) < 1 and _metres(hops[1][-1], _pt(400)) < 1  # cut to cut, on the street
    assert straight == [2, 3]
    assert hops[2] == [stops[1], stops[2]] and hops[3] == [stops[2], stops[3]]
    # With the feed's own distances the detour is real (a bus round a block), so it is kept.
    hops, straight = hop_shapes(pts, cum, stops[:3], [0, 400, 3800], projected=False)
    assert straight == [] and len(hops[2]) > 2


def test_ride_path_starts_and_ends_at_the_stops():
    stops = {s: Stop(s, s, *p, "emt") for s, p in {"A": _pt(0, 12), "B": _pt(300, 12), "C": _pt(600, 12)}.items()}
    shapes = [[], [_pt(0), _pt(300)], [_pt(300), _pt(600)]]
    route = FreqRoute("r", "emt", "1", "#000", "#fff", "C", ["A", "B", "C"], [FreqBand(0, 86400, 600, [0, 60, 120])], shapes)
    model = Model("2026-10-27", "weekday", stops, [route], {}, {}, [])
    path = _ride_path(model, route, 0, 2)
    assert path == [(stops["A"].lat, stops["A"].lon), _pt(0), _pt(300), _pt(600), (stops["C"].lat, stops["C"].lon)]


def test_cercanias_hops_follow_the_track_graph():
    # Stations A-B-C-D on line C1's track; C2 alone has C-D... and E is no station at all.
    stations = {c: _pt(x) for c, x in zip("ABCD", (0, 1000, 2000, 3000))}
    ab, bc, cd = ([_pt(x0), _pt(x0 + 500, 30), _pt(x0 + 1000)] for x0 in (0, 1000, 2000))
    graph = {"C1": {"A": {"B": ab}, "B": {"A": ab[::-1], "C": bc}, "C": {"B": bc[::-1]}},
             None: {"A": {"B": ab}, "B": {"A": ab[::-1], "C": bc}, "C": {"B": bc[::-1], "D": cd}, "D": {"C": cd[::-1]}}}
    stop = {c: _pt(x, -40) for c, x in zip("ABCDE", (0, 1000, 2000, 3000, 9000))}
    hops, straight = track_hops(stations, graph, [stop["C"], stop["B"]], "C1")
    assert hops[1] == bc[::-1] and straight == []  # the tramo, turned to run the way the train does
    hops, straight = track_hops(stations, graph, [stop["A"], stop["C"], stop["D"], stop["E"]], "C1")
    assert hops[1] == ab + bc[1:]  # skipping B: the chain of tramos
    assert hops[2] == cd  # not on C1's own track: another line's
    assert straight == [3] and hops[3] == [stop["D"], stop["E"]]
