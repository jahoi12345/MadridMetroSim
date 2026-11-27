from datetime import datetime

import numpy as np
import pytest

from madridsim import config
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop, TripRoute
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.raptor import raptor, reconstruct


def _stop(i):
    return Stop(i, i, 40.0, -3.0, "metro")


def _toy_model():
    """A--B--C on a frequency line (every 10 min, 2 min per hop); C--D on a timetabled line; B->X walk."""
    stops = {s: _stop(s) for s in "ABCDX"}
    freq = FreqRoute("f", "metro", "1", "#f00", "#fff", "C", ["A", "B", "C"],
                     [FreqBand(6 * 3600, 23 * 3600, 600, [0, 120, 240])])
    trips = TripRoute("t", "cercanias", "C1", "#00f", "#fff", "D", ["C", "D"],
                      [("early", [8 * 3600, 8 * 3600 + 300], [8 * 3600, 8 * 3600 + 300]),
                       ("late", [8 * 3600 + 1200, 8 * 3600 + 1500], [8 * 3600 + 1200, 8 * 3600 + 1500])])
    routes = [freq, trips]
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    return Model("2026-10-22", "weekday", stops, routes, by_stop, {"B": [("X", 60, "walk", 70.0)]}, [])


def test_frequency_route_uses_expected_wait():
    m = _toy_model()
    t0 = 8 * 3600 - 900
    labels, by_round, stops = raptor(m, {"A": t0}, {"C": 0})
    assert by_round[0] == t0 + 300 + 240  # half the 10-min headway, then two hops
    chain = reconstruct(m, labels, 1, "C")
    assert [s for s, _ in chain] == ["A", "C"] and chain[1][1].wait == 300


def test_timetabled_transfer_and_footpath():
    m = _toy_model()
    t0 = 8 * 3600 - 900
    labels, by_round, stops = raptor(m, {"A": t0}, {"D": 0})
    # Round 1 also reaches X by the walk from B; round 2 reaches D on the 08:00 train (C reached 07:54).
    chain = reconstruct(m, labels, 2, "D")
    assert chain[-1][1].vehicle == 0 and chain[-1][1].time == 8 * 3600 + 300
    assert labels[1]["X"].kind == "walk"


def test_journey_ends_where_the_last_ride_does():
    """The walk to the destination starts at the stop you get off at, never after a transfer walk to
    another stop (that walk is already measured on the street network from the stop itself)."""
    m = _toy_model()
    t0 = 8 * 3600 - 900
    _, by_round, ends = raptor(m, {"A": t0}, {"X": 0})
    assert all(e is None for e in ends)  # X is only reachable by the B->X transfer walk
    _, by_round, ends = raptor(m, {"A": t0}, {"X": 0, "B": 100})
    assert ends[0][0] == "B" and by_round[0] == t0 + 300 + 120 + 100


def test_excluded_routes_are_not_used():
    m = _toy_model()
    _, by_round, _ = raptor(m, {"A": 7 * 3600}, {"C": 0}, exclude=frozenset({0}))
    assert all(np.isinf(x) for x in by_round)


def test_wait_for_irregular_service_is_longer_than_half_headway():
    legs = [{"type": "ride", "kind": "frequency", "mode": "metro", "line": "1", "headway": 600, "ride_seconds": 0}]
    regular = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0})
    irregular = Distributions(gap_cv={"metro": 0.8}, ride_sd={"metro": 0.0})
    a = simulate(legs, 0, regular, runs=20000)["mean"] * 60
    b = simulate(legs, 0, irregular, runs=20000)["mean"] * 60
    assert abs(a - 300) < 10  # H/2
    assert abs(b - 600 * (1 + 0.8 ** 2) / 2) < 25  # H(1 + CV^2)/2: bunched trains mean longer waits


def test_missing_a_train_means_taking_the_next():
    legs = [{"type": "walk", "metres": 130, "seconds": 100},
            {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C1",
             "departures": [(100.0, 400.0), (700.0, 1000.0)]}]
    d = Distributions(walk_speed_mean=1.3, walk_speed_sd=0.3, ride_sd={"cercanias": 0.0},
                      late={"cercanias": (1.0, 0.0)})
    s = simulate(legs, 0, d, runs=5000, arrive_by=500)
    # Faster walkers make the 100 s train, slower ones wait for the 700 s one.
    assert 0.3 < s["on_time"] < 0.7 and s["p90"] == pytest.approx(1000 / 60, abs=0.1)


@pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
def test_plan_sol_to_plaza_de_castilla():
    from madridsim.routing.planner import plan

    depart = datetime(2026, 10, 22, 8, 30).timestamp()
    r = plan(40.4169, -3.7035, 40.4667, -3.6893, depart, runs=300)
    its = r["itineraries"]
    assert its and min(it["planned"]["minutes"] for it in its) < 35
    assert any("Metro 1" in it["summary"] for it in its)


@pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
def test_raptor_matches_independent_search():
    import math
    import random

    from madridsim.routing.model import get_model
    from madridsim.routing.planner import _access, _egress, _walk_options, service_time
    from madridsim.routing.reference import earliest_arrival

    rng = random.Random(11)
    for _ in range(6):
        o = (rng.uniform(40.39, 40.47), rng.uniform(-3.73, -3.66))
        d = (rng.uniform(40.39, 40.47), rng.uniform(-3.73, -3.66))
        midnight, t0 = service_time(datetime(2026, 10, 22, rng.randint(8, 20), rng.randint(0, 59)).timestamp())
        m = get_model(midnight.date())
        acc = _access(m, _walk_options(m, *o), t0)
        src, eg = {s: t0 + v[0] for s, v in acc.items()}, _egress(m, _walk_options(m, *d, reverse=True))
        _, by_round, _ = raptor(m, src, eg)
        ref, _ = earliest_arrival(m, src, eg)
        assert abs(min(by_round, default=math.inf) - ref) < 1


def test_exit_hours_read_the_twelve_hour_closing_times():
    from madridsim.gtfs.network import exit_hours

    h = lambda hh, mm=0: hh * 3600 + mm * 60  # noqa: E731
    assert exit_hours("06:00", "01:30") == (h(6), h(25, 30))  # after midnight, on the service day's clock
    assert exit_hours("06:00", "12:30") == (h(6), h(24, 30))  # "12:30" is 00:30 (the Renfe side shuts)
    assert exit_hours("06:00", "12:00") == (h(6), h(24))
    assert exit_hours("06:00", "10:00") == (h(6), h(22))
    assert exit_hours(None, None) is None


def test_a_way_out_that_closes_is_not_used_after_it_closes():
    m = _toy_model()
    t0 = 8 * 3600 - 900
    c_arrives = t0 + 300 + 240  # see test_frequency_route_uses_expected_wait
    open_until = lambda close: (lambda t: 0 if t < close else None)  # noqa: E731
    _, by_round, ends = raptor(m, {"A": t0}, {"C": open_until(c_arrives + 1), "B": 600})
    assert ends[0][0] == "C"
    _, by_round, ends = raptor(m, {"A": t0}, {"C": open_until(c_arrives - 1), "B": 600})
    assert ends[0][0] == "B"


def test_way_out_skips_an_exit_closed_when_you_reach_it():
    from types import SimpleNamespace

    from madridsim.routing.model import Stop
    from madridsim.routing.planner import _way_out

    stop = Stop("M:X|1", "X", 0, 0, "metro", "1", "X", [(0, 0, "via Renfe"), (0, 0, "street")],
                [(6 * 3600, 24 * 3600 + 1800), None])
    m = SimpleNamespace(stops={stop.id: stop})
    # (seconds, metres, path, via, on_network, access index, walk seconds): 90 s platform to street each
    opts = [(190, 130, [], "via Renfe", True, 0, 100), (290, 260, [], "street", True, 1, 200)]
    assert _way_out(m, stop.id, opts, 20 * 3600)[3] == "via Renfe"
    assert _way_out(m, stop.id, opts, 24 * 3600 + 1750)[3] == "street"  # reaches the exit at 00:31
    # The Metro's own closing time (01:30) stops people coming in, not the last trains' passengers getting out.
    late = Stop("M:Y|1", "Y", 0, 0, "metro", "1", "Y", [(0, 0, "street")], [(6 * 3600, 25 * 3600 + 1800)])
    assert late.open_at(0, 26 * 3600, leaving=True) and not late.open_at(0, 26 * 3600)


@pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
def test_closed_exits_are_not_used_at_night():
    """Leaving Mendez Alvaro towards its Pedro Bosch exit, through the Renfe station, which closes at 00:30 while
    the Metro runs to 01:30: the walk out uses an exit that is open when you reach it. (Atocha's "RENFE" exits
    were the example until 11 Nov 2026, when they became internal: network.INTERNAL_BY_STATION.)"""
    import math

    from madridsim.gtfs.network import load_exits, load_network
    from madridsim.routing.model import get_model
    from madridsim.routing.planner import plan, service_time

    net = load_network()
    key, name = "MENDEZ ALVARO", "Pedro Bosch"
    e = next(x for x in load_exits()[0] if x["station_key"] == key and x["name"] == name)
    assert e["closes"] == "12:30"  # 00:30
    st = net.stations[key]
    dy, dx = (e["lat"] - st.lat) * 111_320, (e["lon"] - st.lon) * 111_320 * math.cos(math.radians(st.lat))
    n = math.hypot(dx, dy)
    dest = (e["lat"] + 60 * dy / n / 111_320, e["lon"] + 60 * dx / n / (111_320 * math.cos(math.radians(st.lat))))
    night = datetime(2026, 10, 23, 0, 50).timestamp()
    midnight, _ = service_time(night)
    m = get_model(midnight.date())
    checked = 0
    for it in plan(40.4669, -3.6890, *dest, night, runs=100)["itineraries"]:
        last, ride = it["legs"][-1], [l for l in it["legs"] if l["type"] == "ride"]
        if not ride or last["from"] != st.name:
            continue
        stop = m.stops[ride[-1]["to_stop"]]
        i = next(k for k, a in enumerate(stop.access) if (a[0], a[1]) == tuple(last["path"][0]))
        reached = last["depart"] - midnight.timestamp() + last["entry_s"]
        assert stop.open_at(i, reached, leaving=True), (stop.access[i][2], reached / 3600)
        assert stop.access[i][2] != name
        checked += 1
    assert checked


def test_transfer_walk_skips_options_through_closed_exits():
    from madridsim.routing.model import TransferWalk

    h = 3600
    # (seconds, metres, exit, entrance, reach exit after, reach entrance after, exit hours, entrance hours)
    via_renfe = (200, 100, 0, 0, 60, 137, (6 * h, 24 * h + 1800), None)  # through an exit shut at 00:30
    via_street = (320, 230, 1, 0, 80, 257, (6 * h, 25 * h + 1800), None)
    tw = TransferWalk([via_renfe, via_street])
    assert tw.best(20 * h) is via_renfe
    assert tw.best(24 * h + 1780) is via_street  # reaches the Renfe exit at 00:31
    assert TransferWalk([via_renfe]).best(25 * h) is None


@pytest.mark.skipif(not (config.GTFS_DIR / "cercanias" / "stops.txt").exists(), reason="needs downloaded GTFS")
def test_walk_between_stops_is_on_streets():
    from madridsim.routing import walk
    from madridsim.routing.model import TransferWalk, get_model

    m = get_model(datetime(2026, 10, 22).date())
    # Delicias: a Cercanias stop no walking graph draws (Nuevos Ministerios' now changes inside the station).
    metro = "M:DELICIAS|3"
    cer = next(s.id for s in m.stops.values() if s.mode == "cercanias" and s.name == "Delicias")
    tw = next(sec for other, sec, kind, _ in m.footpaths[metro] if other == cer and kind == "walk")
    assert isinstance(tw, TransferWalk)
    o = tw.best(12 * 3600)
    p, q = m.stops[metro].access[o[2]], m.stops[cer].access[o[3]]
    w = walk.walks_from(p[0], p[1], [("x", q[0], q[1])], 420)["x"]
    assert abs(w[0] - o[1]) < 1 and w[0] >= walk._metres(p[0], p[1], q[0], q[1]) - 1
