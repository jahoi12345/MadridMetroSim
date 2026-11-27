import math
from datetime import date, datetime, time as clock, timedelta

import pytest

from madridsim.analysis import ride_times
from madridsim.analysis.coverage import day_type
from madridsim.analysis.ride_times import cercanias_rides, emt_rides, follow_trains, planned_between
from madridsim.logger import store
from madridsim.routing.montecarlo import Distributions


def test_follow_trains_links_each_train_to_its_arrival_one_hop_later():
    hops = [100.0, 100.0]
    times = {0: [0.0, 300.0, 600.0], 1: [110.0, 390.0, 700.0], 2: [205.0, 500.0, 820.0]}
    chains = follow_trains(times, hops)
    assert sorted(chains) == [[(0, 0.0), (1, 110.0), (2, 205.0)], [(0, 300.0), (1, 390.0), (2, 500.0)],
                              [(0, 600.0), (1, 700.0), (2, 820.0)]]


def test_follow_trains_does_not_link_across_a_missed_arrival():
    # Station 1 missed the train of 300: the 390 arrival there belongs to the train after (seen at 0 at 330).
    hops = [60.0]
    times = {0: [0.0, 300.0, 330.0], 1: [60.0, 390.0]}
    assert sorted(follow_trains(times, hops)) == [[(0, 0.0), (1, 60.0)], [(0, 330.0), (1, 390.0)]]
    assert follow_trains({0: [0.0], 1: [400.0]}, [100.0]) == []  # 5 min off schedule: not the same train


def test_cercanias_ride_time_is_the_planned_time_plus_the_delay_gained():
    stops = [{"trip_id": "T1", "day": 1, "scheduled": 0.0, "delay_s": 60},
             {"trip_id": "T1", "day": 1, "scheduled": 600.0, "delay_s": 180},
             {"trip_id": "T1", "day": 1, "scheduled": 1500.0, "delay_s": 120},
             {"trip_id": "T1", "day": 1, "scheduled": 1600.0, "delay_s": -80000}]  # a wrong-day match: ignored
    rides = cercanias_rides(stops, {"T1": "C4a"})
    got = {(r["planned_s"], r["actual_s"]) for r in rides}
    assert got == {(600.0, 720.0), (1500.0, 1560.0), (900.0, 840.0)}
    assert {r["line"] for r in rides} == {"C4a"} and {r["run"] for r in rides} == {("T1", 1)}


def _ts(hour, minute=0):
    day = next(d for d in (date.today() - timedelta(days=i) for i in range(1, 14)) if day_type(d) == "weekday")
    return datetime.combine(day, clock(hour, minute)).timestamp()


def test_emt_rides_pair_one_buss_arrivals_at_two_stops(monkeypatch):
    monkeypatch.setattr(ride_times, "_services", lambda day: {"LA"})
    offsets = {("27", "A", "B"): [("LA", 0, 86400 * 2, 600.0)], ("27", "B", "A"): [("LA", 0, 86400 * 2, 500.0)]}
    t = _ts(8)
    arrivals = [{"line": "27", "bus_id": "1", "stop_id": "A", "arrived_at": t},
                {"line": "27", "bus_id": "1", "stop_id": "B", "arrived_at": t + 720},
                {"line": "27", "bus_id": "1", "stop_id": "A", "arrived_at": t + 1200},  # back: a new run
                {"line": "27", "bus_id": "2", "stop_id": "B", "arrived_at": t + 300}]  # another bus
    rides = emt_rides(arrivals, offsets)
    assert [(r["planned_s"], r["actual_s"]) for r in rides] == [(600.0, 720.0)]
    assert rides[0]["log_ratio"] == pytest.approx(math.log(1.2))


def test_emt_planned_time_follows_the_trip_running_at_that_hour(monkeypatch):
    monkeypatch.setattr(ride_times, "_services", lambda day: {"LA"})
    options = [("LA", 7 * 3600, 8 * 3600, 600.0), ("LA", 8 * 3600, 9 * 3600, 900.0), ("FE", 8 * 3600, 9 * 3600, 300.0)]
    assert planned_between(options, _ts(8, 30)) == 900.0  # the weekday trip of that hour
    assert planned_between(options, _ts(12)) == 750.0  # no trip at noon: that day's median
    assert planned_between([], _ts(12)) is None


def test_from_db_measures_emt_irregularity(tmp_path):
    conn = store.connect(tmp_path / "t.sqlite")
    t0 = _ts(8)
    for i in range(int(4 * 3600 / 3.7)):
        store.record_poll(conn, "emt", t0 + i * 3.7, True, 200, 3)
    polls = [t0 + k * 60.0 for k in range(240)]
    arrive, rows, b = t0 + 900, [], 0
    while arrive < t0 + 4 * 3600 - 300:  # gaps of 6 and 14 min, alternating: CV 0.4
        for p in polls:
            if arrive - 900 <= p < arrive:
                rows.append((0, p, "S1", "27", "PLAZA CASTILLA", str(b), int(arrive - p), 500, None, None))
        arrive += 360 if b % 2 else 840
        b += 1
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    d = Distributions.from_db(conn, min_samples=1, until_ts=t0 + 5 * 3600)
    assert d.line_gap_cv[("emt", "27")] == pytest.approx(0.4, abs=0.08)
    assert d.gap_cv["emt"] == pytest.approx(0.4, abs=0.08)  # the only line measured sets the mode's figure
    assert "EMT bus irregularity measured on" in d.notes[0]


def test_metro_ride_spread_is_measured_around_the_planners_hop_times(monkeypatch):
    """With the measured hop times (routing/measured.py) a ride's planned time is theirs, so a timetable that's
    off isn't counted as spread."""
    from madridsim.trains import Route

    stations = ["A", "B", "C", "D", "E"]
    route = Route("1:E", "1", "metro", "E", False, stations, stations, [0.0, 120.0, 240.0, 360.0, 480.0])
    monkeypatch.setattr("madridsim.trains.load_routes", lambda: {"1:E": route})
    t0 = datetime(2026, 10, 22, 9, 0).timestamp()
    recs = [{"line": "1", "station_name": s, "destination": "E", "platform": "1", "arrived_at": t0 + k * 600 + i * 150.0}
            for k in range(3) for i, s in enumerate(stations)]  # every hop 150 s, scheduled 120
    timetable = {r["planned_s"] for r in ride_times.metro_rides(recs)}
    assert timetable == {360.0}  # A -> D, the only span (3 stations) that fits
    info = {"1:E": {"n": 4, "hops": {str(i): {"all": [99, 150.0, 3]} for i in range(4)}}}
    rides = ride_times.metro_rides(recs, info)
    assert {r["planned_s"] for r in rides} == {450.0} and all(r["log_ratio"] == 0.0 for r in rides)


def test_follow_trains_ends_a_chain_on_the_trains_arriving_at_a_section_break():
    from madridsim.analysis.ride_times import INTO

    hops = [60.0, 60.0, 60.0]
    # station 2 is a break: trains arrive there at 120 (they turn back), others leave it at 150
    times = {0: [0.0], 1: [60.0], (INTO, 2): [120.0], 2: [150.0], 3: [210.0]}
    assert follow_trains(times, hops) == [[(0, 0.0), (1, 60.0), (2, 150.0), (3, 210.0)]]  # one train: wrongly
    assert sorted(follow_trains(times, hops, breaks=[2])) == [[(0, 0.0), (1, 60.0), (2, 120.0)], [(2, 150.0), (3, 210.0)]]
