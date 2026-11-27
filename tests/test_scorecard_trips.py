"""The Scorecard panel's view of your trips (analysis/backfill.py trips_view): the colour rule, the overall grade from
your trips only, the planner's routes for a trip, and pinned routes ("I'd take this one" or your own) timed and
replayed with the same backtest.replay on the replayed days, the days stored before the pin and the daily plans."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from madridsim.analysis import backfill as bf
from madridsim.analysis import backtest, commute
from madridsim.analysis import scorecard as sc
from madridsim.logger import store
from madridsim.trains import Route

TZ = commute.TZ
NOW = datetime(2026, 10, 23, 12, 0, tzinfo=TZ).timestamp()  # a Friday, midday
HOME = {"lat": 40.4347, "lon": -3.7191, "name": "Moncloa"}
WORK = {"lat": 40.4243, "lon": -3.6758, "name": "Goya"}
TK = sc.trip_key(HOME["lat"], HOME["lon"], WORK["lat"], WORK["lon"])
REQ = {"from_lat": HOME["lat"], "from_lon": HOME["lon"], "to_lat": WORK["lat"], "to_lon": WORK["lon"],
       "depart": None, "arrive_by": None, "live": None}
L3 = [{"mode": "metro", "line": "3", "from_stop": "M:a|3", "to_stop": "M:b|3"}]
L6 = [{"mode": "metro", "line": "6", "from_stop": "M:a|6", "to_stop": "M:c|6"},
      {"mode": "metro", "line": "4", "from_stop": "M:c|4", "to_stop": "M:b|4"}]


def at(day, hh=8, mm=30):
    return datetime(2026, 10, day, hh, mm, tzinfo=TZ).timestamp()


def _hist(lo=15.0, hi=30.0, peak=20.0, bins=30):
    edges = list(np.linspace(lo, hi, bins + 1))
    mids = [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    return {"counts": [max(1, int(100 - 15 * abs(m - peak))) for m in mids], "edges": [round(e, 2) for e in edges]}


def _legs(depart, rides=L3):
    legs, t = [{"type": "walk", "from": "Start", "to": "Moncloa", "seconds": 60, "depart": depart, "arrive": depart + 60}], depart + 60
    for r in rides:
        legs.append({"type": "ride", **r, "from": r["from_stop"], "to": r["to_stop"], "depart": t + 60, "arrive": t + 600})
        t += 600
    legs.append({"type": "walk", "from": "Goya", "to": "Destination", "seconds": 60, "depart": t, "arrive": t + 60})
    return legs


def _itinerary(depart, p=(18.0, 20.0, 24.0), rides=L3, summary=None):
    legs = _legs(depart, rides)
    return {"legs": legs, "summary": summary or " → ".join(f"Metro {r['line']}" for r in rides),
            "planned": {"depart": depart, "arrive": legs[-1]["arrive"], "minutes": 19.3},
            "sim": {"p10": p[0], "p50": p[1], "p90": p[2], "mean": p[1], "on_time": None,
                    "arrive_p50": depart + p[1] * 60, "arrive_p90": depart + p[2] * 60, "histogram": _hist()}}


def _ok(depart, minutes):
    return {"outcome": "ok", "actual_arrive": depart + minutes * 60, "actual_minutes": minutes, "observed": 1.0,
            "emt_ride_planned": 0, "replay": [{"mode": "metro"}]}


def _day(target, minutes=(21.0,), options=(L3,), pins=()):
    """What compute_day returns: the planner's options (minutes each took) and pinned routes' runs."""
    return {"date": datetime.fromtimestamp(target, TZ).date().isoformat(), "target": target, "cutoff": target - 4 * 3600,
            "training_days": 3, "status": "ok", "depart": target, "service_date": None, "day_type": "weekday",
            "request": {**REQ, "depart": target, "live": False, "runs": 1000, "backfill": {"cutoff": target - 4 * 3600}},
            "itineraries": [_itinerary(target, rides=r) for r in options],
            "outcomes": [(rank, _ok(target, m)) for rank, m in enumerate(minutes)],
            "pins": list(pins)}


def _pin_run(pin_id, target, minutes, rides=L6):
    return {"pin_id": pin_id, "itinerary": _itinerary(target, p=(20.0, 22.0, 26.0), rides=rides), "outcome": _ok(target, minutes)}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "scorecard.sqlite"


@pytest.fixture
def logger_db(tmp_path, monkeypatch):
    """Metro polled every 10 min from Monday 19 October until NOW, except all of Wednesday 21."""
    monkeypatch.setattr(sc.config, "METRO_INTERVAL", 600)
    p = tmp_path / "logger.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(store.SCHEMA)
    ts = [t for t in np.arange(datetime(2026, 10, 19, tzinfo=TZ).timestamp(), NOW, 600)
          if datetime.fromtimestamp(t, TZ).day != 21]
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('metro', ?, 1)", [(float(t),) for t in ts])
    conn.commit()
    conn.close()
    return p


# ---------- the colour rule ----------

@pytest.mark.parametrize("kept,n,colour", [
    (4, 4, "grey"),     # fewer than 5 checked days: "only 4 days so far"
    (0, 4, "grey"),
    (5, 5, "green"), (8, 10, "green"), (9, 10, "green"),
    (7, 10, "amber"), (6, 10, "amber"), (4, 5, "green"), (3, 5, "amber"),
    (5, 10, "red"), (2, 5, "red"), (0, 6, "red"),
])
def test_grade_colours(kept, n, colour):
    assert sc.grade(kept, n) == colour


# ---------- your trips only ----------

def test_the_overall_grade_counts_only_your_trips(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    for day, m in ((19, 21.0), (20, 22.0), (21, 30.0), (22, 21.0), (23, 23.0)):  # 4 of 5 within 24 min
        assert bf.store(_day(at(day), minutes=(m,)), path, now=NOW) == "scored"
    # a one-off plan of the same trip from the Route tab, late: not part of the trip's record
    pid = sc.record("plan", {**REQ, "depart": at(22, 9)}, [_itinerary(at(22, 9))], at(22, 9), served_at=at(22, 9), path=path)
    with sc._write_lock:
        conn = sc.connect(path)
        with conn:
            sc.store_outcomes(conn, pid, [(0, _ok(at(22, 9), 40.0))], NOW)
        conn.close()
    # a trip replayed for the overall record but not on your scorecard (an "auto" job): left out too
    other = _day(at(20, 18), minutes=(40.0,))
    other["request"] = {**other["request"], "to_lat": 40.40, "to_lon": -3.69}
    assert bf.store(other, path, now=NOW) == "scored"
    view = bf.trips_view(path, now=NOW)
    (t,) = view["trips"]
    assert t["record"] == {"n": 5, "kept": 4, "late": 1, "rate": 0.8, "grade": "green", "days": 5, "mean_minutes": 23.4,
                           "mean_p50": 20.0, "mean_p90": 24.0, "longer_than_said": 3.4}
    assert view["overall"]["n"] == 5 and view["overall"]["kept"] == 4 and view["overall"]["grade"] == "green"
    assert view["overall"]["rate"] == 0.8 and view["overall"]["aim"] == 0.9
    assert view["details"]["n"] == 5 and view["details"]["by_source"] == {"history": 5}
    assert set(view["details"]) >= {"inside", "below", "above", "bias_min", "typical_miss_min", "calibration", "by_mode_mix"}
    assert len(t["day_list"]) == 5 and t["day_list"][0]["pick"]["kept"] is True


def test_a_trip_with_few_days_is_grey(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    for day in (20, 22):
        bf.store(_day(at(day), minutes=(30.0,)), path, now=NOW)
    view = bf.trips_view(path, now=NOW)
    assert view["trips"][0]["record"]["grade"] == "grey" and view["overall"]["grade"] == "grey"
    assert view["trips"][0]["record"]["kept"] == 0


def test_the_planners_routes_each_have_a_record(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    bf.store(_day(at(20), minutes=(21.0, 25.0), options=(L3, L6)), path, now=NOW)
    bf.store(_day(at(22), minutes=(30.0, 23.0), options=(L3, L6)), path, now=NOW)
    bf.store(_day(at(23), minutes=(22.0,), options=(L6,)), path, now=NOW)
    (t,) = bf.trips_view(path, now=NOW)["trips"]
    a, b = t["routes"]
    assert a["summary"] == "Metro 3" and a["picked"] == 2 and a["offered"] == 2 and a["usual_pick"]
    assert a["record"]["n"] == 2 and a["record"]["kept"] == 1
    assert b["summary"] == "Metro 6 → Metro 4" and b["picked"] == 1 and b["offered"] == 3 and not b["usual_pick"]
    assert b["record"]["n"] == 3 and b["record"]["kept"] == 2  # 25 > its 24 min promise; 23 and 22 kept
    assert b["rides"] == L6 and b["pin_id"] is None


# ---------- pinned routes ----------

def test_pin_route_needs_a_tracked_trip_and_a_real_route(path):
    with pytest.raises(ValueError, match="isn't on your scorecard"):
        bf.pin_route(TK, L6, path=path, now=NOW)
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    with pytest.raises(ValueError):
        bf.pin_route(TK, [], path=path, now=NOW)
    with pytest.raises(ValueError):
        bf.pin_route(TK, [{"mode": "plane", "line": "1", "from_stop": "a", "to_stop": "b"}], path=path, now=NOW)
    first = bf.pin_route(TK, L6, source="own", summary="Metro 6 → Metro 4", path=path, now=NOW)
    assert first["pin"]["rides"] == L6 and first["job"]["state"] == "queued"
    assert bf.pin_route(TK, L6, path=path, now=NOW)["pin"]["id"] == first["pin"]["id"]  # the same route: the same pin
    bf.pin_route(TK, L3, source="option", path=path, now=NOW)
    bf.pin_route(TK, L3 + L3[:0] + [{"mode": "emt", "line": "21", "from_stop": "E:1", "to_stop": "E:2"}], path=path, now=NOW)
    with pytest.raises(bf.PinLimit):
        bf.pin_route(TK, [{"mode": "emt", "line": "27", "from_stop": "E:1", "to_stop": "E:2"}], path=path, now=NOW)


def test_a_pinned_route_is_replayed_on_old_and_new_days_and_compared_with_our_pick(monkeypatch, logger_db, path):
    monkeypatch.setattr(bf.time, "time", lambda: NOW)
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    bf.store(_day(at(20), minutes=(25.0,)), path, now=NOW)  # stored before the pin: our pick late
    pin = bf.pin_route(TK, L6, source="own", summary="Metro 6 → Metro 4", path=path, now=NOW)["pin"]
    filled, computed = [], []

    def fake_pins(logger, trip, depart, arrive_by, need, replay, runs):
        filled.append((depart, [p["id"] for p in need], replay))
        return {"status": "ok", "pins": [_pin_run(p["id"], depart, 22.0) for p in need]}

    def fake_day(logger, trip, day_iso, target, runs, pins=()):
        computed.append((day_iso, [p["id"] for p in pins]))
        return _day(target, minutes=(21.0,), pins=[_pin_run(p["id"], target, 23.0) for p in pins])

    monkeypatch.setattr(bf, "compute_pins", fake_pins)
    monkeypatch.setattr(bf, "compute_day", fake_day)
    runner = bf.Runner(logger_db, path, executor_factory=lambda: ThreadPoolExecutor(1))
    runner.kick()
    runner.wait(10)
    assert computed == [("2026-10-22", [pin["id"]]), ("2026-10-23", [pin["id"]])]  # new days carry the pin
    assert filled == [(at(20), [pin["id"]], True)]  # the day stored before it is filled in
    (job,) = bf.jobs(path)
    assert job["days_todo"] == job["days_done"] == 3
    assert bf.pins_missing(commute.tracked(path)[0], path) == []
    (t,) = bf.trips_view(path, now=NOW)["trips"]
    (p,) = t["pins"]
    assert p["id"] == pin["id"] and p["source"] == "own" and p["record"]["n"] == 3 and p["record"]["kept"] == 3
    # Tue: yours 22 vs our 25 (faster); Thu and Fri: 23 vs 21 (slower)
    assert p["vs_pick"] == {"days": 3, "faster": 1, "slower": 2, "same": 0, "mean_diff_min": 0.3, "kept_mine": 3, "kept_pick": 2}
    assert t["record"]["n"] == 3  # our pick's record is unchanged by the pin
    assert [r["pin_id"] for r in t["routes"]] == [None]  # the planner never offered it: only in your routes
    assert t["day_list"][0]["pins"] == {pin["id"]: {"kept": True, "minutes": 23.0}}
    # the commute report's "best in hindsight" ignores pinned runs
    rep = commute.report([{"from": HOME, "to": WORK}], days=30, path=path, now=NOW)
    assert all((d.get("hindsight") or {}).get("rank", 0) < sc.PIN_RANK for d in rep["trips"][0]["history"])
    assert rep["trips"][0]["history"]
    # off the trip: its runs go too
    assert bf.unpin(pin["id"], path)["runs_removed"] == 3
    assert bf.trips_view(path, now=NOW)["trips"][0]["pins"] == []


def test_a_pinned_run_that_failed_is_tried_again(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    pin = bf.pin_route(TK, L6, path=path, now=NOW)["pin"]
    bf.store(_day(at(20), pins=[{"pin_id": pin["id"], "itinerary": None, "reason": "error: worker"}]), path, now=NOW)
    bf.store(_day(at(22), pins=[{"pin_id": pin["id"], "itinerary": None, "reason": "not_running"}]), path, now=NOW)
    (trip,) = commute.tracked(path)
    assert [(p["depart"], [x["id"] for x in need]) for p, need in bf.pins_missing(trip, path)] == [(at(20), [pin["id"]])]


def test_remove_trip_removes_its_pins(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    pin = bf.pin_route(TK, L6, path=path, now=NOW)["pin"]
    bf.store(_day(at(20), pins=[_pin_run(pin["id"], at(20), 22.0)]), path, now=NOW)
    assert bf.remove_trip(TK, path)["pins_removed"] == 1
    assert bf.pins(TK, path) == []


# ---------- the replay is backtest.replay, on synthetic logs ----------

T0 = datetime(2026, 10, 23, 9, 0).timestamp()


def _route():
    names = ["A", "B", "C", "D", "E"]
    return Route("1:E", "1", "metro", "E", False, names, names, [0.0, 120.0, 240.0, 360.0, 480.0])


def _metro_legs(depart, to="D"):
    return [
        {"type": "walk", "from": "Start", "to": "A", "metres": 70, "seconds": 60, "depart": depart, "arrive": depart + 60},
        {"type": "ride", "mode": "metro", "line": "1", "headsign": "E", "from_stop": "M:A|1", "to_stop": f"M:{to}|1", "from": "A",
         "to": to, "headway": 300, "wait": 90, "ride_seconds": 360.0, "kind": "frequency", "depart": depart + 150, "arrive": depart + 510},
        {"type": "walk", "from": to, "to": "Destination", "metres": 70, "seconds": 60, "depart": depart + 510, "arrive": depart + 570},
    ]


@pytest.fixture
def logged_trip(tmp_path):
    """A logged Line 1 trip: a train at A at +100 s, at D at +480 s and at E at +600 s."""
    p = tmp_path / "logger-trip.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(store.SCHEMA)
    ts = np.arange(T0 - 3600, T0 + 5 * 3600, 30)
    conn.executemany("INSERT INTO metro_boards (poll_id, polled_at, line, station_code, station_name, platform) VALUES (0, ?, '1', 'x', 'A', '1')",
                     [(float(t),) for t in ts])
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('metro', ?, 1)", [(float(t),) for t in ts])
    for station, times in (("A", [T0 - 300, T0 + 100, T0 + 400]), ("B", [T0 - 180, T0 + 230, T0 + 520]),
                           ("D", [T0 + 480, T0 + 790]), ("E", [T0 + 600, T0 + 910])):
        conn.executemany("INSERT INTO metro_arrivals VALUES ('1', 'x', ?, '1', 'E', ?, NULL)", [(station, t) for t in times])
    conn.commit()
    conn.close()
    return p


def _metro_itinerary(depart, to="D", p=(8.0, 10.0, 13.0)):
    legs = _metro_legs(depart, to)
    return {"legs": legs, "summary": "Metro 1", "planned": {"depart": depart, "arrive": legs[-1]["arrive"]},
            "sim": {"p10": p[0], "p50": p[1], "p90": p[2], "mean": p[1], "on_time": None, "arrive_p50": depart + p[1] * 60,
                    "arrive_p90": depart + p[2] * 60, "histogram": None}}


def test_a_pinned_route_on_a_daily_plan_is_replayed_with_it(path, logged_trip):
    pid = sc.record("tracked", {**REQ, "depart": T0}, [_metro_itinerary(T0)], T0, served_at=T0, path=path)
    # your route: on to E (one stop further), timed at the plan's departure, stored with no outcome yet
    sc.attach_pinned(pid, 7, _metro_itinerary(T0, to="E", p=(9.0, 11.0, 14.0)), path=path)
    sc.attach_pinned(pid, 8, None, reason="not_running", path=path)  # one that didn't run that day
    out = sc.score_pending(logged_trip, path, now=T0 + 6 * 3600, routes={"1:E": _route()})
    assert out["scored"] == 1
    conn = sc.connect(path)
    rows = {r["rank"]: dict(r) for r in conn.execute("SELECT rank, outcome, actual_minutes FROM served_itineraries")}
    assert rows[0]["outcome"] == "ok" and rows[0]["actual_minutes"] == pytest.approx(9.0)  # A +100 -> D +480, walk 60
    assert rows[sc.pin_rank(7)]["outcome"] == "ok" and rows[sc.pin_rank(7)]["actual_minutes"] == pytest.approx(11.0)  # E at +600
    assert rows[sc.pin_rank(8)]["outcome"] == "not_running"
    assert conn.execute("SELECT status FROM served_plans").fetchone()[0] == "scored"  # from our pick, not the pins


def test_compute_pins_times_with_evaluate_and_replays_with_backtest(monkeypatch, logged_trip):
    from madridsim.routing import planner

    seen = {}

    def fake_evaluate(o_lat, o_lon, d_lat, d_lon, depart, rides, arrive_by=None, runs=1000, dists=None, **kw):
        seen["rides"], seen["depart"], seen["dists"] = rides, depart, dists
        if rides[0]["line"] == "9":
            raise planner.RouteSpecError("doesn't run")
        return {"itinerary": _metro_itinerary(depart, to="E")}  # as planner.evaluate answers

    monkeypatch.setattr(planner, "evaluate", fake_evaluate)
    monkeypatch.setattr(bf, "_fit", lambda logger, cut: SimpleNamespace(snapshot={}, dists="as-of", training_days=3))
    monkeypatch.setattr(backtest, "measured_snapshot", lambda snap: __import__("contextlib").nullcontext())
    real_load = backtest.Observed.load
    monkeypatch.setattr(backtest.Observed, "load", classmethod(
        lambda cls, conn, start, end, routes=None, renfe_trip_ids=None, **kw: real_load(conn, start, end, routes={"1:E": _route()})))
    monkeypatch.setattr(bf, "_trip_ids", set())
    trip = {"from_lat": HOME["lat"], "from_lon": HOME["lon"], "to_lat": WORK["lat"], "to_lon": WORK["lon"], "mode": "depart"}
    pins = [{"id": 3, "rides": [{"mode": "metro", "line": "1", "from_stop": "M:A|1", "to_stop": "M:E|1"}]},
            {"id": 4, "rides": [{"mode": "metro", "line": "9", "from_stop": "M:A|9", "to_stop": "M:E|9"}]}]
    res = bf.compute_pins(str(logged_trip), trip, T0, None, pins)
    a, b = res["pins"]
    assert seen["dists"] == "as-of" and seen["depart"] == T0
    assert a["pin_id"] == 3 and a["outcome"]["outcome"] == "ok" and a["outcome"]["actual_minutes"] == pytest.approx(11.0)
    assert b == {"pin_id": 4, "itinerary": None, "reason": "not_running"}
    assert "outcome" not in bf.compute_pins(str(logged_trip), trip, T0, None, pins[:1], replay=False)["pins"][0]


# ---------- the API ----------

@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setenv("MADRIDSIM_SCORECARD", str(tmp_path / "api-scorecard.sqlite"))
    kicks = []
    monkeypatch.setattr(server._backfill, "kick", lambda: kicks.append(1))
    monkeypatch.setattr(server, "_distributions", lambda: None)

    def fake_evaluate(o_lat, o_lon, d_lat, d_lon, depart, rides, arrive_by=None, runs=1000, dists=None, **kw):
        if rides[0]["line"] == "9":
            raise server.RouteSpecError("Ride 1: Metro 9 doesn't run from A to B in that direction at that time")
        return {"itinerary": _itinerary(depart, p=(20.0, 22.0, 26.0), rides=rides)}  # as planner.evaluate answers

    monkeypatch.setattr(server, "evaluate", fake_evaluate)
    server._reliability_cache.clear()
    yield TestClient(server.app), kicks
    server._reliability_cache.clear()


def test_api_pin_adds_the_trip_when_needed_then_lists_and_removes(client):
    c, kicks = client
    body = {"from": HOME, "to": WORK, "time": "08:30", "days": [1, 2, 3, 4, 5], "rides": L6, "source": "option"}
    r = c.post("/api/scorecard/pins", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["added"] is True and out["trip"]["at_time"] == "08:30" and out["pin"]["summary"] == "Metro 6 → Metro 4" and kicks
    (t,) = c.get("/api/scorecard/trips").json()["trips"]
    assert [p["id"] for p in t["pins"]] == [out["pin"]["id"]] and t["routes"] == []  # no day stored yet
    again = c.post("/api/scorecard/pins", json={"trip_key": TK, "rides": L3, "source": "own"}).json()
    assert again["added"] is False and again["pin"]["source"] == "own"
    bad = c.post("/api/scorecard/pins", json={"trip_key": TK, "rides": [{"mode": "metro", "line": "9", "from_stop": "M:a|9", "to_stop": "M:b|9"}]})
    assert bad.status_code == 400 and "doesn't run" in bad.json()["detail"]
    assert c.post("/api/scorecard/pins", json={"trip_key": "nowhere", "rides": L3}).status_code == 400
    c.post("/api/scorecard/pins", json={"trip_key": TK, "rides": [{"mode": "emt", "line": "21", "from_stop": "E:1", "to_stop": "E:2"}]})
    full = c.post("/api/scorecard/pins", json={"trip_key": TK, "rides": [{"mode": "emt", "line": "27", "from_stop": "E:1", "to_stop": "E:2"}]})
    assert full.status_code == 409
    assert c.delete(f"/api/scorecard/pins?pin_id={out['pin']['id']}").json()["removed"] is True
    assert len(c.get("/api/scorecard/trips").json()["trips"][0]["pins"]) == 2
    view = c.get("/api/scorecard/trips").json()
    assert view["overall"]["n"] == 0 and view["overall"]["grade"] == "grey" and view["max_pins"] == bf.MAX_PINS


def test_the_daily_plan_times_the_pinned_routes(client, tmp_path):
    from madridsim.api import server

    c, _ = client
    assert c.post("/api/scorecard/pins", json={"from": HOME, "to": WORK, "time": "08:30", "rides": L6}).status_code == 200
    assert c.post("/api/scorecard/pins", json={"trip_key": TK, "rides": L3}).status_code == 200
    (trip,) = commute.tracked()
    t = at(26)
    pid = sc.record("tracked", {**REQ, "depart": t}, [_itinerary(t)], t, served_at=t)
    with pytest.MonkeyPatch.context() as mp:  # the second route doesn't run that day
        real = server.evaluate
        mp.setattr(server, "evaluate", lambda *a, **kw: (_ for _ in ()).throw(server.RouteSpecError("no"))
                   if a[5][0]["line"] == "3" else real(*a, **kw))
        server._time_pins_for(trip, pid, t, None)
    conn = sc.connect()
    rows = {r["rank"]: dict(r) for r in conn.execute("SELECT rank, outcome, p90, legs FROM served_itineraries WHERE plan_id=?", (pid,))}
    pins = {p["rides"][0]["line"]: p["id"] for p in bf.pins(TK)}
    assert rows[sc.pin_rank(pins["6"])]["outcome"] is None and rows[sc.pin_rank(pins["6"])]["p90"] == 26.0  # replayed with the plan
    assert rows[sc.pin_rank(pins["3"])]["outcome"] == "not_running"
    assert conn.execute("SELECT score_after FROM served_plans WHERE id=?", (pid,)).fetchone()[0] == t + 26 * 60 + sc.SCORE_DELAY_S


def test_api_pin_a_bad_route_does_not_leave_the_trip_behind(client):
    c, _ = client
    r = c.post("/api/scorecard/pins", json={"from": HOME, "to": WORK, "time": "08:30",
                                            "rides": [{"mode": "metro", "line": "9", "from_stop": "M:a|9", "to_stop": "M:b|9"}]})
    assert r.status_code == 400
    assert c.get("/api/scorecard/trips").json()["trips"] == []
