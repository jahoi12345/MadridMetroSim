from datetime import date, datetime

import pytest

from madridsim import config
from madridsim.routing import night
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop, TripRoute
from madridsim.routing.planner import service_day_start

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")


def _model(day: str):
    stops = {s: Stop(s, s, 40.0, -3.0, "metro", "1", s, [(40.0, -3.0, "exit")], [(6 * 3600, 25 * 3600 + 1800)]) for s in "ABC"}
    stops["X"] = Stop("X", "X", 40.0, -3.0, "cercanias")
    stops["Y"] = Stop("Y", "Y", 40.0, -3.0, "cercanias")
    m1 = FreqRoute("m1", "metro", "1", "#f00", "#fff", "C", ["A", "B", "C"],
                   [FreqBand(6 * 3600, 24 * 3600, 450, [0, 120, 240]), FreqBand(24 * 3600, 26 * 3600, 900, [0, 120, 240])])
    m6 = FreqRoute("m6", "metro", "6", "#999", "#fff", "Andén 1", ["A", "B", "C"],
                   [FreqBand(6 * 3600, 22 * 3600, 300, [0, 120, 240]), FreqBand(22 * 3600, 26 * 3600, 450, [0, 120, 240])],
                   circular="clockwise")
    c = TripRoute("c", "cercanias", "C4a", "#00f", "#fff", "Y", ["X", "Y"],
                  [("t1", [23 * 3600, 23 * 3600 + 600], [23 * 3600, 23 * 3600 + 600]),
                   ("t2", [23.75 * 3600, 23.75 * 3600 + 600], [23.75 * 3600, 23.75 * 3600 + 600])])
    c2 = TripRoute("c2", "cercanias", "C4b", "#00f", "#fff", "Y", ["X", "Y"], [("t3", [24.25 * 3600, 24.4 * 3600], [24.25 * 3600, 24.4 * 3600])])
    routes = [m1, m6, c, c2]
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    return Model(day, "weekday", stops, routes, by_stop, {}, [])


def test_clip_ends_the_metro_at_0130_and_line_6_early_on_sunday_to_thursday_nights():
    thu = night.clip(_model("2026-11-12"))
    assert thu.routes[0].bands[-1].end == 25.5 * 3600  # 01:30, not the GTFS's 02:00
    assert thu.routes[1].bands[-1].end == 23 * 3600 and len(thu.routes[1].bands) == 2  # Line 6, a Thursday night
    fri = night.clip(_model("2026-11-13"))
    assert fri.routes[1].bands[-1].end == 25.5 * 3600  # Friday night: as usual
    assert night.clip(_model("2027-01-14")).routes[1].bands[-1].end == 25.5 * 3600  # the closure ends with 2026
    m = _model("2026-11-12")
    assert night.clip(m) is night.clip(m)  # cached per model


def test_last_departures():
    m = night.clip(_model("2026-11-13"))
    leg = {"mode": "metro", "line": "1", "from_stop": "B", "to_stop": "C"}
    assert night.last_departure_s(m, leg) == 25.5 * 3600 + 120
    # entering from the street: the entrance closes at 01:30, plus the walk in
    assert night.last_departure_s(m, {**leg, "entry_s": 60}, from_street=True) == 25.5 * 3600 + 60
    # a timetabled ride: any line's train between the two stops (C4a's last is 23:45, C4b's 00:15)
    assert night.last_departure_s(m, {"mode": "cercanias", "line": "C4a", "from_stop": "X", "to_stop": "Y"}) == 24.25 * 3600


def _ride(mid, line, a, b, ready_h, mode="metro", **kw):
    t = mid.timestamp() + ready_h * 3600
    return {"type": "ride", "mode": mode, "line": line, "from_stop": a, "to_stop": b, "from": a, "to": b,
            "ready": t, "depart": t + 60, "arrive": t + 400, **kw}


def test_annotate_flags_a_last_train_at_risk_and_penalizes_it():
    m = night.clip(_model("2026-11-13"))
    mid = service_day_start(date(2026, 11, 13))
    it = {"legs": [{"type": "walk", "entry_s": 60}, _ride(mid, "1", "A", "C", 25.4)], "sim": {"p50": 30, "p90": 38}}
    night.annotate(it, m, mid)
    lt = it["legs"][1]["last_train"]
    assert lt["level"] == "risk" and lt["margin_min"] == 6.0 and lt["at"] == mid.timestamp() + 25.5 * 3600
    assert it["last_train_risk"]["line"] == "1" and it["context_penalty_min"] == night.RISK_PENALTY_MIN
    early = {"legs": [{"type": "walk"}, _ride(mid, "1", "A", "C", 18)], "sim": {"p50": 30, "p90": 38}}
    night.annotate(early, m, mid)
    assert "last_train" not in early["legs"][1] and "last_train_risk" not in early


def test_service_notes_say_when_the_metro_reopens():
    m = _model("2026-11-13")
    mid = service_day_start(date(2026, 11, 13))
    bus = {"legs": [{"type": "ride", "mode": "emt", "line": "N26"}]}
    late = night.service_notes(m, mid, 26.5 * 3600, [bus])
    assert late[0]["kind"] == "metro_closed" and datetime.fromtimestamp(late[0]["reopens"]).strftime("%H:%M") == "06:00"
    assert "Búho" in late[0]["text"]
    assert night.service_notes(m, mid, 24 * 3600, [])[0]["kind"] == "metro_closing"
    assert night.service_notes(m, mid, 18 * 3600, []) == []
    sixline = {"legs": [{"type": "ride", "mode": "metro", "line": "6"}]}
    thu = night.service_notes(_model("2026-11-12"), service_day_start(date(2026, 11, 12)), 22.5 * 3600, [sixline])
    assert [n["kind"] for n in thu] == ["line_closure"] and "23:00" in thu[0]["text"]


def test_drop_closed_removes_a_loop_ride_after_closing():
    mid = service_day_start(date(2026, 11, 12))
    ok = {"legs": [_ride(mid, "6", "A", "B", 22.9, circular="clockwise")]}
    late = {"legs": [_ride(mid, "6", "A", "B", 23.2, circular="clockwise")]}
    assert night.drop_closed([ok, late], mid) == [ok]


@needs_gtfs
def test_after_the_metro_closes_plans_use_night_buses():
    from madridsim.routing.planner import plan
    r = plan(40.4169, -3.7035, 40.4505, -3.6904, datetime(2026, 11, 14, 2, 30).timestamp(), runs=200)  # Sol -> Bernabéu
    rides = [l for it in r["itineraries"] for l in it["legs"] if l["type"] == "ride"]
    assert rides and all(l["mode"] != "metro" for l in rides)
    assert any(l["line"].startswith("N") for l in rides)
    assert r["service_notes"][0]["kind"] == "metro_closed"
    # 04:40 is the new service day, but the night buses are in the previous day's timetable
    r = plan(40.4169, -3.7035, 40.4505, -3.6904, datetime(2026, 11, 14, 4, 40).timestamp(), runs=200)
    assert any(l["line"].startswith("N") for it in r["itineraries"] for l in it["legs"] if l["type"] == "ride")


@needs_gtfs
def test_line_6_after_23_on_a_sunday_night_but_not_on_a_friday():
    from madridsim.routing.planner import plan
    # Cuatro Caminos -> Legazpi
    o, d = (40.4470, -3.7039), (40.3913, -3.6950)
    sun = plan(*o, *d, datetime(2026, 11, 15, 23, 20).timestamp(), runs=200)
    assert not any(l["type"] == "ride" and l["mode"] == "metro" and l["line"] == "6" and l["depart"] > datetime(2026, 11, 15, 23, 0).timestamp()
                   for it in sun["itineraries"] for l in it["legs"])
    fri = plan(*o, *d, datetime(2026, 11, 13, 23, 20).timestamp(), runs=200)
    assert any(l["type"] == "ride" and l["line"] == "6" for it in fri["itineraries"] for l in it["legs"])


def test_last_cercanias_train_listed_after_midnight_under_the_next_date(monkeypatch):
    from madridsim.routing import model as model_mod
    today = night.clip(_model("2026-11-13"))
    tomorrow = _model("2026-11-14")
    tomorrow.routes[2].trips.append(("t0", [0.75 * 3600, 0.9 * 3600], [0.75 * 3600, 0.9 * 3600]))  # 00:45
    monkeypatch.setattr(model_mod, "get_model", lambda day: tomorrow)
    leg = {"mode": "cercanias", "line": "C4a", "from_stop": "X", "to_stop": "Y"}
    assert night.last_departure_s(today, leg) == 24.75 * 3600  # 00:45 the next morning (not C4b's 00:15)


def test_a_section_where_trains_change_waits_for_the_trunks_last_train():
    """Line 9: the TFM section from Puerta de Arganda keeps running for the last trunk train (left its terminus at
    01:30), not just to the GTFS's 02:00 band end (Moncloa -> Arganda at 00:50 found nothing)."""
    stops = {s: Stop(s, s, 40.0, -3.0, "metro", "9", s) for s in ("P", "Q", "PA", "A")}
    trunk = FreqRoute("t", "metro", "9", "#f0f", "#fff", "PA", ["P", "Q", "PA"],
                      [FreqBand(6 * 3600, 26 * 3600, 900, [0, 1200, 2400])], topo="9:X", topo_start=0)
    tfm = FreqRoute("s", "metro", "9", "#f0f", "#fff", "A", ["PA", "A"],
                    [FreqBand(6 * 3600, 26 * 3600, 1350, [0, 1200])], topo="9:X", topo_start=2)
    routes = [trunk, tfm]
    by_stop = {}
    for ri, r in enumerate(routes):
        for pos, s in enumerate(r.stops):
            by_stop.setdefault(s, []).append((ri, pos))
    m = night.clip(Model("2026-11-12", "weekday", stops, routes, by_stop, {}, []))
    assert m.routes[0].bands[-1].end == 25.5 * 3600
    last_in = 25.5 * 3600 + 2400  # the trunk's last train reaches PA at 02:10
    assert m.routes[1].bands[-1].end == last_in + night.SECTION_CHANGE_S + 1350 / 2
    leg = {"mode": "metro", "line": "9", "from_stop": "PA", "to_stop": "A"}
    assert night.last_departure_s(m, leg) == last_in + night.SECTION_CHANGE_S


def test_moncloa_to_arganda_after_midnight_on_a_thursday_night():
    from madridsim.routing.planner import plan
    if not (config.GTFS_DIR / "emt" / "trips.txt").exists():
        pytest.skip("needs downloaded GTFS")
    r = plan(40.4352, -3.7190, 40.3006, -3.4467, datetime(2026, 11, 13, 0, 50).timestamp(), runs=200)
    assert r["itineraries"] and all("9" in it["summary"] for it in r["itineraries"])
