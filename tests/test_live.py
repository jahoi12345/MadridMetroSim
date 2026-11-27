import time
from datetime import datetime

import numpy as np
import pytest

from madridsim import config
from madridsim.logger import store
from madridsim.routing import live
from madridsim.routing.live import LiveData, LiveWait, live_waits, load_live
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.planner import LIVE_NOTE, LIVE_WINDOW_S, wants_live
from madridsim.routing.raptor import raptor, reconstruct
from madridsim.trains import Route

NOW = 8 * 3600 - 900  # a "now" on the toy model's clock (midnight of the service day is time 0)
H = 600  # headway: the expected wait is 300 s


def _stop(i, mode="metro"):
    return Stop(i, i, 40.0, -3.0, mode)


def _toy_model():
    """Metro line 1: A - B - C (2 min per hop, a train every 10 min); line 2: C - D - E, joined at C by a
    60 s interchange; EMT line 27 towards Castilla (100 - 101) and towards Embajadores (100 - 200)."""
    band = lambda off: [FreqBand(6 * 3600, 23 * 3600, H, off)]  # noqa: E731
    routes = [
        FreqRoute("metro:1:C", "metro", "1", "#f00", "#fff", "C", ["M:A|1", "M:B|1", "M:C|1"], band([0, 120, 240])),
        FreqRoute("metro:2:E", "metro", "2", "#00f", "#fff", "E", ["M:C|2", "M:D|2", "M:E|2"], band([0, 120, 240])),
        FreqRoute("emt:27:0", "emt", "27", "#0af", "#fff", "Plaza de Castilla", ["E:100", "E:101"], band([0, 300])),
        FreqRoute("emt:27:1", "emt", "27", "#0af", "#fff", "Embajadores", ["E:100", "E:200"], band([0, 300])),
    ]
    stops = {s: _stop(s, "emt" if s.startswith("E:") else "metro")
             for r in routes for s in r.stops}
    stops["E:101"].name, stops["E:200"].name = "Plaza de Castilla", "Embajadores"
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    return Model("2026-10-22", "weekday", stops, routes, by_stop, {"M:C|1": [("M:C|2", 60, "interchange", 0.0)]}, [])


def _topology():
    mk = lambda line, stations: Route(f"{line}:{stations[-1]}", line, "metro", stations[-1], False, stations,  # noqa: E731
                                      stations, [120.0 * k for k in range(len(stations))])
    return {r.id: r for r in (mk("1", ["A", "B", "C"]), mk("2", ["C", "D", "E"]))}


def _board(next_min=None, following_min=None, now=NOW, issued_ago=10, polled_ago=5, station="A", dest="C", line="1"):
    return {"line": line, "station_name": station, "destination": dest, "next_min": next_min,
            "following_min": following_min, "issued_at": now - issued_ago, "polled_at": now - polled_ago}


def _waits(boards=(), emt=(), now=NOW):
    return live_waits(_toy_model(), LiveData(now, list(boards), list(emt)), 0.0, routes=_topology())


# ---------- boards and estimates -> expected vehicles ----------

def test_metro_board_gives_the_train_time_and_projects_the_next_a_headway_later():
    (key, w), = _waits([_board(next_min=3, issued_ago=10)]).items()
    assert key == (0, "M:A|1")
    assert w.times == [NOW - 10 + 180, NOW - 10 + 180 + H] and w.projected and w.errs == [live.METRO_ERR_S]


def test_blank_proximo_means_siguiente_is_the_nearest_train():
    w = _waits([_board(next_min=None, following_min=4, issued_ago=0)])[(0, "M:A|1")]
    assert w.times[0] == NOW + 240 and len(w.errs) == 1
    w = _waits([_board(next_min=2, following_min=7, issued_ago=0)])[(0, "M:A|1")]
    assert w.times[:2] == [NOW + 120, NOW + 420] and len(w.errs) == 2


def test_stale_boards_are_ignored():
    assert _waits([_board(next_min=3, polled_ago=live.METRO_MAX_AGE_S + 5)]) == {}  # the logger stopped
    assert _waits([_board(next_min=3, polled_ago=live.METRO_MAX_AGE_S - 5)])
    assert _waits([_board(next_min=9, issued_ago=live.BOARD_MAX_ISSUE_AGE_S + 20)]) == {}  # frozen display
    assert _waits([_board(next_min=0, issued_ago=150)]) == {}  # a 0 held after the last train: expired


def test_boards_of_other_trains_and_unknown_stations_are_ignored():
    assert _waits([_board(next_min=3, station="Z")]) == {}
    assert _waits([_board(next_min=3, line="9")]) == {}
    assert _waits([_board(next_min=3, dest="A")]) == {}  # towards A, from A: no such direction
    assert _waits([_board(next_min=None, following_min=None)]) == {}


def test_no_projection_once_service_has_ended():
    late = 23 * 3600 - 300
    w = _waits([_board(next_min=2, now=late, issued_ago=0)], now=late)[(0, "M:A|1")]
    assert w.times == [late + 120] and not w.projected  # the next train would leave after the last band ends


def test_projection_carries_on_into_the_next_headway_band():
    m = _toy_model()
    m.routes[0].bands = [FreqBand(6 * 3600, 22 * 3600, H, [0, 120, 240]), FreqBand(22 * 3600, 23 * 3600, H, [0, 120, 240])]
    late = 22 * 3600 - 300  # the train shown is in the first band, the one after it in the second
    w = live_waits(m, LiveData(late, [_board(next_min=2, now=late, issued_ago=0)]), 0.0, routes=_topology())[(0, "M:A|1")]
    assert w.times == [late + 120, late + 120 + H] and w.projected


def _bus(dest="PLAZA DE CASTILLA", eta=200, line="27", stop="100", polled_ago=20):
    return {"stop_id": stop, "line": line, "destination": dest, "estimate_s": eta, "polled_at": NOW - polled_ago}


def test_bus_estimates_follow_the_stop_and_the_direction():
    waits = _waits(emt=[_bus(eta=200), _bus(eta=600), _bus("EMBAJADORES", eta=90)])
    assert waits[(2, "E:100")].times[:2] == [NOW - 20 + 200, NOW - 20 + 600]
    assert waits[(3, "E:100")].times[0] == NOW - 20 + 90  # two directions at this stop: told apart by destination
    assert _waits(emt=[_bus("SOMEWHERE ELSE")]) == {}  # matches neither direction


def test_bus_lines_match_exactly_and_no_estimate_is_dropped():
    assert _waits(emt=[_bus(line="027")]) == {}  # "001" and "1" are different lines in the EMT feed
    assert _waits(emt=[_bus(eta=999999)]) == {}
    assert _waits(emt=[_bus(stop="999")]) == {}  # not a stop of the model
    assert _waits(emt=[_bus(polled_ago=live.EMT_MAX_AGE_S + 5)]) == {}


def test_load_live_reads_the_latest_poll_of_each_stop(tmp_path):
    conn = store.connect(tmp_path / "t.sqlite")
    now = time.time()
    conn.execute("INSERT INTO metro_latest VALUES ('1','101','1','Sol','Valdecarros',3,NULL,?,?)", (now - 20, now - 10))
    conn.execute("INSERT INTO metro_latest VALUES ('1','102','1','Gone','Valdecarros',3,NULL,?,?)", (now - 900, now - 800))
    rows = [(1, now - 100, "77", "14", "A", "1", 300, 0, None, None),  # an older poll of the same stop
            (2, now - 30, "77", "14", "A", "1", 250, 0, None, None),
            (3, now - 400, "78", "27", "B", "2", 30, 0, None, None)]  # too old
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    data = load_live(conn, now)
    assert [b["station_name"] for b in data.boards] == ["Sol"]
    assert [(e["stop_id"], e["estimate_s"]) for e in data.emt] == [("77", 250)]
    assert load_live(store.connect(tmp_path / "empty.sqlite"), now).boards == []


# ---------- RAPTOR ----------

def _first_ride(m, live_waits_, ready=NOW, to="M:C|1"):
    labels, by_round, _ = raptor(m, {"M:A|1": ready}, {to: 0}, live=live_waits_)
    chain = reconstruct(m, labels, 1, to)
    return by_round[0], chain[1][1]


def test_live_train_sooner_than_half_the_headway():
    m = _toy_model()
    arrive, ride = _first_ride(m, {(0, "M:A|1"): LiveWait([NOW + 60, NOW + 60 + H], [60.0], True, H, "metro")})
    assert arrive == NOW + 60 + 240 and ride.wait == 60 and ride.live  # not NOW + 300 + 240
    arrive, ride = _first_ride(m, None)
    assert arrive == NOW + 300 + 240 and ride.wait == 300 and not ride.live


def test_a_train_that_has_gone_means_taking_the_following_one():
    m = _toy_model()
    w = LiveWait([NOW + 30, NOW + 420], [60.0, 60.0], False, H, "metro")
    assert _first_ride(m, {(0, "M:A|1"): w}, ready=NOW + 60)[1].wait == 360  # the 2nd of two listed trains
    # One train listed: the next is projected a headway after it.
    w = LiveWait([NOW + 30, NOW + 30 + H], [60.0], True, H, "metro")
    arrive, ride = _first_ride(m, {(0, "M:A|1"): w}, ready=NOW + 60)
    assert ride.wait == 570 and ride.live and arrive == NOW + 60 + 570 + 240


def test_after_every_listed_vehicle_the_expected_wait_applies_again():
    m = _toy_model()
    w = LiveWait([NOW + 30, NOW + 30 + H], [60.0], True, H, "metro")
    arrive, ride = _first_ride(m, {(0, "M:A|1"): w}, ready=NOW + 30 + H + 1)
    assert ride.wait == 300 and not ride.live and arrive == NOW + 30 + H + 1 + 300 + 240


def test_only_the_first_ride_is_live():
    m = _toy_model()
    live_ = {(0, "M:A|1"): LiveWait([NOW + 60, NOW + 60 + H], [60.0], True, H, "metro"),
             (1, "M:C|2"): LiveWait([NOW + 370, NOW + 370 + H], [60.0], True, H, "metro")}  # a train at the change
    labels, by_round, _ = raptor(m, {"M:A|1": NOW}, {"M:E|2": 0}, live=live_)
    chain = reconstruct(m, labels, 2, "M:E|2")
    first, second = chain[1][1], chain[-1][1]
    assert first.live and first.wait == 60
    assert not second.live and second.wait == 300  # reached C|2 at NOW + 60 + 240 + 60: half a headway, not the live train
    assert by_round[1] == NOW + 60 + 240 + 60 + 300 + 240


def test_live_boarding_at_one_stop_does_not_change_other_routes():
    m = _toy_model()
    live_ = {(2, "E:100"): LiveWait([NOW + 10], [60.0], False, H, "emt")}
    assert raptor(m, {"M:A|1": NOW}, {"M:C|1": 0}, live=live_)[1] == raptor(m, {"M:A|1": NOW}, {"M:C|1": 0})[1]


# ---------- Monte Carlo ----------

def _live_leg(w):
    return {"type": "ride", "kind": "frequency", "mode": "metro", "line": "1", "headway": H, "ride_seconds": 0, "_live": w}


def test_a_displayed_train_keeps_about_a_minute_of_uncertainty():
    d = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0})
    s = simulate([_live_leg(LiveWait([120.0, 120.0 + H], [60.0], True, H, "metro"))], 0, d, runs=20000)
    assert abs(s["mean"] * 60 - 120) < 3  # the train shown 2 min away
    assert 1.1 < s["p10"] < 1.4 and 2.6 < s["p90"] < 2.9  # +-1 min, not exact and not the length-biased spread
    plain = simulate([_live_leg(None)], 0, d, runs=20000)
    assert abs(plain["mean"] * 60 - 300) < 10


def test_a_train_that_has_gone_in_the_simulation_means_waiting_for_the_next():
    d = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0})
    s = simulate([_live_leg(LiveWait([-30.0, -30.0 + H], [0.0], True, H, "metro"))], 0, d, runs=20000)
    assert abs(s["mean"] * 60 - (H - 30)) < 10  # missed it by 30 s: about a headway, not H/2


def test_walking_speed_decides_whether_the_train_is_caught():
    legs = [{"type": "walk", "metres": 130, "seconds": 100}, _live_leg(LiveWait([100.0, 100.0 + H], [0.0], True, H, "metro"))]
    d = Distributions(walk_speed_mean=1.3, walk_speed_sd=0.3, gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0})
    s = simulate(legs, 0, d, runs=5000, arrive_by=500)
    assert 0.3 < s["on_time"] < 0.7  # fast walkers make the train, slow ones take the next


def test_vehicles_past_every_listed_one_fall_back_to_the_random_wait():
    d = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0})
    gone = LiveWait([-5000.0, -5000.0 + H], [0.0], True, H, "metro")  # everything listed left long ago
    s = simulate([_live_leg(gone)], 0, d, runs=20000)
    assert abs(s["mean"] * 60 - 300) < 10


# ---------- later boardings: trains seen upstream, bus estimates further ahead ----------

LINE3 = ["P", "Q", "R", "S", "T"]  # a train every 10 min, 2 min per hop


def _line3(breaks=()):
    """Metro line 3 P - Q - R - S - T (model and topology), for projecting trains seen upstream."""
    route = FreqRoute("metro:3:T", "metro", "3", "#0f0", "#fff", "T", [f"M:{s}|3" for s in LINE3],
                      [FreqBand(6 * 3600, 23 * 3600, H, [120.0 * k for k in range(len(LINE3))])])
    by_stop = {s: [(0, pos)] for pos, s in enumerate(route.stops)}
    model = Model("2026-10-22", "weekday", {s: _stop(s) for s in route.stops}, [route], by_stop, {}, [])
    topo = Route("3:T", "3", "metro", "T", False, LINE3, LINE3, [120.0 * k for k in range(len(LINE3))],
                 section_breaks=list(breaks))
    return model, {topo.id: topo}


def _later(boards=(), emt=(), now=NOW, model=None, breaks=()):
    m, topo = _line3(breaks) if model is None else (model, _topology())
    return live.later_waits(m, LiveData(now, list(boards), list(emt)), 0.0, routes=topo)


def _b3(station, minutes, **k):
    return _board(next_min=minutes, station=station, dest="T", line="3", issued_ago=0, polled_ago=0, **k)


def _lead_err(at):
    return live.METRO_LAPLACE_S + live.METRO_LAPLACE_PER_S * (at - NOW)


def test_a_train_upstream_is_projected_to_the_transfer_station():
    w = _later([_b3("R", 2)])[(0, "M:S|3")]  # R shows a train 2 min away; S, a hop on, has no board
    at = NOW + 120 + 120 * live.RUN_SCALE
    assert w.times[0] == pytest.approx(at) and w.laplace and w.corr == live.METRO_ERR_CORR
    assert w.errs == [pytest.approx(_lead_err(at))]  # less certain the further ahead
    assert w.errs[0] > _later([_b3("R", 2)])[(0, "M:R|3")].errs[0]
    assert w.projected and w.times[1] == pytest.approx(at + H)  # then one a headway later
    assert (0, "M:P|3") not in _later([_b3("R", 2)])  # nothing is seen upstream of P


def test_boards_upstream_list_every_train_and_each_train_once():
    # S shows the train between R and S; R the one between Q and R; Q's train is R's train seen earlier.
    boards = [_b3("S", 1), _b3("R", 3), _b3("Q", 1)]
    w = _later(boards)[(0, "M:S|3")]
    first, second = NOW + 60, NOW + 180 + 120 * live.RUN_SCALE
    assert w.times[:2] == [pytest.approx(first), pytest.approx(second)] and len(w.errs) == 2
    boards.append(_b3("P", 2))  # one more train, further back
    assert len(_later(boards)[(0, "M:S|3")].errs) == 3


def test_projection_stops_at_a_feed_hole_and_at_a_section_break():
    assert (0, "M:T|3") not in _later([_b3("S", 1)])  # never a boarding at the terminus
    w = _later([_b3("P", 1)])  # no board at Q: one station's hole is looked past
    assert w[(0, "M:Q|3")].times[0] == pytest.approx(NOW + 60 + 120 * live.RUN_SCALE)
    assert (0, "M:R|3") not in w  # nor at Q and R: two in a row, a train could pass unseen there
    two = [_b3("R", 1), _b3("Q", 3)]
    assert len(_later(two)[(0, "M:S|3")].errs) == 2
    assert len(_later(two, breaks=[2])[(0, "M:S|3")].errs) == 1  # trains change at R: Q's train ends there


def test_trains_further_ahead_than_the_lead_limit_are_not_used():
    assert len(_later([_b3("S", 1), _b3("Q", 5)])[(0, "M:S|3")].errs) == 2  # Q's train reaches S in about 9 min
    assert len(_later([_b3("S", 1), _b3("Q", 7)])[(0, "M:S|3")].errs) == 1  # about 11 min: beyond METRO_MAX_LEAD_S


def test_stale_boards_upstream_are_ignored():
    assert _later([_b3("Q", 2)])
    assert _later([_board(next_min=2, station="Q", dest="T", line="3", polled_ago=live.METRO_MAX_AGE_S + 5)]) == {}
    assert _later([_board(next_min=9, station="Q", dest="T", line="3", issued_ago=live.BOARD_MAX_ISSUE_AGE_S + 20)]) == {}


def test_blank_proximo_upstream_is_the_nearest_train():
    w = _later([_board(next_min=None, following_min=2, station="Q", dest="T", line="3", issued_ago=0, polled_ago=0)])
    assert w[(0, "M:R|3")].times[0] == pytest.approx(NOW + 120 + 120 * live.RUN_SCALE)


def test_bus_estimates_further_ahead_for_a_later_boarding():
    m = _toy_model()
    w = _later(emt=[_bus(eta=1500), _bus(eta=400)], model=m)[(2, "E:100")]
    assert w.times[:2] == [NOW - 20 + 400, NOW - 20 + 1500] and w.laplace
    assert w.errs == [pytest.approx(live.EMT_LAPLACE_S + live.EMT_LAPLACE_PER_S * e) for e in (400, 1500)]
    assert (2, "E:100") not in _later(emt=[_bus(eta=live.EMT_MAX_LEAD_S + 100)], model=m)
    assert _later(emt=[_bus(line="027")], model=m) == {}  # exact line names, as for a first boarding
    assert _later(emt=[_bus(polled_ago=live.EMT_MAX_AGE_S + 5)], model=m) == {}


def _ride(w=None, ride_s=0.0):
    return {"type": "ride", "kind": "frequency", "mode": "metro", "line": "3", "headway": H, "ride_seconds": ride_s, "_live": w}


def test_each_run_boards_the_projected_train_it_reaches_in_time():
    # Ride 1 takes 0-10 min of waiting (no live data); then a transfer to S, where a train is projected at
    # NOW + 800. Runs that get there in time board it; the others the next one, a headway on.
    d = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0}, fixed_sd=0.0)
    w = LiveWait([800.0, 800.0 + H], [0.0], True, H, "metro", True, live.METRO_ERR_CORR)
    legs = [_ride(None), {"type": "transfer", "kind": "interchange", "seconds": 300}, _ride(w)]
    s = simulate(legs, 0, d, runs=20000)
    # Arrival at S is 300 + U(0, 600) (gap cv 0.05): before 800 in 5/6 of runs, then the train at 800 or 800 + H.
    assert w.used == pytest.approx(5 / 6, abs=0.02)
    assert abs(s["p50"] * 60 - 800) < 15 and abs(s["p90"] * 60 - (800 + H)) < 25
    assert w.used_wait == pytest.approx(800 - 300 - 250, abs=20)  # median wait of the runs that caught it


def test_after_the_live_horizon_a_later_boarding_keeps_the_expected_wait():
    d = Distributions(gap_cv={"metro": 0.05}, ride_sd={"metro": 0.0}, fixed_sd=0.0)
    w = LiveWait([100.0, 100.0 + H], [30.0], True, H, "metro", True, live.METRO_ERR_CORR)
    legs = [{"type": "transfer", "kind": "interchange", "seconds": 3000}, _ride(w)]
    s = simulate(legs, 0, d, runs=20000)
    assert w.used == 0 and abs(s["mean"] * 60 - 3000 - H / 2) < 10  # long after the last train seen


def test_shared_errors_keep_the_trains_spaced():
    # Trains every 300 s, each known only to +-300 s (Laplace scale). Shifted together the spacing holds and a
    # passenger at a random time waits half a gap; drawn apart they bunch and leave long gaps.
    def mean_wait(corr):
        w = LiveWait([300.0 * k for k in range(12)], [300.0] * 12, False, 300, "metro", True, corr)
        rng = np.random.default_rng(1)
        t = rng.uniform(1000, 2000, 20000)
        return w.sample_wait(rng, t, np.zeros(len(t)), 10.0).mean()

    assert abs(mean_wait(1.0) - 150) < 8
    assert mean_wait(0.0) > 220 and mean_wait(1.0) < mean_wait(live.METRO_ERR_CORR) < mean_wait(0.0)


def test_finish_marks_later_rides_that_used_live_data():
    from madridsim.routing.planner import LATER_LIVE_MIN_SHARE, _finish

    caught = LiveWait([800.0, 800.0 + H], [0.0], True, H, "metro", True, live.METRO_ERR_CORR)
    missed = LiveWait([10.0, 10.0 + H], [0.0], True, H, "metro", True, live.METRO_ERR_CORR)
    for w, flagged in ((caught, True), (missed, False)):
        legs = [{"type": "walk", "metres": 390, "seconds": 300, "depart": 0, "arrive": 300}, {**_ride(w), "depart": 300},
                {"type": "walk", "metres": 0, "seconds": 0, "depart": 900, "arrive": 900}]
        it = _finish({"legs": legs}, 0, Distributions(), 2000, None)
        ride = it["legs"][1]
        assert "_live" not in ride and ride.get("live", False) is flagged
        assert (ride.get("live_share", 0) >= LATER_LIVE_MIN_SHARE) is flagged
        assert ("live_wait" in ride) is flagged


# ---------- the policy ----------

def test_live_is_only_for_leaving_now():
    now = 1_000_000.0
    assert wants_live(now, now)
    assert wants_live(now + LIVE_WINDOW_S - 1, now) and wants_live(now - 60, now)
    assert not wants_live(now + LIVE_WINDOW_S + 1, now)  # depart later
    assert not wants_live(now, now, arrive_by=now + 3600)  # arrive-by
    assert wants_live(now + 3 * 3600, now, use_live=True)  # asked for
    assert not wants_live(now, now, use_live=False)


# ---------- whole plans ----------

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
SOL, CASTILLA = (40.4169, -3.7035), (40.4667, -3.6893)


def _sol_board(now, minutes):
    """A synthetic Line 1 display at Sol towards Pinar de Chamartín (the direction of Plaza de Castilla)."""
    from madridsim.trains import load_routes

    r = next(r for r in load_routes().values() if r.line == "1" and "SOL" in r.stations and "PLAZA DE CASTILLA" in r.stations
             and r.stations.index("SOL") < r.stations.index("PLAZA DE CASTILLA"))
    return {"line": "1", "station_name": "SOL", "destination": r.stations[-1], "next_min": minutes,
            "following_min": None, "issued_at": now, "polled_at": now}


def _metro_1(result):
    return next((it for it in result["itineraries"] if it["summary"] == "Metro 1"), None)


@needs_gtfs
def test_leave_now_plan_boards_the_displayed_train():
    from madridsim.routing.planner import plan

    now = datetime(2026, 10, 22, 8, 30).timestamp()
    base = plan(*SOL, *CASTILLA, now, runs=300)
    data = LiveData(now, [_sol_board(now, 2)])
    liv = plan(*SOL, *CASTILLA, now, runs=300, live=data)
    a, b = _metro_1(base), _metro_1(liv)
    ride = next(l for l in b["legs"] if l["type"] == "ride")
    assert ride["live"] and "_live" not in ride and ride["from"] == "Sol"
    assert not any(l.get("live") for l in a["legs"])
    # Same response shape: only the leg's live fields (and an assumptions note) differ in keys.
    assert set(b) == set(a) and set(ride) - {"live", "live_share", "live_wait"} == set(next(l for l in a["legs"] if l["type"] == "ride"))
    assert liv["assumptions"][-1] == LIVE_NOTE and base["assumptions"] == liv["assumptions"][:-1]
    # The display (issued now, 2 min) puts the train at now + 2 min: boarded if the passenger is on the platform
    # by then, else the one a headway later. Either way the wait is that vehicle's, not half a headway.
    base_ride = next(l for l in a["legs"] if l["type"] == "ride")
    assert ride["depart"] in (now + 120, now + 120 + ride["headway"])
    assert ride["wait"] == round(ride["depart"] - ride["ready"]) and base_ride["wait"] == round(base_ride["headway"] / 2)


@needs_gtfs
def test_plans_that_are_not_for_now_do_not_change():
    from madridsim.routing.planner import plan

    now = datetime(2026, 10, 22, 8, 30).timestamp()
    data = LiveData(now, [_sol_board(now, 1)])
    expect = plan(*SOL, *CASTILLA, now, runs=300)
    # Departing later, a deadline, or live switched off: identical to a plan made without live data.
    assert plan(*SOL, *CASTILLA, now + 2 * 3600, runs=300, live=data) == plan(*SOL, *CASTILLA, now + 2 * 3600, runs=300)
    assert plan(*SOL, *CASTILLA, now, arrive_by=now + 3600, runs=300, live=data) == \
        plan(*SOL, *CASTILLA, now, arrive_by=now + 3600, runs=300)
    assert plan(*SOL, *CASTILLA, now, runs=300, live=data, use_live=False) == expect
    # Leaving now with nothing to go on: the same plan, but each first ride says why it isn't live
    # (feed_down; no_feed on the Cercanías options).
    empty = plan(*SOL, *CASTILLA, now, runs=300, live=LiveData(now))
    assert _reasons(empty) == {"feed_down", "no_feed"} and _without_reasons(empty) == expect
    stale = LiveData(now + 3600, [_sol_board(now, 1)])  # a board from an hour ago
    old = plan(*SOL, *CASTILLA, now + 3600, runs=300, live=stale)
    assert _reasons(old) == {"feed_down", "no_feed"} and _without_reasons(old) == plan(*SOL, *CASTILLA, now + 3600, runs=300)


def _first_rides(result):
    return [next(l for l in it["legs"] if l["type"] == "ride") for it in result["itineraries"] if it["summary"] != "Walk"]


def _reasons(result):
    return {r.get("live_reason") for r in _first_rides(result)}


def _without_reasons(result):
    for it in result["itineraries"]:
        for leg in it["legs"]:
            leg.pop("live_reason", None)
    return result


@needs_gtfs
def test_first_ride_says_why_it_is_not_live():
    from madridsim.routing.planner import plan

    now = datetime(2026, 10, 22, 8, 30).timestamp()
    # A fresh board elsewhere (Line 1 at Sol, the wrong way for this trip's other first rides) and no EMT data.
    board = _sol_board(now, 1)
    res = plan(*SOL, *CASTILLA, now, runs=300, live=LiveData(now, [board]))
    for ride in _first_rides(res):
        if ride.get("live"):
            assert "live_reason" not in ride and ride["line"] == "1" and ride["from"] == "Sol"
        elif ride["kind"] == "timetable" or ride["mode"] not in ("metro", "emt"):
            assert ride["live_reason"] == "no_feed"
        elif ride["mode"] == "emt":
            assert ride["live_reason"] == "feed_down"  # no EMT estimates at all
        else:
            assert ride["live_reason"] in ("no_reading", "after_listed")
    # Later rides never carry a reason, and live legs report the median wait over every run.
    for it in res["itineraries"]:
        rides = [l for l in it["legs"] if l["type"] == "ride"]
        assert all("live_reason" not in l for l in rides[1:])
        assert all("live_wait" in l for l in rides if l.get("live"))


# ---------- Line 6: a loop whose platforms are its two directions ----------

needs_layers = pytest.mark.skipif(not (config.LAYERS_DIR / "metro_tramos.geojson").exists(), reason="needs CRTM layers")


def _line6():
    """Model and topology for both directions of Line 6 (real stations and running times), laid out as
    routing.model builds a loop: two laps, so a ride can carry on past Laguna."""
    from madridsim.trains import load_routes

    topo = {rid: load_routes()[rid] for rid in ("6:6-1", "6:6-2")}
    routes = []
    for r in topo.values():
        ids = [f"M:{k}|6" for k in r.stations]
        ids, offsets = ids + ids[1:], list(r.cum_s) + [r.total_s + o for o in r.cum_s[1:]]
        routes.append(FreqRoute(f"metro:{r.id}", "metro", "6", "#999", "#fff", r.destination, ids,
                                [FreqBand(6 * 3600, 23 * 3600, H, offsets)]))
    by_stop = {}
    for ri, route in enumerate(routes):
        for pos, sid in enumerate(route.stops):
            by_stop.setdefault(sid, []).append((ri, pos))
    model = Model("2026-10-22", "weekday", {sid: _stop(sid) for sid in by_stop}, routes, by_stop, {}, [])
    return model, topo


def _b6(station, platform, dest, minutes):
    """A Line 6 display as the feed spells it: platform 1 runs Laguna > Carpetana > Oporto .. (6-1), "Lucero"
    except at Lucero; platform 2 the other way round (6-2), "Laguna" except at Laguna."""
    return {**_board(next_min=minutes, station=station, dest=dest, line="6", issued_ago=0, polled_ago=0), "platform": platform}


@needs_layers
def test_line6_first_ride_waits_for_the_train_of_its_direction():
    model, topo = _line6()
    one, two = (next(i for i, r in enumerate(model.routes) if r.id == f"metro:6:{s}") for s in ("6-1", "6-2"))
    boards = [_b6("Oporto", "1", "Lucero", 2), _b6("Oporto", "2", "Laguna", 7),
              _b6("Lucero", "1", "Laguna", 3), _b6("Lucero", "2", "Laguna", 8)]  # both of Lucero's show "Laguna"
    w = live_waits(model, LiveData(NOW, boards), 0.0, routes=topo)
    assert w[(one, "M:OPORTO|6")].times[0] == NOW + 120 and w[(two, "M:OPORTO|6")].times[0] == NOW + 420
    assert w[(one, "M:LUCERO|6")].times[0] == NOW + 180 and w[(two, "M:LUCERO|6")].times[0] == NOW + 480


@needs_layers
def test_line6_later_rides_project_trains_on_round_the_loop():
    model, topo = _line6()
    one, two = (next(i for i, r in enumerate(model.routes) if r.id == f"metro:6:{s}") for s in ("6-1", "6-2"))
    r1 = topo["6:6-1"]
    k = r1.stations.index("OPORTO")
    run = r1.cum_s[k + 1] - r1.cum_s[k]
    w = live.later_waits(model, LiveData(NOW, [_b6("Oporto", "1", "Lucero", 2)]), 0.0, routes=topo)
    assert w[(one, "M:OPANEL|6")].times[0] == pytest.approx(NOW + 120 + run * live.RUN_SCALE)  # the next station of 6-1
    assert (two, "M:OPANEL|6") not in w and (two, "M:CARPETANA|6") not in w  # the other direction saw nothing
    # Lucero's platform 1 train runs on to Laguna and Carpetana, across the loop's start.
    w = live.later_waits(model, LiveData(NOW, [_b6("Lucero", "1", "Laguna", 1), _b6("Laguna", "1", "Lucero", 3)]), 0.0, routes=topo)
    assert w[(one, "M:CARPETANA|6")].times[0] > w[(one, "M:LAGUNA|6")].times[0] > NOW + 60
    assert not any(ri == two for ri, _ in w)



# ---------- the endpoint ----------

def test_plan_endpoint_uses_live_data_only_when_leaving_now(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    conn = store.connect(config.DB_PATH)
    now = time.time()
    conn.execute("INSERT INTO metro_latest VALUES ('1','101','1','Sol','Valdecarros',3,NULL,?,?)", (now - 5, now - 2))
    conn.commit()
    seen = []
    monkeypatch.setattr(server, "plan", lambda *a, live=None, use_live=None, **k: seen.append((live, use_live)) or
                        {"itineraries": [], "depart": a[4]})
    monkeypatch.setattr(server, "_distributions", Distributions.default)
    client, ll = TestClient(server.app), "from_lat=40.41&from_lon=-3.70&to_lat=40.46&to_lon=-3.69"

    def snapshot(query):
        seen.clear()
        assert client.get(f"/api/plan?{ll}{query}").status_code == 200
        return {bool(s[0] and s[0].boards) for s in seen}, {s[1] for s in seen}

    assert snapshot("") == ({True}, {None})  # leave now: the plan asks wants_live and gets the boards
    assert snapshot(f"&depart={now + 10 * 60}") == ({False}, {None})  # later: nothing loaded
    assert snapshot(f"&arrive_by={now + 3600}") == ({False}, {None})  # arrive-by (both passes)
    assert snapshot("&live=false") == ({False}, {False})
    assert snapshot(f"&depart={now + 3600}&live=true") == ({True}, {True})
