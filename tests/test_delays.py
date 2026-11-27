import sqlite3
import time
from datetime import date, datetime, time as clock, timedelta

import pytest

from madridsim.analysis import delays
from madridsim.analysis.coverage import day_type
from madridsim.analysis.delays import MAX_DELAY_S, MAX_LEAD_S, fit_lateness, stored_delays
from madridsim.logger import store
from madridsim.routing.montecarlo import Distributions, simulate

NOW = int(time.time())
TRIPS = frozenset({"1093J001", "1093J002"})


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(store.SCHEMA)
    return c


def _update(conn, feed_ts, trip, stop, arrival, delay):
    conn.execute("INSERT INTO renfe_trip_updates (poll_id, feed_ts, trip_id, stop_id, arrival_time, arrival_delay) "
                 "VALUES (0, ?, ?, ?, ?, ?)", (feed_ts, trip, stop, arrival, delay))


def test_stop_delay_is_the_last_update_close_to_the_arrival(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 600, "1093J001", "A", arrival, 60)  # too far ahead to count
    _update(conn, arrival - 100, "1093J001", "A", arrival, 120)
    _update(conn, arrival - 20, "1093J001", "A", arrival + 60, 180)
    assert stored_delays(conn, NOW - 3600, TRIPS) == [
        {"trip_id": "1093J001", "stop_id": "A", "day": arrival // 86400, "delay_s": 180,
         "scheduled": arrival + 60 - 180}]  # predicted arrival less the delay


def test_scheduled_time_uses_the_delay_as_reported(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 30, "1093J001", "A", arrival, -120)  # early: counts as on time, but was due later
    _update(conn, arrival - 30, "1093J001", "B", arrival, 20000)  # capped for the statistics, not for the schedule
    got = {r["stop_id"]: (r["delay_s"], r["scheduled"]) for r in stored_delays(conn, NOW - 3600, TRIPS)}
    assert got == {"A": (0, arrival + 120), "B": (MAX_DELAY_S, arrival - 20000)}


def test_updates_too_far_from_the_arrival_are_ignored(conn):
    arrival = NOW - 1000
    _update(conn, arrival - MAX_LEAD_S - 1, "1093J001", "A", arrival, 300)
    _update(conn, arrival + MAX_LEAD_S + 1, "1093J001", "B", arrival, 300)
    assert stored_delays(conn, NOW - 3600, TRIPS) == []


def test_other_cities_and_rows_without_a_delay_are_ignored(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 30, "5193J001", "A", arrival, 300)  # not a Madrid trip
    _update(conn, arrival - 30, "1093J002", "B", arrival, None)
    _update(conn, arrival - 30, "1093J002", "C", None, 120)
    assert stored_delays(conn, NOW - 3600, TRIPS) == []


def test_the_same_stop_on_two_days_counts_twice(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 30, "1093J001", "A", arrival, 60)
    _update(conn, arrival - 30 - 86400, "1093J001", "A", arrival - 86400, 240)
    got = sorted(r["delay_s"] for r in stored_delays(conn, NOW - 3 * 86400, TRIPS))
    assert got == [60, 240]


def test_updates_before_since_are_ignored(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 30, "1093J001", "A", arrival, 60)
    assert stored_delays(conn, NOW, TRIPS) == []


def test_early_counts_as_on_time_and_huge_delays_are_capped(conn):
    arrival = NOW - 1000
    _update(conn, arrival - 30, "1093J001", "A", arrival, -120)
    _update(conn, arrival - 30, "1093J001", "B", arrival, 20000)
    assert sorted(r["delay_s"] for r in stored_delays(conn, NOW - 3600, TRIPS)) == [0, MAX_DELAY_S]


def test_fit_lateness():
    # 4 of 6 stops under a minute late; the other two were 5 and 10 minutes late
    assert fit_lateness([0, 0, 30, 59, 300, 600]) == pytest.approx((4 / 6, 450.0))
    assert fit_lateness([0, 10]) == (1.0, 0.0)


def _last_day(kind: str) -> date:
    """The most recent day of a day type before today (within the 14 days from_db reads)."""
    return next(d for d in (date.today() - timedelta(days=i) for i in range(1, 14)) if day_type(d) == kind)


def _at(day: date, hour: int, minute: int = 0) -> float:
    return datetime.combine(day, clock(hour, minute)).timestamp()


def _log_trips(conn, n, delay, scheduled=None, first=0):
    """n trips (ids from `first`) each stopping once at `scheduled`, `delay` seconds late."""
    scheduled = NOW - 1000 - delay if scheduled is None else scheduled
    for i in range(first, first + n):
        _update(conn, scheduled + delay - 30, f"1093J{i:03d}", "A", scheduled + delay, delay)


@pytest.fixture
def madrid_trips(monkeypatch):
    monkeypatch.setattr(delays, "madrid_trip_ids", lambda: frozenset(f"1093J{i:03d}" for i in range(400)))


def _shrunk(value, n, parent, k=50):
    return (n * value + k * parent) / (n + k)


def test_from_db_replaces_the_default_with_the_measured_lateness(conn, madrid_trips):
    _log_trips(conn, 200, 300, _at(_last_day("weekday"), 8, 30))
    d = Distributions.from_db(conn)
    prior_on, prior_late = Distributions().late["cercanias"]
    pooled = (_shrunk(0.0, 200, prior_on), _shrunk(300.0, 200, prior_late))  # 200 trips, all 5 min late
    assert d.late["cercanias"] == pytest.approx(pooled)
    assert d.cell_late == {("cercanias", "weekday", 8): pytest.approx((_shrunk(0.0, 200, pooled[0]), _shrunk(300.0, 200, pooled[1])))}
    assert d.late["metro_ligero"] == Distributions().late["metro_ligero"]
    assert "Cercanías lateness measured from 200 logged Renfe trips" in d.notes[0]
    assert "1 day type/hour cells with 50+ trips of their own" in d.notes[0]


def test_a_few_trips_move_the_default_only_a_little(conn, madrid_trips):
    # No cliff: 10 trips get weight 10 / (10 + 50) against the default, not none at all.
    _log_trips(conn, 10, 300, _at(_last_day("weekday"), 8, 30))
    d = Distributions.from_db(conn)
    prior_on, prior_late = Distributions().late["cercanias"]
    assert d.late["cercanias"] == pytest.approx((_shrunk(0.0, 10, prior_on), _shrunk(300.0, 10, prior_late)))
    assert "0 day type/hour cells with 50+ trips of their own" in d.notes[0]


def test_from_db_without_the_table_uses_the_defaults():
    d = Distributions.from_db(sqlite3.connect(":memory:"))
    assert d.late == Distributions().late
    assert d.cell_late == {}


def test_lateness_falls_back_from_the_cell_to_the_pooled_figure_to_the_default(conn, madrid_trips):
    weekday, saturday = _last_day("weekday"), _last_day("saturday")
    _log_trips(conn, 60, 300, _at(weekday, 8, 30))  # weekday 08:00-08:59: always 5 min late
    _log_trips(conn, 60, 0, _at(weekday, 12, 0), first=100)  # weekday noon: on time
    _log_trips(conn, 10, 600, _at(saturday, 20, 0), first=200)  # saturday 20:00: a few trips
    d = Distributions.from_db(conn)
    prior_on, prior_late = Distributions().late["cercanias"]
    raw = (60 / 130, 24000 / 70)  # 70 of 130 stops late, 60 x 300 s and 10 x 600 s
    pooled = (_shrunk(raw[0], 130, prior_on), _shrunk(raw[1], 70, prior_late))  # mean lateness weighs late trips
    assert d.late["cercanias"] == pytest.approx(pooled)
    assert sorted(d.cell_late) == [("cercanias", "saturday", 20), ("cercanias", "weekday", 8), ("cercanias", "weekday", 12)]
    assert d.lateness("cercanias", _at(weekday, 8, 15)) == pytest.approx((_shrunk(0.0, 60, pooled[0]), _shrunk(300.0, 60, pooled[1])))
    noon = d.lateness("cercanias", _at(weekday, 12, 40))
    assert noon == pytest.approx((_shrunk(1.0, 60, pooled[0]), pooled[1]))  # no late trip: the pooled lateness
    sat = d.lateness("cercanias", _at(saturday, 20, 30))  # 10 trips: mostly the pooled figure
    assert sat == pytest.approx((_shrunk(0.0, 10, pooled[0]), _shrunk(600.0, 10, pooled[1])))
    assert d.lateness("cercanias", _at(weekday, 15, 0)) == pytest.approx(pooled)  # an hour with no trips
    assert d.lateness("cercanias") == pytest.approx(pooled)  # no time
    assert d.lateness("metro_ligero", _at(weekday, 9, 0)) == (0.75, 60.0)  # nothing measured: the default
    assert d.lateness("bus", _at(weekday, 9, 0)) == (0.8, 60.0)  # not even a mode default


def test_a_cell_counts_trips_not_stops(conn, madrid_trips):
    day = _last_day("weekday")
    for stop in "ABCDEF":  # weekday 08:00: 10 trips x 6 stops = 60 stop visits, but only 10 trips
        for i in range(10):
            _update(conn, _at(day, 8, 30) + 300 - 30, f"1093J{i:03d}", stop, _at(day, 8, 30) + 300, 300)
    d = Distributions.from_db(conn)
    assert d.samples[("cercanias", "weekday", 8)] == 10
    assert d.samples[("cercanias",)] == 10


def test_from_db_reads_nothing_at_or_after_until_ts(conn, madrid_trips):
    day = _last_day("weekday")
    _log_trips(conn, 60, 300, _at(day, 8, 30))
    _log_trips(conn, 60, 0, _at(day, 12, 0), first=100)
    d = Distributions.from_db(conn, until_ts=_at(day, 10, 0))
    assert sorted(d.cell_late) == [("cercanias", "weekday", 8)]  # the noon trips are in the future
    assert d.samples[("cercanias",)] == 60


def test_simulate_takes_each_trains_lateness_from_its_own_cell():
    # Trains at 08:xx on weekdays leave on time; the pooled default is always 10 min late on average.
    d = Distributions(late={"cercanias": (0.0, 600.0)}, ride_sd={"cercanias": 0.0},
                      cell_late={("cercanias", "weekday", 8): (1.0, 0.0)})
    day = _last_day("weekday")

    def leg(hour):
        dep = _at(day, hour, 30)
        return dep - 60, [{"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C1",
                           "departures": [(dep, dep + 600)]}]

    start, legs = leg(8)
    assert simulate(legs, start, d, runs=500)["p90"] == pytest.approx(11.0)  # waits 1 min, rides 10: no lateness
    start, legs = leg(15)
    assert simulate(legs, start, d, runs=500)["mean"] > 15  # another hour: the pooled figure
