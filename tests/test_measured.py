import time
from datetime import datetime

import pytest

from madridsim import config
from madridsim.routing import measured
from madridsim.routing.measured import MIN_DAYS, MIN_GAPS, adjust, gap_sums, window_mean
from madridsim.routing.measured import current as REAL_CURRENT  # conftest swaps measured.current per test
from madridsim.routing.model import FreqBand, FreqRoute, Model

# Line 1 has published headways; Line 3 has none (the Metro GTFS lacks it), so the model assumes them.
PEAK, MIDDAY = (7 * 3600, 10 * 3600), (10 * 3600, 17 * 3600)


def _route(line, mode="metro"):
    bands = [FreqBand(*PEAK, 240.0, [0.0, 120.0]), FreqBand(*MIDDAY, 360.0, [0.0, 120.0])]
    return FreqRoute(f"{mode}:{line}", mode, line, "#000000", "#ffffff", "X", ["a", "b"], bands)


def _model(*routes, day_type="weekday"):
    return Model("2026-10-22", day_type, {}, list(routes), {}, {}, [])


def _logged(line, window, days, gap_s, per_slot=5, day_type="weekday"):
    """Gaps of gap_s seconds, per_slot in every 5-minute slot of the window on each of `days` days."""
    cells = {}
    for slot in range(window[0] // 300, window[1] // 300):
        cells[f"{day_type}|{line}|{slot}"] = {f"2026-10-{20 + d}": [per_slot, per_slot * gap_s] for d in range(days)}
    return {"built_at": 1.0, "cells": cells}


def _headways(model):
    return [b.headway for b in model.routes[0].bands]


def test_assumed_line_takes_the_logged_headway_after_one_day():
    model = _model(_route("3"))
    got = adjust(model, _logged("3", PEAK, days=1, gap_s=200.0))
    assert _headways(got) == [200.0, 360.0]  # the window without logs keeps its assumed headway


def _with_other_days(snapshot, days):
    """The snapshot plus another line's gaps on `days` days: the window has logged that many days of the type."""
    other = _logged("2", MIDDAY, days=days, gap_s=300.0)["cells"]
    return {**snapshot, "cells": {**snapshot["cells"], **other}}


def test_published_line_needs_gaps_from_several_days():
    model = _model(_route("1"))
    few = _with_other_days(_logged("1", PEAK, days=MIN_DAYS - 1, gap_s=200.0), MIN_DAYS)
    assert _headways(adjust(model, few)) == [240.0, 360.0]
    assert _headways(adjust(model, _logged("1", PEAK, days=MIN_DAYS, gap_s=200.0))) == [200.0, 360.0]


def test_a_day_type_the_window_holds_twice_needs_both_days(monkeypatch):
    # 14 days hold two Fridays, Saturdays and Sundays: MIN_DAYS = 3 of them never came, and those days ran on the
    # published headway (up to ~9% longer than the trains) until 2026-11-11
    saturday = _model(_route("1"), day_type="saturday")
    both = _logged("1", PEAK, days=2, gap_s=200.0, day_type="saturday")
    assert measured.logged_days(both["cells"]) == {"saturday": 2}
    assert _headways(adjust(saturday, both)) == [200.0, 360.0]
    one_of_two = _with_other_days(_logged("1", PEAK, days=1, gap_s=200.0, day_type="saturday"), 0)
    one_of_two["cells"].update(_logged("2", MIDDAY, days=2, gap_s=300.0, day_type="saturday")["cells"])
    assert _headways(adjust(saturday, one_of_two)) == [240.0, 360.0]  # the other Saturday logged no Line 1 gaps
    monkeypatch.setattr(measured, "ADAPTIVE_MIN_DAYS", False)
    measured._adjusted.clear()
    assert _headways(adjust(saturday, both)) == [240.0, 360.0]  # the rollback: MIN_DAYS whatever the window holds


def test_days_needed():
    assert measured.days_needed(True, 8) == MIN_DAYS
    assert measured.days_needed(True, 2) == 2
    assert measured.days_needed(True, 0) == 1
    assert measured.days_needed(False, 8) == measured.MIN_DAYS_ASSUMED


def test_a_window_with_too_few_gaps_keeps_its_headway():
    few = _logged("3", PEAK, days=1, gap_s=200.0, per_slot=1)  # 36 gaps in the window
    assert 36 < MIN_GAPS
    assert _headways(adjust(_model(_route("3")), few)) == [240.0, 360.0]


def test_only_the_same_day_type_counts():
    saturday = _model(_route("3"), day_type="saturday")
    assert _headways(adjust(saturday, _logged("3", PEAK, days=1, gap_s=200.0))) == [240.0, 360.0]


def test_other_modes_and_other_lines_are_left_alone():
    model = _model(_route("3", mode="emt"), _route("5"))
    got = adjust(model, _logged("3", PEAK, days=1, gap_s=200.0))
    assert got.routes[0] is model.routes[0] and got.routes[1] is not None
    assert [b.headway for b in got.routes[1].bands] == [240.0, 360.0]


def test_the_model_it_was_given_is_not_changed():
    model = _model(_route("3"))
    got = adjust(model, _logged("3", PEAK, days=1, gap_s=200.0))
    assert got is not model and _headways(model) == [240.0, 360.0]
    assert got.routes_by_stop is model.routes_by_stop  # the rest of the model is shared, not copied


def test_the_plan_says_which_lines_are_measured():
    got = adjust(_model(_route("3")), _logged("3", PEAK, days=1, gap_s=200.0))
    assert got.assumptions == ["Metro headways measured from logged arrivals in 1 of 2 line/time windows (lines 3); "
                               "the others use the published ones"]


def test_nothing_logged_returns_the_same_model():
    model = _model(_route("3"))
    assert adjust(model, {"built_at": 1.0, "cells": {}}) is model


def test_window_mean_counts_whole_slots_only():
    cells = {"weekday|3|83": {"2026-10-22": [10, 10 * 100.0]},  # 06:55-07:00, before the window
             "weekday|3|84": {"2026-10-22": [10, 10 * 200.0]},  # 07:00-07:05
             "weekday|3|89": {"2026-10-22": [10, 10 * 400.0]},  # 07:25-07:30
             "weekday|3|90": {"2026-10-22": [10, 10 * 900.0]}}  # 07:30-07:35, after it
    assert window_mean(cells, "weekday", "3", 7 * 3600, 7.5 * 3600) == (300.0, 20, 1)
    assert window_mean(cells, "weekday", "3", 12 * 3600, 13 * 3600) is None


def test_a_gap_belongs_to_the_slot_and_day_of_its_middle():
    morning = {"line": "3", "arrived_at": datetime(2026, 10, 22, 8, 10).timestamp(), "headway_s": 240.0}
    # 00:30 on the 23rd is still the 22nd's service day, 24:25 at the gap's middle
    night = {"line": "3", "arrived_at": datetime(2026, 10, 23, 0, 30).timestamp(), "headway_s": 600.0}
    assert gap_sums([morning, night]) == {
        "weekday|3|97": {"2026-10-22": [1, 240.0]},  # 08:08 is 29,280 s into the day
        "weekday|3|293": {"2026-10-22": [1, 600.0]},  # 24:25 is 87,900 s
    }


def test_a_failed_refresh_does_not_freeze_the_measured_headways(tmp_path, monkeypatch):
    from madridsim.logger import store

    db = tmp_path / "logger.sqlite"
    db.write_bytes(b"")
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(measured, "SNAPSHOT", tmp_path / "measured.json")

    def boom(**k):
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(store, "connect", boom)
    monkeypatch.setitem(measured._state, "snapshot", {"built_at": 0.0, "cells": {}})
    monkeypatch.setitem(measured._state, "refreshing", True)
    monkeypatch.setitem(measured._state, "failed_at", None)
    with pytest.raises(RuntimeError):
        measured._refresh()
    assert measured._state["refreshing"] is False and measured._state["failed_at"]  # was stuck True for good
    started = []
    monkeypatch.setattr(measured, "_refresh_quietly", lambda: started.append(1))
    REAL_CURRENT()  # stale, but it failed just now: not again yet
    assert started == []
    measured._state["failed_at"] = time.time() - measured.RETRY_S - 1
    REAL_CURRENT()
    for _ in range(100):
        if started:
            break
        time.sleep(0.01)
    assert started == [1]


# ---------- measured hop (ride) times ----------

from madridsim.routing.measured import HOP_MIN_DAYS, HOP_MIN_SAMPLES, hop_times, measured_offsets  # noqa: E402
from madridsim.trains import Route  # noqa: E402

STATIONS = ["A", "B", "C", "D", "E"]


def _trains_route():
    """Line 1 towards E, scheduled 120 s between stations."""
    return Route("1:E", "1", "metro", "E", False, STATIONS, STATIONS, [0.0, 120.0, 240.0, 360.0, 480.0])


def _arrivals(hops, days=2, per_day=60, start_hour=8, every=300, skip_last=True):
    """Trains every `every` s from start_hour on `days` days, running the given hop times; E (a terminus)
    has no board when skip_last."""
    recs = []
    for d in range(days):
        t0 = datetime(2026, 10, 22 + d, start_hour, 0).timestamp()
        for k in range(per_day):
            t = t0 + k * every
            for i, name in enumerate(STATIONS[:-1] if skip_last else STATIONS):
                recs.append({"line": "1", "station_name": name, "destination": "E", "platform": "1", "arrived_at": t})
                if i < len(hops):
                    t += hops[i]
    return recs


def test_hop_times_measures_each_hop_even_far_off_the_schedule():
    # B -> C runs 100 s over the schedule: matched on the schedule alone it's outside the 120 s window half the
    # time; the second pass, centred on the first one's median, still times it
    got = hop_times(_arrivals([150.0, 220.0, 90.0]), routes={"1:E": _trains_route()})
    info = got["1:E"]
    assert info["n"] == 4
    assert info["hops"]["0"]["day"] == [120, 150.0, 2] and info["hops"]["0"]["all"] == [120, 150.0, 2]
    assert info["hops"]["1"]["day"][1] == 220.0 and info["hops"]["2"]["day"][1] == 90.0
    assert "late" not in info["hops"]["0"] and "3" not in info["hops"]  # nothing late; E has no board


def test_hop_times_splits_late_trains_and_drops_implausible_hops():
    day = _arrivals([150.0, 120.0, 120.0])
    late = _arrivals([100.0, 120.0, 120.0], start_hour=22, per_day=20)  # 22:00-23:40
    got = hop_times(day + late, routes={"1:E": _trains_route()})["1:E"]["hops"]["0"]
    assert got["day"][1] == 150.0 and got["late"][1] == 100.0 and got["all"][0] == 160
    short = _trains_route()
    short.cum_s = [0.0, 60.0, 180.0, 300.0, 420.0]  # A -> B scheduled at 60 s
    far = hop_times(_arrivals([170.0, 120.0, 120.0], every=900), routes={"1:E": short})["1:E"]["hops"]
    assert "0" not in far and far["1"]["day"][1] == 120.0  # 2.8x the schedule: a mismatch, not a hop


def _hop_snapshot(day=(150.0, 2), late=None, n=HOP_MIN_SAMPLES, days=HOP_MIN_DAYS):
    stats = {"day": [n, day[0], day[1] if len(day) > 1 else days], "all": [n, day[0], days]}
    if late:
        stats["late"] = [n, late, days]
    return {"built_at": 1.0, "cells": {}, "hops": {"1:E": {"n": 1, "hops": {"0": stats}}}}


def _metro_route(bands):
    return FreqRoute("metro:1:E", "metro", "1", "#000000", "#ffffff", "E", ["a", "b"], bands)


def test_metro_rides_take_the_measured_hop_times():
    model = _model(_metro_route([FreqBand(*PEAK, 240.0, [0.0, 120.0]), FreqBand(22 * 3600, 24 * 3600, 600.0, [0.0, 120.0])]))
    got = adjust(model, _hop_snapshot(day=(150.0,), late=100.0))
    assert [b.offsets for b in got.routes[0].bands] == [[0.0, 150.0], [0.0, 100.0]]
    assert [b.headway for b in got.routes[0].bands] == [240.0, 600.0]  # no gaps logged: headways as published
    assert got.assumptions[-1].startswith("Metro ride times measured from logged trains on 2 of 2")
    assert [b.offsets for b in model.routes[0].bands] == [[0.0, 120.0], [0.0, 120.0]]  # the cached model untouched


def test_a_hop_timed_on_too_few_trains_or_days_keeps_the_timetable():
    model = _model(_metro_route([FreqBand(*PEAK, 240.0, [0.0, 120.0])]))
    for snap in (_hop_snapshot(n=HOP_MIN_SAMPLES - 1), _hop_snapshot(day=(150.0, HOP_MIN_DAYS - 1), days=HOP_MIN_DAYS - 1)):
        assert adjust(model, snap).routes[0].bands[0].offsets == [0.0, 120.0]


def test_hop_times_can_be_switched_off(monkeypatch):
    model = _model(_metro_route([FreqBand(*PEAK, 240.0, [0.0, 120.0])]))
    monkeypatch.setattr(measured, "USE_HOP_TIMES", False)
    assert adjust(model, _hop_snapshot()) is model


def test_a_loops_second_lap_repeats_the_measured_hops():
    info = {"n": 2, "hops": {"0": {"all": [99, 100.0, 3]}}}  # hop 1 not measured
    assert measured_offsets([0.0, 120.0, 300.0, 420.0, 600.0], info, "day") == ([0.0, 100.0, 280.0, 380.0, 560.0], 2)


def test_a_snapshot_from_before_hop_times_is_refreshed(monkeypatch):
    monkeypatch.setitem(measured._state, "snapshot", {"built_at": time.time(), "cells": {}})  # fresh, but no hops
    monkeypatch.setitem(measured._state, "refreshing", False)
    monkeypatch.setitem(measured._state, "failed_at", None)
    started = []
    monkeypatch.setattr(measured, "_refresh_quietly", lambda: started.append(1))
    REAL_CURRENT()
    for _ in range(100):
        if started:
            break
        time.sleep(0.01)
    assert started == [1]


def test_a_snapshot_built_by_an_older_measurement_is_refreshed_at_once(monkeypatch):
    # a deploy changing how hops are measured: the file on disk is fresh but the old code built it
    fresh_old = {"built_at": time.time(), "cells": {}, "hops": {}, "version": measured.SNAPSHOT_VERSION - 1}
    for snapshot, expected in ((fresh_old, [1]), ({**fresh_old, "version": measured.SNAPSHOT_VERSION}, [])):
        monkeypatch.setitem(measured._state, "snapshot", snapshot)
        monkeypatch.setitem(measured._state, "refreshing", False)
        monkeypatch.setitem(measured._state, "failed_at", None)
        started = []
        monkeypatch.setattr(measured, "_refresh_quietly", lambda: started.append(1))
        assert REAL_CURRENT() is snapshot  # the old figures serve while it rebuilds
        for _ in range(50):
            if started:
                break
            time.sleep(0.01)
        assert started == expected


def test_a_long_band_takes_each_half_hours_own_logged_headway(monkeypatch):
    night = (22 * 3600, 26 * 3600)
    route = FreqRoute("metro:1", "metro", "1", "#000000", "#ffffff", "X", ["a", "b"], [FreqBand(*night, 420.0, [0.0, 120.0])])
    early = _logged("1", (22 * 3600, 25 * 3600), days=MIN_DAYS, gap_s=400.0, per_slot=10)
    late = _logged("1", (25 * 3600, 26 * 3600), days=MIN_DAYS, gap_s=700.0, per_slot=10)
    snapshot = {"built_at": 1.0, "cells": {**early["cells"], **late["cells"]}}
    got = adjust(_model(route), snapshot).routes[0].bands
    # the band's mean, then a piece per half hour where it differs; pieces read gaps half the route time (60 s) on
    assert [(b.start / 3600, b.end / 3600) for b in got][0][0] == 22 and got[-1].end == 26 * 3600
    assert got[0].headway == pytest.approx(400.0) and got[-1].headway == pytest.approx(700.0)
    assert all(a.end == b.start for a, b in zip(got, got[1:]))
    measured._adjusted.clear()
    monkeypatch.setattr(measured, "SUB_BAND_S", None)
    whole = adjust(_model(route), snapshot).routes[0].bands
    assert len(whole) == 1 and 400.0 < whole[0].headway < 700.0  # the rollback: one mean for the band


def test_a_half_hour_with_too_few_gaps_keeps_the_bands_headway():
    route = _route("1")
    got = adjust(_model(route), _logged("1", PEAK, days=MIN_DAYS, gap_s=200.0)).routes[0].bands
    assert [b.headway for b in got] == [200.0, 360.0]  # a whole band of the same gaps stays one band


def _line9_like():
    """A line split at B (a section break, like Puerta de Arganda): P-Q-B trunk trains turn back at B, B-R-S
    trains run the other section. Each direction is one route with the break at index 2."""
    stations = ["P", "Q", "B", "R", "S"]
    out = Route("9:S", "9", "metro", "S", False, stations, stations, [0.0, 100.0, 200.0, 300.0, 400.0], section_breaks=[2])
    back = Route("9:P", "9", "metro", "P", False, stations[::-1], stations[::-1], [0.0, 100.0, 200.0, 300.0, 400.0],
                 section_breaks=[2])
    return {r.id: r for r in (out, back)}


def _break_arrivals(days=2, per_day=60, every=300):
    """Trunk trains P -> Q -> B, 150 s from Q into B, which the B board labelled "P" shows (they leave from it towards
    P); the B board labelled "S" shows the other section's trains, unrelated in time."""
    recs = []
    for d in range(days):
        t0 = datetime(2026, 10, 22 + d, 8, 0).timestamp()
        for k in range(per_day):
            t = t0 + k * every
            recs += [{"line": "9", "station_name": "P", "destination": "S", "platform": "1", "arrived_at": t},
                     {"line": "9", "station_name": "Q", "destination": "S", "platform": "1", "arrived_at": t + 100},
                     {"line": "9", "station_name": "B", "destination": "P", "platform": "2", "arrived_at": t + 250},
                     {"line": "9", "station_name": "B", "destination": "S", "platform": "1", "arrived_at": t + 170},
                     {"line": "9", "station_name": "R", "destination": "S", "platform": "1", "arrived_at": t + 270}]
    return recs


def test_a_break_boards_trains_are_timed_on_the_route_they_arrive_on():
    got = hop_times(_break_arrivals(), routes=_line9_like())["9:S"]["hops"]
    assert got["1"]["day"][1] == pytest.approx(150.0)  # Q -> B: the trunk trains, from the board labelled "P"
    # B -> R: the other section's trains, from the board labelled "S" (they arrived on the other track and leave here)
    assert got["2"]["day"][1] == pytest.approx(100.0)
    # nothing is logged running towards P, so 9:P has no hop: the "P" board's trains are 9:S's arrivals
    assert "9:P" not in hop_times(_break_arrivals(), routes=_line9_like())


def test_a_short_hop_into_a_break_may_run_twice_its_timetable():
    # Montecarmelo -> Tres Olivos: 63 s scheduled, ~130 s logged; within HOP_MAX_OFF_S of the schedule, it counts
    routes = _line9_like()
    for r in routes.values():
        r.cum_s[:] = [0.0, 100.0, 160.0, 260.0, 360.0]
    got = hop_times(_break_arrivals(), routes=routes)["9:S"]["hops"]
    assert got["1"]["day"][1] == pytest.approx(150.0)  # 2.5 x the 60 s scheduled, 90 s over it
