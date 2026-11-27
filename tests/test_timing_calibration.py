"""The 2026-11 timing calibration (docs/timing_calibration_2026-11.md): rides scaled by their measured mean actual /
planned time (montecarlo.Distributions.ride_mean), and its rollback switch. The measured-headway day rule is tested
in test_measured.py."""

import math
from dataclasses import replace

import numpy as np
import pytest

from madridsim.routing import montecarlo
from madridsim.routing.montecarlo import Distributions, simulate

START = 1793260800.0  # 2026-10-29 10:00 local time


def _samples(mode, line, ratio, runs, planned=(600.0, 1200.0, 1800.0), noise=0.05, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for k in range(runs):
        for p in planned:
            actual = p * ratio * math.exp(rng.normal(0, noise))
            out.append({"mode": mode, "line": line, "start": START + 60 * k, "planned_s": p, "actual_s": actual,
                        "log_ratio": math.log(actual / p), "run": (line, k)})
    return out


def _ride_leg(seconds=1200.0, line="C5", mode="cercanias"):
    return {"type": "ride", "kind": "frequency", "mode": mode, "line": line, "headway": 1e-6, "ride_seconds": seconds,
            "depart": START, "ready": START}


def test_cercanias_rides_take_their_measured_mean_over_the_timetable():
    d = Distributions()
    assert d.fit_rides("cercanias", _samples("cercanias", "C5", 1.06, 400) + _samples("cercanias", "C1", 1.0, 400, seed=1))
    assert d.ride_mean["cercanias"] == pytest.approx(1.03, abs=0.01)  # all runs pooled, barely shrunk with 800
    assert d.ride_factor("cercanias", "C5") == pytest.approx(1.06, abs=0.01)
    assert d.ride_factor("cercanias", "C1") == pytest.approx(1.00, abs=0.01)
    assert d.ride_factor("cercanias", "C9") == d.ride_mean["cercanias"]  # a line not logged: the mode's
    # the spread is the scatter around the mean, not the mean's distance from the timetable
    assert d.ride_sigma("cercanias", "C5", None, 1200) == pytest.approx(0.05, abs=0.01)


def test_a_mean_on_few_runs_is_shrunk_towards_the_timetable():
    d = Distributions()
    assert d.fit_rides("cercanias", _samples("cercanias", "C5", 1.10, montecarlo.PRIOR_N))
    assert d.ride_mean["cercanias"] == pytest.approx(1.05, abs=0.01)  # n = k: half its own figure, half 1


def test_emt_rides_take_their_mean_and_can_be_left_out(monkeypatch):
    d = Distributions()
    assert d.fit_rides("emt", _samples("emt", "27", 0.9, 400))
    assert d.ride_factor("emt", "27") == pytest.approx(0.9, abs=0.01)
    monkeypatch.setattr(montecarlo, "RIDE_MEAN_MODES", ("metro", "cercanias"))
    d = Distributions()
    assert d.fit_rides("emt", _samples("emt", "27", 0.9, 400))
    assert "emt" not in d.ride_mean and d.ride_factor("emt", "27") == 1.0


def test_the_ride_mean_moves_the_simulated_arrival():
    d = replace(Distributions(), ride_sd={"cercanias": 1e-6}, ride_mean={"cercanias": 1.05, ("cercanias", "C5"): 1.10})
    for line, factor in (("C5", 1.10), ("C1", 1.05)):
        sim = simulate([_ride_leg(line=line)], START, d, runs=200)
        assert sim["p50"] == pytest.approx(1200 * factor / 60, abs=0.05)
    plain = simulate([_ride_leg()], START, Distributions(ride_sd={"cercanias": 1e-6}), runs=200)
    assert plain["p50"] == pytest.approx(20.0, abs=0.05)


def test_a_timetabled_ride_takes_the_mean_too():
    leg = {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C5", "depart": START,
           "departures": [(START + 60, START + 60 + 1200)]}
    d = replace(Distributions(), ride_sd={"cercanias": 1e-6}, late={"cercanias": (1.0, 0.0)},
                ride_mean={"cercanias": 1.05})
    assert simulate([leg], START, d, runs=200)["p50"] == pytest.approx(1 + 1200 * 1.05 / 60, abs=0.05)


def test_rollback_switch_leaves_rides_centred(monkeypatch):
    monkeypatch.setattr(montecarlo, "FIT_RIDE_MEAN", False)
    d = Distributions()
    assert d.fit_rides("cercanias", _samples("cercanias", "C5", 1.06, 400))
    assert d.ride_mean == {} and d.ride_factor("cercanias", "C5") == 1.0
    assert d.ride_sigma("cercanias", "C5", None, 1200) > 0.06  # the mean is counted as spread, as before


def test_a_distributions_pickled_before_ride_mean_still_works():
    import pickle

    d = Distributions()
    old = Distributions.__new__(Distributions)
    old.__dict__.update({k: v for k, v in d.__dict__.items() if k != "ride_mean"})  # stored before the field existed
    back = pickle.loads(pickle.dumps(old))
    assert back.ride_mean == {} and back.ride_factor("cercanias", "C5") == 1.0
    assert replace(back, fixed_sd=0.0).fixed_sd == 0.0  # the backtest's transit_only copies it
    assert simulate([_ride_leg()], START, back, runs=50)["p50"] > 0


# ---------- buses that run: the EMT service ratio (2026-11-12) ----------

from datetime import date, datetime

from madridsim.analysis import bus_gaps, ride_times

WED_8 = datetime(2026, 11, 4, 8).timestamp()  # a weekday, 08:00


def _service_samples(line, ratio, hours=40, scheduled=12.0, start=WED_8):
    return [{"line": line, "stop_id": "S", "start": start + 86400 * (k // 2) + 3600 * (k % 2),
             "observed": round(scheduled * ratio), "scheduled": scheduled} for k in range(hours)]


def test_service_ratio_by_line_with_the_modes_cell_for_lines_not_logged():
    d = Distributions()
    assert d.fit_service("emt", _service_samples("27", 0.75) + _service_samples("10", 1.0))
    assert d.service[("emt",)] == pytest.approx(0.875, abs=0.01)
    assert d.service_ratio("emt", "27", WED_8 + 1800) == pytest.approx(0.75, abs=0.02)
    assert d.service_ratio("emt", "10", WED_8 + 1800) == pytest.approx(1.0, abs=0.02)
    # a line with no logged stop: the mode's figure for that day type and hour
    assert d.service_ratio("emt", "N1", WED_8 + 1800) == pytest.approx(d.service[("emt", "weekday", 8)])
    # an hour no stop logged: the line's figure
    assert d.service_ratio("emt", "27", WED_8 + 6 * 3600) == pytest.approx(d.service[("emt", "27")])
    assert Distributions().service_ratio("emt", "27", WED_8) == 1.0  # nothing measured: all buses run


def test_a_ratio_on_few_buses_is_shrunk_towards_its_parent():
    d = Distributions()
    d.fit_service("emt", _service_samples("27", 0.5, hours=1, scheduled=float(montecarlo.PRIOR_N)))
    assert d.service[("emt",)] == pytest.approx(0.75, abs=0.01)  # 50 scheduled buses: half its own, half 1


def test_emt_waits_on_the_buses_that_run():
    leg = {"type": "ride", "kind": "frequency", "mode": "emt", "line": "27", "headway": 600.0, "ride_seconds": 1e-6,
           "depart": WED_8, "ready": WED_8}
    d = Distributions(gap_cv={"metro": 0.35, "emt": 0.01}, ride_sd={"emt": 1e-6})
    assert simulate([leg], WED_8, d, runs=4000)["mean"] == pytest.approx(5.0, abs=0.2)  # H / 2
    d.service = {("emt",): 0.5}
    assert simulate([leg], WED_8, d, runs=4000)["mean"] == pytest.approx(10.0, abs=0.4)  # every other bus runs
    metro = {**leg, "mode": "metro", "line": "1"}
    assert simulate([metro], WED_8, replace(d, gap_cv={"metro": 0.01}), runs=4000)["mean"] == pytest.approx(5.0, abs=0.2)


def test_bus_service_switch_off_fits_nothing(monkeypatch):
    import sqlite3

    from madridsim.logger import store

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    monkeypatch.setattr(montecarlo, "_bus_service_samples", lambda *a: _service_samples("27", 0.75))
    assert Distributions.from_db(conn, until_ts=WED_8 + 86400).service[("emt",)] < 1
    monkeypatch.setattr(montecarlo, "FIT_BUS_SERVICE", False)
    assert Distributions.from_db(conn, until_ts=WED_8 + 86400).service == {}


def test_scheduled_rate_takes_the_most_frequent_window_not_their_sum():
    windows = [("LA", 8 * 3600, 9 * 3600, 240.0)] * 30 + [("LA", 8 * 3600, 9 * 3600, 600.0), ("SA", 8 * 3600, 9 * 3600, 60.0)]
    rate = ride_times._scheduled_rate(windows, {"LA"})
    assert rate[8 * 60:9 * 60].sum() * 60 == pytest.approx(15.0)  # one bus every 4 minutes
    assert rate[:8 * 60].sum() == 0


def test_emt_service_counts_buses_seen_near_the_stop(monkeypatch):
    monkeypatch.setattr(ride_times, "_services", lambda day: {"LA"})
    hour = datetime(2026, 11, 4, 8).timestamp()
    polls = {"S": [hour - 60 + 180 * k for k in range(22)]}  # every 3 minutes through 08:00-09:00
    schedule = {("27", "S"): [("LA", 7 * 3600, 10 * 3600, 300.0)]}  # 12 an hour
    visits = [bus_gaps.Visit("S", "27", "X", f"b{k}", hour + 300 * k, 30) for k in range(9)]
    visits.append(bus_gaps.Visit("S", "27", "X", "far", hour + 100, 1500))  # still far off when last listed
    out = ride_times.emt_service(visits, polls, schedule, hour, hour + 3600)
    assert [(x["line"], x["observed"], round(x["scheduled"])) for x in out] == [("27", 9, 12)]
    sparse = {"S": [hour + 900 * k for k in range(4)]}  # polled every 15 min: not counted
    assert ride_times.emt_service(visits, sparse, schedule, hour, hour + 3600) == []


def test_the_replay_counts_a_bus_last_seen_within_its_stops_polling_round(tmp_path, monkeypatch):
    # stops are polled every ~190 s: a bus last listed 150 s out has arrived by the next poll (backtest.EMT_POLL_ROUNDS)
    import sqlite3

    from madridsim.analysis import backtest as bt
    from madridsim.logger import store

    path = tmp_path / "logger.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(store.SCHEMA)
    t0 = WED_8
    rounds = [t0 + 190 * k for k in range(30)]
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('emt', ?, 1)",
                     [(t0 + 4 * k,) for k in range(int(190 * 30 / 4))])
    rows = [(t, "S", "27", "X", "other", 900) for t in rounds]  # another bus far off keeps the stop's rows coming
    rows += [(rounds[3], "S", "27", "X", "b1", 400), (rounds[4], "S", "27", "X", "b1", 150)]
    conn.executemany("INSERT INTO emt_arrivals (polled_at, stop_id, line, destination, bus_id, estimate_s, poll_id) "
                     "VALUES (?, ?, ?, ?, ?, ?, 0)", rows)
    conn.commit()

    def arrivals():
        obs = bt.Observed.load(conn, t0 - 60, t0 + 190 * 30, routes={}, renfe_trip_ids=frozenset())
        return [b for _, b in obs.emt.get(("S", "27"), [])]

    assert arrivals() == ["b1"]
    monkeypatch.setattr(bt, "EMT_POLL_ROUNDS", False)
    assert arrivals() == []  # the fixed 120 s rule: "left the list early"
    conn.close()
