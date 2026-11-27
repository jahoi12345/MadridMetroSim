"""The service-day clock on clock-change days, and late timetabled trains in the simulation."""

import os
import time
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np
import pytest

from madridsim.routing import planner
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.planner import _ts, service_day_start, service_time


@pytest.fixture(autouse=True)
def madrid_time(monkeypatch):
    """These tests are about Madrid's clock changes, whatever the machine's zone."""
    monkeypatch.setenv("TZ", "Europe/Madrid")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _wall(y, mo, d, h, mi=0, fold=0) -> float:
    return datetime(y, mo, d, h, mi, fold=fold).timestamp()


H = 3600


def test_an_ordinary_day_starts_at_midnight():
    start, secs = service_time(_wall(2026, 10, 23, 8, 15))
    assert start.date() == date(2026, 10, 23)
    assert start.timestamp() == datetime(2026, 10, 23).timestamp()
    assert secs == 8 * H + 15 * 60


@pytest.mark.parametrize("y, mo, d", [(2026, 10, 25), (2027, 3, 28)])
def test_daytime_seconds_are_the_wall_clock_on_a_clock_change_day(y, mo, d):
    for h in (4, 8, 12, 17, 23):
        start, secs = service_time(_wall(y, mo, d, h, 30))
        assert start.date() == date(y, mo, d)
        assert secs == h * H + 30 * 60  # a 08:30 train in the timetable leaves at 08:30 on the clock


def test_autumn_change_day_starts_an_hour_after_midnight():
    """25-hour day: noon minus 12 h is 01:00 summer time."""
    start = service_day_start(date(2026, 10, 25))
    assert start.timestamp() == _wall(2026, 10, 25, 1) and start.date() == date(2026, 10, 25)
    assert service_day_start(date(2026, 10, 25)).timestamp() - service_day_start(date(2026, 10, 24)).timestamp() == 25 * H


def test_spring_change_day_starts_at_23_the_day_before():
    """23-hour day: noon minus 12 h is 23:00 winter time the evening before."""
    start = service_day_start(date(2027, 3, 28))
    assert start.timestamp() == _wall(2027, 3, 27, 23) and start.date() == date(2027, 3, 28)
    assert start.timestamp() - service_day_start(date(2027, 3, 27)).timestamp() == 23 * H


def test_the_night_of_the_autumn_change_counts_elapsed_time():
    """Saturday 24 Oct's service runs into the night when 02:00-03:00 happens twice."""
    for ts, secs in ((_wall(2026, 10, 25, 1, 30), 25.5 * H),
                     (_wall(2026, 10, 25, 2, 30), 26.5 * H),  # the first 02:30 (summer time)
                     (_wall(2026, 10, 25, 2, 30, fold=1), 27.5 * H),  # the second (winter time)
                     (_wall(2026, 10, 25, 3, 30), 28.5 * H)):
        start, s = service_time(ts)
        assert start.date() == date(2026, 10, 24) and s == secs
    # and the night after the change day belongs to it, on its own clock
    start, s = service_time(_wall(2026, 10, 26, 1, 0))
    assert start.date() == date(2026, 10, 25) and s == 25 * H


def test_the_night_of_the_spring_change_counts_elapsed_time():
    start, s = service_time(_wall(2027, 3, 28, 1, 30))
    assert start.date() == date(2027, 3, 27) and s == 25.5 * H
    start, s = service_time(_wall(2027, 3, 28, 3, 30))  # an hour after 01:30: the clock jumped 02:00 -> 03:00
    assert start.date() == date(2027, 3, 27) and s == 26.5 * H
    start, s = service_time(_wall(2027, 3, 29, 1, 0))
    assert start.date() == date(2027, 3, 28) and s == 25 * H


@pytest.mark.parametrize("day", [date(2026, 10, 24), date(2026, 10, 25), date(2027, 3, 27), date(2027, 3, 28)])
def test_service_time_and_ts_round_trip(day):
    t0 = datetime(day.year, day.month, day.day, 4).timestamp()
    for ts in np.arange(t0, t0 + 24 * H, 600.0):
        start, secs = service_time(float(ts))
        assert _ts(start, secs) == pytest.approx(ts)


def test_planned_cercanias_times_on_the_autumn_change_day_are_the_timetable_on_the_clock():
    """Before the fix every timetabled time on 2026-10-25 came out an hour early."""
    from madridsim.routing.model import get_model

    dep = _wall(2026, 10, 25, 8, 30)
    start, _ = service_time(dep)
    model = get_model(start.date())
    res = planner.plan(40.4066, -3.6896, 40.4473, -3.6922, dep, runs=50)  # Atocha -> Nuevos Ministerios
    legs = [l for it in res["itineraries"] for l in it["legs"] if l["type"] == "ride" and l.get("kind") == "timetable"]
    if not legs:
        pytest.skip("no timetabled option planned")
    gtfs = {d for r in model.routes if hasattr(r, "trips") for _, _, deps in r.trips for d in deps}
    for leg in legs:
        for d, _ in leg["departures"] + leg["earlier_departures"]:
            secs = d - start.timestamp()
            assert secs in gtfs
            wall = datetime.fromtimestamp(d)
            assert wall.hour * H + wall.minute * 60 + wall.second == secs  # GTFS hh:mm:ss is the clock's


# ---------- late timetabled trains in the simulation ----------

T = datetime(2026, 10, 23, 9, 0).timestamp()


@dataclass
class _Late(Distributions):
    """Lateness by scheduled departure time: {scheduled ts: (p on time, mean lateness)}."""
    by_dep: dict = None

    def lateness(self, mode, ts=None, line=None):
        return self.by_dep.get(ts, (1.0, 0.0))


def _leg(listed, earlier=()):
    return {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C4", "depart": listed[0][0],
            "departures": list(listed), "earlier_departures": list(earlier)}


def _sim(legs, dists, runs=4000, arrive_by=T + 15 * 60):
    dists.ride_sd["cercanias"] = 0.0  # rides take their scheduled time
    return simulate(legs, T, dists, runs=runs, arrive_by=arrive_by)


def test_a_late_train_scheduled_before_you_arrive_can_be_caught():
    early, listed = (T - 300, T + 600), (T + 900, T + 1500)
    always_late = _Late(by_dep={T - 300: (0.0, 600.0)})
    # arriving before the listed train does (T + 1500) means taking the early one: Exp(600 s) late, it is still in
    # when 300 s late or more, and gets you there in time when under 900 s late
    with_early = _sim([_leg([listed], [early])], always_late, arrive_by=T + 1499)
    without = _sim([_leg([listed])], always_late, arrive_by=T + 1499)
    assert with_early["on_time"] == pytest.approx(np.exp(-0.5) - np.exp(-899 / 600), abs=0.03)
    assert without["on_time"] == 0.0
    assert with_early["missed_last_listed"] == 0.0


def test_a_train_that_left_before_you_arrive_is_missed():
    early, listed = (T - 300, T + 600), (T + 900, T + 1500)
    on_time = _Late(by_dep={})
    r = _sim([_leg([listed], [early])], on_time)
    assert r["on_time"] == 0.0 and r["p50"] == pytest.approx(25.0, abs=0.05)
    assert r["missed_last_listed"] == 0.0


def test_the_first_train_to_actually_leave_is_taken_not_the_first_scheduled():
    """A is due first but runs 20 min late; B, due a minute later, is on time and overtakes it."""
    a, b = (T + 60, T + 600), (T + 120, T + 660)
    r = _sim([_leg([a, b])], _Late(by_dep={T + 60: (0.0, 1200.0)}))
    assert r["p50"] == pytest.approx(11.0, abs=0.05)  # B: leaves +2 min, arrives +11 min
    assert r["missed_last_listed"] == 0.0


def test_missed_last_listed_still_counts_runs_with_no_train_left():
    listed = [(T - 30, T + 600)]  # leaves before you're there (you're there at T, it's on time)
    r = _sim([_leg(listed)], _Late(by_dep={}))
    assert r["missed_last_listed"] == 1.0
