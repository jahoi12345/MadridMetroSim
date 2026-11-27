"""Backtest: as-of fits without leakage, the replay of itineraries on logged data, and the metrics."""

import random
import sqlite3
from datetime import date, datetime

import numpy as np
import pytest

from madridsim.analysis import backtest as bt
from madridsim.analysis import headways
from madridsim.logger import store
from madridsim.trains import Route

T0 = datetime(2026, 10, 23, 9, 0).timestamp()  # a Friday morning


@pytest.fixture(autouse=True)
def no_merged_flags(monkeypatch):
    # flag_merged compares neighbouring stations against the real GTFS routes; these arrivals are synthetic
    monkeypatch.setattr(headways, "flag_merged", lambda records: [{**r, "merged": False} for r in records])


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "logger.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(store.SCHEMA)
    conn.commit()
    conn.close()
    return path


def _route(circular=False):
    """Line 1 towards E: A -2 min- B -2 min- C -2 min- D -2 min- E (a terminus has no board of its own)."""
    names = ["A", "B", "C", "D", "E"]
    return Route("1:E", "1", "metro", "E", circular, names, names, [0.0, 120.0, 240.0, 360.0, 480.0])


def _log(conn, station, times, line="1", dest="E"):
    conn.executemany("INSERT INTO metro_arrivals VALUES (?, 'x', ?, '1', ?, ?, NULL)", [(line, station, dest, t) for t in times])


def _alive(conn, t0, t1, line="1", every=30):
    """The line's boards and the Metro poller kept updating from t0 to t1."""
    ts = np.arange(t0, t1, every)
    conn.executemany("INSERT INTO metro_boards (poll_id, polled_at, line, station_code, station_name, platform) VALUES (0, ?, ?, 'x', 'A', '1')",
                     [(float(t), line) for t in ts])
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('metro', ?, 1)", [(float(t),) for t in ts])


def _observed(db, rows_fn):
    conn = sqlite3.connect(db)
    rows_fn(conn)
    conn.commit()
    obs = bt.Observed.load(conn, T0 - 7200, T0 + 7200, routes={"1:E": _route()}, renfe_trip_ids=frozenset())
    conn.close()
    return obs


def _metro_leg(a="A", b="D"):
    return {"type": "ride", "mode": "metro", "line": "1", "headsign": "E", "from_stop": f"M:{a}|1", "to_stop": f"M:{b}|1",
            "from": a, "to": b, "headway": 300, "wait": 150, "ride_seconds": 360.0, "kind": "frequency"}


# ---------- as-of fits ----------

def test_connect_as_of_hides_rows_outside_the_window(db):
    conn = sqlite3.connect(db)
    _log(conn, "A", [T0 - 20 * 86400, T0 - 3600, T0 + 3600])
    conn.commit()
    conn.close()
    view = bt.connect_as_of(db, T0)
    assert [r[0] for r in view.execute("SELECT arrived_at FROM metro_arrivals")] == [T0 - 3600]
    assert view.execute("SELECT COUNT(*) FROM main.metro_arrivals").fetchone()[0] == 3  # the table itself is untouched


def _gaps_db(path, after: bool):
    conn = sqlite3.connect(path)
    conn.executescript(store.SCHEMA)
    for i in range(80):
        conn.execute("INSERT INTO metro_arrivals VALUES ('1', 'x', 'A', '1', 'D', ?, ?)", (T0 - 86400 + i * 300, 280 if i % 2 else 320))
        if after:
            conn.execute("INSERT INTO metro_arrivals VALUES ('1', 'x', 'A', '1', 'D', ?, ?)", (T0 + 600 + i * 300, 60 if i % 2 else 900))
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("native", [True, False])
def test_fit_as_of_uses_only_data_before_the_cutoff(tmp_path, monkeypatch, native):
    """Regular gaps before the cutoff, wildly irregular ones after: fitted as of the cutoff, a database with the
    later gaps gives exactly what one without them does (through from_db(until_ts) or the as-of views)."""
    from madridsim.routing.montecarlo import Distributions

    if not native and "until_ts" in __import__("inspect").signature(Distributions.from_db).parameters:
        real = Distributions.from_db.__func__
        monkeypatch.setattr(Distributions, "from_db", classmethod(lambda cls, conn, min_samples=50: real(cls, conn, min_samples)))
    with_later = bt.fit_as_of(_gaps_db(tmp_path / "a.sqlite", True), T0)
    without = bt.fit_as_of(_gaps_db(tmp_path / "b.sqlite", False), T0)
    assert with_later.dists.line_gap_cv == without.dists.line_gap_cv
    assert with_later.dists.cell_gap_cv == without.dists.cell_gap_cv
    assert with_later.snapshot["cells"] == without.snapshot["cells"]
    assert with_later.training_days == 0  # 80 gaps on the day before is below a full day's worth
    later = bt.fit_as_of(tmp_path / "a.sqlite", T0 + 2 * 86400)
    assert later.dists.line_gap_cv[("metro", "1")] > with_later.dists.line_gap_cv[("metro", "1")] + 0.2


def test_cutoff_for_steps_from_four_in_the_morning():
    ts = datetime(2026, 10, 23, 15, 30).timestamp()
    assert datetime.fromtimestamp(bt.cutoff_for(ts, 6)) == datetime(2026, 10, 23, 10, 0)
    assert datetime.fromtimestamp(bt.cutoff_for(ts, 24)) == datetime(2026, 10, 23, 4, 0)
    night = datetime(2026, 10, 24, 1, 0).timestamp()  # belongs to Friday's service day
    assert datetime.fromtimestamp(bt.cutoff_for(night, 24)) == datetime(2026, 10, 23, 4, 0)


def test_transit_only_removes_walking_spread():
    from madridsim.routing.montecarlo import Distributions, simulate

    legs = [{"type": "walk", "metres": 130.0, "entry_s": 60, "depart": T0, "arrive": T0 + 160}]
    sim = simulate(legs, T0, bt.transit_only(Distributions()), runs=200)
    assert sim["p10"] == sim["p90"] == pytest.approx(160 / 60, abs=0.05)


# ---------- Metro replay ----------

def test_metro_boards_the_first_train_and_tracks_it(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "A", [T0 - 300, T0 + 100, T0 + 400])
        _log(conn, "B", [T0 - 180, T0 + 230, T0 + 520])  # the boarded train runs 10 s late to B
        # C missed it; D logs it 380 s after A (and the next one)
        _log(conn, "D", [T0 + 480, T0 + 790])

    obs = _observed(db, rows)
    r = bt.replay_metro(_metro_leg(), T0, obs)
    assert r["status"] == "ok"
    assert r["board"] == T0 + 100 and r["wait"] == 100
    assert r["alight"] == T0 + 480 and r["observed"] == 1.0


def test_metro_ride_tail_without_a_match_runs_on_schedule(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "A", [T0 - 300, T0 + 100])
        _log(conn, "B", [T0 + 225])  # no board at C or D

    r = bt.replay_metro(_metro_leg(), T0, _observed(db, rows))
    assert r["alight"] == T0 + 225 + 240
    assert r["observed"] == pytest.approx(120 / 360, abs=1e-3)


def test_metro_fills_a_missed_train_from_a_neighbour(db):
    """Platform B missed the train at +130 (its gap is twice the usual); A saw it 120 s earlier."""
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "B", [T0 - 1070 + 300 * k for k in range(3)] + [T0 + 430, T0 + 730])  # ..., -470, (gap), +430
        _log(conn, "A", [T0 + 10])

    obs = _observed(db, rows)
    r = bt.replay_metro(_metro_leg("B", "D"), T0, obs)
    assert r["board"] == T0 + 130


def test_metro_platform_without_a_board_and_a_lossy_neighbour_uses_a_busier_one(db):
    """As Line 3 at Moncloa on 2026-10-27: no board of its own, and the next station's board logged only some
    trains; the one after logged them all. Waiting for the next train the neighbour happened to log made the
    replay 15-19 min late."""
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "B", [T0 - 1800 + 120, T0 + 900 + 120])  # 2 of the trains, 45 min apart
        _log(conn, "C", [T0 - 1800 + 60 + 240 + 300 * k for k in range(12)])  # every 5 min

    r = bt.replay_metro(_metro_leg("A", "D"), T0, _observed(db, rows))
    assert r["status"] == "ok" and r["board"] == T0 + 60 and r["wait"] == 60  # B's next logged one: +900


def test_metro_platform_missing_most_trains_starts_from_its_busiest_neighbour(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "B", [T0 - 1800 + 120 + 900 * k for k in range(4)])  # a lossy board: every third train
        _log(conn, "C", [T0 - 1800 + 240 + 300 * k for k in range(12)])

    r = bt.replay_metro(_metro_leg("B", "D"), T0 + 200, _observed(db, rows))
    assert r["board"] == T0 + 420 and r["wait"] == 220  # C's train less one 2-min hop; B's own next is at +1020


def test_neighbours_across_a_section_break_are_not_the_same_trains():
    route = _route()
    route.section_breaks = [2]  # trains change at C
    obs = bt.Observed(routes={"1:E": route})
    obs.metro = {("1:E", p): np.array([1000.0 + 100 * p]) for p in range(5)}
    shifted = lambda i: sorted(float(a[0]) for a in obs.neighbour_times(route, i))  # noqa: E731
    assert shifted(1) == [1000.0 + 100 * 2 - 120, 1000.0 + 100 * 0 + 120]  # A before, C (the break) after
    assert shifted(3) == [1000.0 + 100 * 4 - 120]  # not C (the break) or before it: those trains end at C
    assert shifted(2) == [1000.0 + 100 * 4 - 240, 1000.0 + 100 * 3 - 120]  # boarding at C: only the trains on


def test_metro_feed_dropout_is_not_a_long_wait(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 60)
        _alive(conn, T0 + 1500, T0 + 3600)  # the line vanished from the feed for 24 min
        _log(conn, "A", [T0 - 300, T0 + 1600])
        _log(conn, "D", [T0 + 1960])

    assert bt.replay_metro(_metro_leg(), T0, _observed(db, rows))["status"] == "metro_feed_dropout"


def test_metro_needs_evidence_the_platform_was_logged(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "A", [T0 + 100])

    assert bt.replay_metro(_metro_leg(), T0, _observed(db, rows))["status"] == "metro_no_board_data"


def test_metro_loop_without_direction_labels_is_not_replayed():
    # A loop line with no entry in trains.LOOP_DIRECTION_LABELS (Lines 6 and 12 have one).
    loop = Route("99:99-1", "99", "metro", "Loop 99-1", True, ["A", "B", "C", "A"], ["A", "B", "C", "A"], [0.0, 100.0, 200.0, 300.0])
    obs = bt.Observed(routes={"99:99-1": loop})
    leg = {"line": "99", "headsign": "Loop 99-1", "from_stop": "M:A|99", "to_stop": "M:C|99"}
    assert bt.replay_metro(leg, T0, obs)["status"] == "metro_loop_direction_unmapped"


def test_loop_boards_go_to_the_direction_of_their_platform(db):
    """Line 12's direction is the platform: a platform-2 board goes to 12-2 whatever its destination label says."""
    names = ["A", "B", "C", "A"]
    routes = {"12:12-1": Route("12:12-1", "12", "metro", "Loop 12-1", True, names, names, [0.0, 100.0, 200.0, 300.0]),
              "12:12-2": Route("12:12-2", "12", "metro", "Loop 12-2", True, ["A", "C", "B", "A"], ["A", "C", "B", "A"],
                               [0.0, 100.0, 200.0, 300.0])}
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO metro_arrivals VALUES ('12', 'x', 'B', '2', 'Manuela Malasaña', ?, NULL)", (T0,))
    conn.execute("INSERT INTO metro_arrivals VALUES ('12', 'x', 'B', '1', 'Manuela Malasaña', ?, NULL)", (T0 + 60,))
    conn.commit()
    obs = bt.Observed.load(conn, T0 - 3600, T0 + 3600, routes=routes, renfe_trip_ids=frozenset())
    assert list(obs.metro[("12:12-2", 2)]) == [T0] and list(obs.metro[("12:12-1", 1)]) == [T0 + 60]


def test_metro_route_on_a_loop_wraps_past_the_end():
    loop = Route("12:L", "12", "metro", "L", True, ["A", "B", "C", "A"], ["A", "B", "C", "A"], [0.0, 100.0, 200.0, 300.0])
    leg = {"line": "12", "headsign": "L", "from_stop": "M:C|12", "to_stop": "M:B|12"}
    route, i, j = bt.metro_route_for({"12:L": loop}, leg)
    assert (i, j) == (2, 4)
    assert bt._cum(loop, j) - bt._cum(loop, i) == 200.0


# ---------- Cercanías replay ----------

def _renfe_obs(records):
    obs = bt.Observed(routes={})
    obs.renfe = {k: sorted(v) for k, v in records.items()}
    obs.polls["renfe_trip_updates"] = np.arange(T0 - 3600, T0 + 7200, 30.0)
    return obs


def test_cercanias_takes_the_first_train_actually_leaving():
    # T1 scheduled +60 but 5 min late (leaves +360); T2 scheduled +420, on time
    obs = _renfe_obs({"T1": [(T0 + 60, 300, "S1"), (T0 + 660, 300, "S2")],
                      "T2": [(T0 + 420, 0, "S1"), (T0 + 1020, 30, "S2")]})
    cands = [("T1", "S1", T0 + 60, "S2", T0 + 660), ("T2", "S1", T0 + 420, "S2", T0 + 1020)]
    # ready at +100, after T1's scheduled time: the late T1 is still caught
    r = bt.replay_timetable(cands, T0 + 100, obs)
    assert r["trip_id"] == "T1" and r["board"] == T0 + 360 and r["delay_board"] == 300 and r["alight"] == T0 + 960
    later = bt.replay_timetable(cands, T0 + 400, obs)
    assert later["trip_id"] == "T2" and later["board"] == T0 + 420 and later["alight"] == T0 + 1050


def test_cercanias_interpolates_a_stop_without_its_own_update():
    obs = _renfe_obs({"T1": [(T0, 60, "S0"), (T0 + 600, 180, "S2")]})
    at, how = obs.renfe_actual("T1", "S1", T0 + 300)
    assert how == "interpolated" and at == T0 + 300 + 120


def test_cercanias_unobserved_train_leaves_the_case_out():
    obs = _renfe_obs({"T2": [(T0 + 600, 0, "S1")]})
    cands = [("T1", "S1", T0 + 120, "S2", T0 + 700), ("T2", "S1", T0 + 600, "S2", T0 + 1200)]
    assert bt.replay_timetable(cands, T0, obs)["status"] == "cercanias_trip_unobserved"


def test_cercanias_unobserved_train_can_be_taken_as_cancelled():
    obs = _renfe_obs({"T2": [(T0 + 600, 0, "S1"), (T0 + 1200, 60, "S2")]})
    cands = [("T1", "S1", T0 + 120, "S2", T0 + 700), ("T2", "S1", T0 + 600, "S2", T0 + 1200)]
    r = bt.replay_timetable(cands, T0, obs, unobserved="cancelled")
    assert r["trip_id"] == "T2" and r["wait"] == 600 and r["alight"] == T0 + 1260


def test_a_train_reported_cancelled_is_not_caught():
    obs = _renfe_obs({"T2": [(T0 + 900, 0, "S1"), (T0 + 1500, 0, "S2")]})
    obs.renfe_cancelled = {"T1": [T0 - 1800]}  # reported cancelled half an hour before its time, never seen running
    cands = [("T1", "S1", T0 + 300, "S2", T0 + 900), ("T2", "S1", T0 + 900, "S2", T0 + 1500)]
    r = bt.replay_timetable(cands, T0, obs)  # no exclusion: the cancellation is known
    assert r["status"] == "ok" and r["trip_id"] == "T2" and r["cancelled_skipped"] == 1


def test_a_cancellation_that_was_lifted_or_partial_does_not_count():
    obs = _renfe_obs({"T1": [(T0 + 300, 120, "S1")]})  # seen running at this stop
    obs.renfe_cancelled = {"T1": [T0 - 1800]}
    assert not obs.is_cancelled("T1", T0 + 300)
    obs.renfe = {"T1": [(T0 - 900, 60, "S0")]}  # seen only at an earlier stop: cancelled from there on (short-turned)
    assert obs.is_cancelled("T1", T0 + 300)
    assert not obs.is_cancelled("T1", T0 + 5 * 3600)  # a report hours before doesn't cancel a later run


def test_cancellations_are_read_from_the_database_or_raw_archives(db, tmp_path):
    import gzip

    from madridsim.logger.renfe import TRIP_UPDATE_COLUMNS, parse_feed, trip_update_rows

    fixture = (__import__("pathlib").Path(__file__).parent / "fixtures" / "renfe_trip_updates_sample.pb").read_bytes()
    feed_ts = parse_feed(fixture).header.timestamp
    conn = store.connect(db)  # writable: adds the relationship columns
    conn.executemany(f"INSERT INTO renfe_trip_updates ({', '.join(TRIP_UPDATE_COLUMNS)}) VALUES ({','.join('?' * len(TRIP_UPDATE_COLUMNS))})",
                     trip_update_rows(1, parse_feed(fixture)))
    conn.commit()
    obs = bt.Observed.load(conn, feed_ts - 3600, feed_ts + 3600, routes={}, renfe_trip_ids=frozenset())
    assert obs.renfe_cancelled == {"1093J20417C4b": [feed_ts]}
    day = tmp_path / "raw" / datetime.fromtimestamp(feed_ts).strftime("%Y-%m-%d")
    day.mkdir(parents=True)
    (day / "055815.pb.gz").write_bytes(gzip.compress(fixture))
    (day / "060000.pb.gz").write_bytes(b"not a feed")  # a damaged file is skipped
    assert list(bt.cancellations_from_raw(tmp_path / "raw", feed_ts - 60, feed_ts + 60)) == [("1093J20417C4b", feed_ts)]
    assert list(bt.cancellations_from_raw(tmp_path / "raw", feed_ts - 60, feed_ts + 60, frozenset({"x"}))) == []


# ---------- whole itinerary ----------

def test_replay_chains_walks_rides_and_transfers(db):
    def rows(conn):
        _alive(conn, T0 - 3600, T0 + 3600)
        _log(conn, "A", [T0 - 300, T0 + 200])
        _log(conn, "D", [T0 + 560])

    obs = _observed(db, rows)
    legs = [{"type": "walk", "depart": T0, "arrive": T0 + 90, "metres": 50},
            _metro_leg(),
            {"type": "transfer", "seconds": 120, "kind": "interchange"},
            {"type": "ride", "mode": "metro_ligero", "line": "ML1", "from": "x", "to": "y"}]
    assert bt.replay(legs, T0, obs)["status"] == "unobservable_mode_metro_ligero"
    legs[-1] = {"type": "walk", "depart": 0, "arrive": 200, "metres": 100}
    r = bt.replay(legs, T0, obs)
    assert r["status"] == "ok"
    assert r["arrive"] == T0 + 560 + 120 + 200  # walk 90 -> board +200 -> alight +560 -> transfer -> walk
    assert r["legs"][0]["wait"] == 110


# ---------- metrics ----------

def test_reliability_and_brier_of_a_calibrated_forecast():
    rng = random.Random(3)
    pairs = []
    for _ in range(20000):
        p = rng.random()
        pairs.append((p, int(rng.random() < p)))
    for row in bt.reliability_table(pairs):
        assert row["observed"] == pytest.approx(row["predicted"], abs=0.03)
    assert bt.brier(pairs) == pytest.approx(1 / 6, abs=0.01)  # E[p(1-p)] for p uniform
    assert bt.brier([(1.0, 1), (0.0, 0)]) == 0.0 and bt.brier([(1.0, 0)]) == 1.0


def test_pit_histogram_flat_for_calibrated_and_skewed_when_too_slow():
    rng = np.random.default_rng(1)
    assert max(abs(x - 0.1) for x in bt.pit_histogram(list(rng.random(10000)))) < 0.02
    assert bt.pit_histogram([0.01, 0.02, 0.5, 1.0])[0] == 0.5
    assert bt.pit_histogram([1.0])[-1] == 1.0


def _result(actual, p10, p50, p90, pit, deadlines, **kw):
    pred = {"p10": p10, "p50": p50, "p90": p90, "pit": pit, "deadlines": [{"deadline": d, "p": p, "on_time": o} for d, p, o in deadlines]}
    return {"actual_minutes": actual, "planned_arrive": 100.0, "pred": {"transit": pred, "model": pred},
            "mode_mix": "metro", "day_type": "weekday", "hour_band": "AM peak", "training_days": 2, **kw}


def test_summarize_coverage_bias_and_breakdowns():
    results = [_result(20, 15, 20, 25, 0.5, [(100.0, 0.8, 1)]),
               _result(10, 15, 20, 25, 0.0, [(100.0, 0.2, 1)]),
               _result(30, 15, 20, 25, 1.0, [(90.0, 0.6, 0)], mode_mix="metro+cercanias")]
    s = bt.summarize(results, "transit")
    assert s["coverage_p10_p90"] == pytest.approx(1 / 3, abs=1e-3)
    assert s["below_p10"] == pytest.approx(1 / 3, abs=1e-3) and s["above_p90"] == pytest.approx(1 / 3, abs=1e-3)
    assert s["p50_bias_min"] == {"mean": 0.0, "median": 0.0}
    assert s["brier"] == pytest.approx(((0.2) ** 2 + 0.8 ** 2 + 0.6 ** 2) / 3, abs=1e-4)
    # planned-time forecast: deadline 100 vs planned 100 -> 1 (on time 1, 1); deadline 90 -> 0 (on time 0)
    assert s["brier_planned_time"] == 0.0
    b = bt.breakdowns(results, "transit")
    assert b["mode_mix"]["metro"]["cases"] == 2 and b["mode_mix"]["metro+cercanias"]["cases"] == 1
    assert b["training_days"]["2"]["cases"] == 3


def test_mode_mix_and_hour_band():
    legs = [{"type": "walk"}, {"type": "ride", "mode": "cercanias"}, {"type": "ride", "mode": "metro"}]
    assert bt.mode_mix(legs) == "metro+cercanias"
    assert bt.hour_band(datetime(2026, 10, 23, 8, 15).timestamp()) == "AM peak"
    assert bt.hour_band(datetime(2026, 10, 23, 15, 0).timestamp()) == "Off-peak/other"
