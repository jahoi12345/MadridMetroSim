"""The travel-time map (routing/reach.py): one search to every stop, its Monte Carlo, the walk onto the grid."""

import json
import math

import numpy as np
import pytest

from madridsim.routing import reach, transfers, walk
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop, TripRoute
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.planner import _itinerary, service_day_start
from madridsim.routing.raptor import raptor, reconstruct

DAY = "2026-10-28"


def _toy_model():
    """A-B-C-E on a frequency line (every 8 min, 2 min a hop), C-D timetabled (a train every 15 min, 5 min ride),
    F-E on a second frequency line, and a 60 s walk B -> X."""
    lat = lambda i: 40.40 + 0.002 * i  # noqa: E731
    stops = {s: Stop(s, s, lat(i), -3.70, "metro", access=[(lat(i), -3.70, transfers.STOP_LABEL)])
             for i, s in enumerate("ABCDEFX")}
    line1 = FreqRoute("f", "metro", "1", "#f00", "#fff", "E", ["A", "B", "C", "E"],
                      [FreqBand(6 * 3600, 23 * 3600, 480, [0, 120, 240, 360])])
    line2 = FreqRoute("g", "metro", "2", "#0f0", "#fff", "E", ["F", "E"], [FreqBand(6 * 3600, 23 * 3600, 300, [0, 200])])
    trips = [(f"t{n}", [8 * 3600 + 900 * n, 8 * 3600 + 900 * n + 300], [8 * 3600 + 900 * n, 8 * 3600 + 900 * n + 300])
             for n in range(-4, 8)]
    train = TripRoute("t", "cercanias", "C1", "#00f", "#fff", "D", ["C", "D"], trips)
    routes = [line1, line2, train]
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    footpaths = {"B": [("X", 60.0, "interchange", 0.0)]}
    return Model(DAY, "weekday", stops, routes, by_stop, footpaths, [])


def _access(metres=100.0):
    # as planner._access: (seconds to the platform, metres, path, via, on network); the stop's own entry time
    return {"A": (metres / transfers.WALK_SPEED_MS + transfers.ENTRY_S["metro"], metres, [], None, True),
            "F": (2 * metres / transfers.WALK_SPEED_MS + transfers.ENTRY_S["metro"], 2 * metres, [], None, True)}


def _day_start():
    from datetime import date
    return service_day_start(date.fromisoformat(DAY))


def test_one_to_all_matches_point_to_point():
    """Every stop the one-to-all search reaches by a ride gets the arrival a search to that stop alone finds."""
    m, acc = _toy_model(), _access()
    t0 = 7 * 3600 + 50 * 60
    tr = reach.transit(m, acc, t0, _day_start().timestamp(), Distributions.default(), 3600, runs=64)
    sources = {s: t0 + v[0] for s, v in acc.items()}
    for stop in "BCDE":
        _, by_round, _ = raptor(m, sources, {stop: 0})
        one = min(t for t, (k, s), kind in zip(tr.planned, tr.nodes, tr.kind) if s == stop and kind == "ride")
        assert one + t0 == pytest.approx(min(by_round)), stop
    # X is only walked to (an interchange from B): it is a walk node, after B's ride
    assert [kind for (k, s), kind in zip(tr.nodes, tr.kind) if s == "X"] == ["walk"]


def test_monte_carlo_down_the_tree_matches_simulate():
    """A stop's simulated arrivals are distributed as montecarlo.simulate's for the same journey (walk, wait for a
    frequency line, a timetabled train with lateness and missed trains)."""
    m, acc = _toy_model(), _access()
    t0 = 7 * 3600 + 50 * 60
    midnight = _day_start()
    dists = Distributions.default()
    runs = 20000
    tr = reach.transit(m, acc, t0, midnight.timestamp(), dists, 3600, runs=runs)
    for stop in ("D", "E", "X"):
        r = max(i for i, (k, s) in enumerate(tr.nodes) if s == stop)
        k, s = tr.nodes[r]
        chain = reconstruct(m, tr.labels, k, s)
        it = _itinerary(m, chain, acc, (0.0, 0.0, [], None, True), midnight, t0)
        legs = it["legs"][:-1]  # to the platform: the map adds the exit itself
        dep = midnight.timestamp() + t0
        # The distributions agree: the share of runs in by each time (a quantile can sit in a gap between two
        # trains, where a fraction of a percent moves it minutes).
        for minutes in range(4, 40, 3):
            sim = simulate(legs, dep, dists, runs=runs, arrive_by=dep + minutes * 60)
            assert (tr.samples[r] <= minutes * 60).mean() == pytest.approx(sim["on_time"], abs=0.015), (stop, minutes)
        assert np.quantile(tr.samples[r], 0.9) / 60 == pytest.approx(sim["p90"], abs=0.3), stop


def _street_graph(tmp_path, n=40, step_m=100.0):
    """One straight east-west street of n junctions step_m apart."""
    lat0, lon0 = 40.40, -3.70
    dlon = step_m / (111_320 * math.cos(math.radians(lat0)))
    lat = [lat0] * n
    lon = [lon0 + i * dlon for i in range(n)]
    streets = {(i, i + 1): [step_m, [], walk.PATH, "footway"] for i in range(n - 1)}
    path = tmp_path / "toy_walk.npz"
    np.savez_compressed(path, **walk.pack(lat, lon, streets))
    return walk.WalkGraph(path), lat, lon


def test_street_metres_and_cells(tmp_path):
    g, lat, lon = _street_graph(tmp_path)
    node_m = reach.metres_from(g, lat[0], lon[0], 1440)
    assert node_m[0] == pytest.approx(0, abs=1)
    assert node_m[10] == pytest.approx(1000, abs=2)
    assert 15 not in node_m  # 1,500 m: beyond the limit
    grid = reach.Grid.around(g.lat, g.lon, cell_m=200)
    cells, least, mean = reach.cell_metres(grid, g, node_m)
    assert np.all(least <= mean) and len(cells) >= 7


def test_walking_spread_onto_the_grid(tmp_path):
    """From one exit, a cell's time is the time out of the exit plus the walk to it, at the quantile's speed."""
    g, lat, lon = _street_graph(tmp_path)
    grid = reach.Grid.around(g.lat, g.lon, cell_m=200)
    table = reach.EgressTable(g, grid)
    table.ensure([(lat[0], lon[0])])
    point = np.array([table.index[reach.EgressTable.point(lat[0], lon[0])]])
    out_s = 600.0
    Q = np.array([[[out_s + m / 1.3 for m in reach.KNOTS_M]]])  # one quantile: a steady 1.3 m/s
    best = reach.spread(table, point, Q)[0]
    t = best[grid.cell(np.array(lat), np.array(lon))]
    assert t[0] == pytest.approx(out_s + np.mean([0, 100]) / 1.3, abs=40)  # the cell's mean junction
    reached = t[np.isfinite(t)]
    assert np.all(np.diff(reached) >= 0) and len(reached) >= 13  # further east, later; up to ~1.4 km
    assert not np.isfinite(t[-1])
    # the direct walk from the origin uses the walking-speed quantile
    inv = np.full(10, 1 / 1.3)
    w = reach.walk_only(table, lat[0], lon[0], inv, (0.5,), 3600)[0]
    assert w[grid.cell(lat[20], lon[20])] == pytest.approx(np.mean([1900, 2000, 2100]) / 1.3, rel=0.06)


def test_interpolation_between_knots():
    K = reach.KNOTS_M
    Q = np.array([[0.0, 100.0, 300.0]] * 4)
    m = np.array([0.0, K[1] / 2, (K[1] + K[2]) / 2, K[2]])
    assert reach.interpolate(Q, m) == pytest.approx([0, 50, 200, 300])


def test_banding():
    assert reach.band_index(0) == 0
    assert reach.band_index(5) == 0
    assert reach.band_index(5.5) == 1
    assert reach.band_index(45) == 8
    assert reach.band_index(46) is None
    assert reach.bands_for(45) == reach.BANDS
    assert reach.bands_for(30) == (5, 10, 15, 20, 25, 30)
    assert reach.bands_for(60) == (10, 20, 30, 40, 50, 60)
    assert reach.bands_for(90) == (10, 20, 30, 40, 50, 60, 70, 80, 90)
    assert reach.bands_for(12) == (5, 10, 12)
    assert reach.bands_for(5) == (5,)
    assert reach.band_index(33, reach.bands_for(60)) == 3
    assert reach.BANDS == tuple(sorted(reach.BANDS))


def test_encode_rounds_up_crops_and_marks_unreached():
    grid = reach.Grid(40.0, -3.8, 0.002, 0.0025, 5, 6)
    best = np.full((2, 30), np.inf)
    best[0, 7], best[1, 7] = 61.0, 125.0  # row 1, col 1
    best[0, 15], best[1, 15] = 600.0, 3000.0  # row 2, col 3: its 90% time is beyond the limit
    out = reach.encode(grid, best, 45 * 60)
    g, a50 = reach.decode(out, 0)
    _, a90 = reach.decode(out, 1)
    assert (g["rows"], g["cols"]) == (2, 3) and g["lat0"] == pytest.approx(40.002)
    assert a50[0, 0] == 2 and a90[0, 0] == 3  # whole minutes, rounded up
    assert a50[1, 2] == 10 and a90[1, 2] == reach.UNREACHED
    assert out["cells"] == 2
    lat, lon = 40.0 + 1.5 * 0.002, -3.8 + 1.5 * 0.0025
    assert reach.minutes_at(out, lat, lon, 1) == 3
    assert reach.minutes_at(out, 39.0, -3.8) is None


def test_reach_endpoint(monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    calls = []

    def fake(lat, lon, depart, dists, max_minutes, confidence):
        calls.append((lat, lon, depart, max_minutes, confidence))
        return {"origin": {"lat": lat, "lon": lon}, "grid": None, "rasters": [], "cells": 0}

    monkeypatch.setattr(reach, "reach", fake)
    monkeypatch.setattr(server, "_distributions", lambda: Distributions.default())
    server._reach_cache.clear()
    client = TestClient(server.app)
    r = client.get("/api/reach", params={"lat": 40.41, "lon": -3.70, "depart": 1_793_000_045, "max": 30, "confidence": 0.95})
    assert r.status_code == 200 and r.json()["origin"]["lat"] == 40.41
    assert calls == [(40.41, -3.70, float(1_793_000_045 // 60 * 60), 30, 0.95)]  # departure to the minute
    client.get("/api/reach", params={"lat": 40.41, "lon": -3.70, "depart": 1_793_000_055, "max": 30, "confidence": 0.95})
    assert len(calls) == 1  # same minute: cached
    assert client.get("/api/reach").status_code == 400
    assert client.get("/api/reach", params={"station": "NOWHERE"}).status_code == 404
    plain = client.get("/api/reach", params={"lat": 40.41, "lon": -3.70, "depart": 1_793_000_055, "max": 30,
                                             "confidence": 0.95}, headers={"Accept-Encoding": "identity"})
    assert json.loads(plain.content)["cells"] == 0
