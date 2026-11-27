"""Scorecard backfill (analysis/backfill.py): which past days a trip is replayed on, storing a replayed day as a
'backfill' plan the scorecard reports apart ("from history"), the job runner, adding a trip at "my usual time",
the trips view, the API, and the scorecard leaving walk-only plans out."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np
import pytest

from madridsim import config
from madridsim.analysis import backfill as bf
from madridsim.analysis import commute
from madridsim.analysis import scorecard as sc
from madridsim.logger import store

TZ = commute.TZ
NOW = datetime(2026, 10, 23, 12, 0, tzinfo=TZ).timestamp()  # a Friday, midday
HOME = {"lat": 40.4347, "lon": -3.7191, "name": "Moncloa"}
WORK = {"lat": 40.4243, "lon": -3.6758, "name": "Goya"}
TK = sc.trip_key(HOME["lat"], HOME["lon"], WORK["lat"], WORK["lon"])
REQ = {"from_lat": HOME["lat"], "from_lon": HOME["lon"], "to_lat": WORK["lat"], "to_lon": WORK["lon"],
       "depart": None, "arrive_by": None, "live": None}


def at(day, hh=8, mm=30):
    return datetime(2026, 10, day, hh, mm, tzinfo=TZ).timestamp()


def _hist(lo=15.0, hi=30.0, peak=20.0, bins=30):
    edges = list(np.linspace(lo, hi, bins + 1))
    mids = [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    return {"counts": [max(1, int(100 - 15 * abs(m - peak))) for m in mids], "edges": [round(e, 2) for e in edges]}


def _itinerary(depart, p=(18.0, 20.0, 24.0), legs=None, summary="Metro 3 → Metro 4"):
    legs = legs or [
        {"type": "walk", "from": "Start", "to": "Moncloa", "seconds": 60, "depart": depart, "arrive": depart + 60},
        {"type": "ride", "mode": "metro", "line": "3", "from_stop": "M:a|3", "to_stop": "M:b|3", "from": "Moncloa",
         "to": "Goya", "depart": depart + 120, "arrive": depart + 1100},
        {"type": "walk", "from": "Goya", "to": "Destination", "seconds": 60, "depart": depart + 1100, "arrive": depart + 1160},
    ]
    return {"legs": legs, "summary": summary, "planned": {"depart": depart, "arrive": depart + 1160, "minutes": 19.3},
            "sim": {"p10": p[0], "p50": p[1], "p90": p[2], "mean": p[1], "on_time": None,
                    "arrive_p50": depart + p[1] * 60, "arrive_p90": depart + p[2] * 60, "histogram": _hist()}}


def _day(target, minutes=21.0, outcome="ok", day_iso=None):
    """What compute_day returns for a day (the worker's output)."""
    res = {"outcome": outcome}
    if outcome == "ok":
        res.update(actual_arrive=target + minutes * 60, actual_minutes=minutes, observed=1.0, emt_ride_planned=0,
                   replay=[{"mode": "metro", "line": "3"}])
    return {"date": day_iso or datetime.fromtimestamp(target, TZ).date().isoformat(), "target": target, "cutoff": target - 4 * 3600,
            "training_days": 3, "status": "ok", "depart": target, "service_date": None, "day_type": "weekday",
            "request": {**REQ, "depart": target, "live": False, "runs": 1000, "backfill": {"cutoff": target - 4 * 3600}},
            "itineraries": [_itinerary(target)], "outcomes": [(0, res)]}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "scorecard.sqlite"


@pytest.fixture
def logger_db(tmp_path, monkeypatch):
    """Metro polled every 10 min from Monday 19 October until NOW, except all of Wednesday 21."""
    monkeypatch.setattr(config, "METRO_INTERVAL", 600)
    p = tmp_path / "logger.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(store.SCHEMA)
    ts = [t for t in np.arange(datetime(2026, 10, 19, tzinfo=TZ).timestamp(), NOW, 600)
          if datetime.fromtimestamp(t, TZ).day != 21]
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('metro', ?, 1)", [(float(t),) for t in ts])
    conn.commit()
    conn.close()
    return p


def _job(**kw):
    return {"trip_key": TK, "days": [1, 2, 3, 4, 5], "skip_holidays": True, "at_time": "08:30", "mode": "depart", **kw}


# ---------- which days ----------

def test_plan_days_replays_logged_days_with_history_before_them(logger_db, path):
    sc.record("tracked", {**REQ, "depart": at(22, 8, 35)}, [_itinerary(at(22, 8, 35))], at(22, 8, 35), served_at=at(22, 7), path=path)
    # a one-off plan from the Route tab isn't part of the trip's record, so it doesn't stand in for Tuesday
    sc.record("plan", {**REQ, "depart": at(20, 8, 35)}, [_itinerary(at(20, 8, 35))], at(20, 8, 35), served_at=at(20, 7), path=path)
    d = bf.plan_days(_job(), logger_db, path, now=NOW)
    assert [day for day, _ in d["todo"]] == ["2026-10-20", "2026-10-23"]
    assert d["todo"][1][1] == at(23)
    # Mon 19: nothing logged before it; Wed 21: not logged; Thu 22: the trip's daily plan that day; earlier weekdays: no logs
    assert d["skipped"]["too_little_history"] == 1 and d["skipped"]["served_that_day"] == 1
    assert d["skipped"]["not_logged"] == d["total"] - 4 and d["stored"] == 0
    assert d["logged_until"] < NOW


def test_plan_days_waits_for_a_trip_not_logged_long_enough_after(logger_db, path):
    d = bf.plan_days(_job(at_time="10:30"), logger_db, path, now=NOW)  # 10:30 + 3 h is after the logs' end
    assert [day for day, _ in d["todo"]] == ["2026-10-20", "2026-10-22"] and d["skipped"]["too_recent"] == 1


def test_stored_days_are_not_replayed_again(logger_db, path):
    assert bf.store(_day(at(20)), path, now=NOW) == "scored"
    assert bf.store(_day(at(20)), path, now=NOW) == "duplicate"
    d = bf.plan_days(_job(), logger_db, path, now=NOW)
    assert d["stored"] == 1 and [day for day, _ in d["todo"]] == ["2026-10-22", "2026-10-23"]


# ---------- storing and reporting ----------

def test_a_replayed_day_is_reported_from_history(path):
    sc.record("plan", REQ, [_itinerary(at(23, 9))], at(23, 9), served_at=at(23, 9), path=path)  # a served one, pending
    assert bf.store(_day(at(20), minutes=21.0), path, now=NOW) == "scored"  # within p90 (24): kept
    assert bf.store(_day(at(22), minutes=27.0), path, now=NOW) == "scored"  # late
    assert bf.store(_day(at(23), outcome="metro_no_board_data"), path, now=NOW) == "unscorable"
    assert bf.store({"status": "no_itineraries"}, path) == "no_itineraries"
    rep = sc.report(path, days=30, now=NOW)
    c = rep["counts"]
    assert c["history"] == 2 and c["served_scored"] == 0 and c["served"] == 1 and c["pending"] == 1
    assert c["history_unscorable"] == 1 and c["unscorable"] == 0  # a replay that couldn't be checked was never served
    assert rep["headline"] == {"n": 2, "said": 0.9, "happened": 0.5, "history": 2, "served": 0}
    assert rep["by_source"]["history"]["n"] == 2 and rep["by_source"]["served"] == {"n": 0}
    assert [r["source"] for r in rep["recent"]] == ["history", "history"]  # not the unscorable replay, not pending
    assert rep["recent"][0]["depart"] == at(22) and rep["recent"][0]["happened"] is False
    assert sc.connect(path).execute("SELECT kind, served_at FROM served_plans WHERE id=2").fetchone()[:] == ("backfill", at(20))


def test_walk_only_plans_are_counted_apart_not_listed(path, logger_db):
    walk = [{"type": "walk", "from": "Start", "to": "Destination", "seconds": 1800, "depart": at(23, 4, 54), "arrive": at(23, 5, 24)}]
    for k in range(3):  # three plans at 5 am, before the Metro opens: the "three defaults"
        t = at(23, 4, 54 + k)
        sc.record("plan", {**REQ, "depart": t}, [_itinerary(t, legs=walk, summary="Walk")], t, served_at=t, path=path)
    sc.score_pending(logger_db, path, now=NOW + 86400)
    rep = sc.report(path, days=30, now=NOW + 86400)
    assert rep["counts"]["walk_only"] == 3 and rep["counts"]["served"] == 0 and rep["counts"]["unscorable"] == 0
    assert rep["recent"] == [] and rep["unscorable_reasons"] == {}


# ---------- jobs ----------

def test_runner_works_through_the_queue(monkeypatch, logger_db, path):
    calls = []

    def fake(logger, trip, day_iso, target, runs, pins=()):
        calls.append(day_iso)
        return _day(target, minutes=22.0 if day_iso != "2026-10-23" else 30.0)

    monkeypatch.setattr(bf, "compute_day", fake)
    monkeypatch.setattr(bf.time, "time", lambda: NOW)
    changed = []
    out = bf.add_trip(HOME, WORK, "08:30", [1, 2, 3, 4, 5], path=path, now=NOW)
    assert out["tracked"]["at_time"] == "08:30" and out["job"]["state"] == "queued" and out["job"]["source"] == "added"
    runner = bf.Runner(logger_db, path, executor_factory=lambda: ThreadPoolExecutor(1), on_change=lambda: changed.append(1))
    assert runner.kick()
    runner.wait(10)
    assert calls == ["2026-10-20", "2026-10-22", "2026-10-23"] and len(changed) == 3
    (job,) = bf.jobs(path)
    assert job["state"] == "done" and job["days_todo"] == job["days_done"] == 3 and job["skipped"]["too_little_history"] == 1
    view = bf.trips_view(path, now=NOW)
    (t,) = view["trips"]
    assert t["trip_key"] == TK and t["label"] == "Moncloa → Goya" and t["backfill"]["state"] == "done"
    h = t["history"]
    assert h["n"] == 3 and h["said"] == 0.9 and h["happened"] == 0.667 and h["late"] == 1
    assert h["mean_actual_min"] == pytest.approx((22 + 22 + 30) / 3, abs=0.05) and h["mean_p50_min"] == 20.0
    assert t["served"]["n"] == 0 and [d["date"] for d in t["recent"]] == ["2026-10-23", "2026-10-22", "2026-10-20"]
    # nothing new: a second run replays nothing
    bf._set(path, job["job_key"], state="queued")
    runner.kick()
    runner.wait(10)
    assert len(calls) == 3 and bf.jobs(path)[0]["days_todo"] == 0


def test_a_failing_day_is_counted_and_the_job_finishes(monkeypatch, logger_db, path):
    def boom(*a):
        raise RuntimeError("no model")

    monkeypatch.setattr(bf, "compute_day", boom)
    monkeypatch.setattr(bf.time, "time", lambda: NOW)
    bf.enqueue(HOME, WORK, "08:30", [1, 2, 3, 4, 5], path=path, now=NOW)
    runner = bf.Runner(logger_db, path, executor_factory=lambda: ThreadPoolExecutor(1))
    runner.kick()
    runner.wait(10)
    (job,) = bf.jobs(path)
    assert job["state"] == "done" and job["skipped"]["error"] == 3 and job["error"] == "no day could be planned"


def test_interrupted_jobs_run_again(path):
    bf.enqueue(HOME, WORK, "08:30", [1, 2, 3, 4, 5], path=path, now=NOW)
    assert bf.claim_next(path)["state"] == "queued" and bf.jobs(path)[0]["state"] == "running"
    assert bf.claim_next(path) is None
    bf._requeue_interrupted(path)
    assert bf.claim_next(path) is not None


def test_refresh_queues_tracked_and_often_planned_trips(path):
    commute.track(HOME, WORK, "08:15", [1, 2, 3, 4, 5], path=path, now=NOW)
    for k, t in enumerate((at(20, 18, 2), at(21, 17, 58), at(22, 18, 5))):  # planned three times about 18:00
        req = {"from_lat": 40.446, "from_lon": -3.704, "to_lat": 40.407, "to_lon": -3.689, "depart": t, "arrive_by": None, "live": None}
        sc.record("plan", req, [_itinerary(t)], t, served_at=t - 60, path=path)
    auto = bf.auto_trips(path, now=NOW)
    assert [(a["at_time"], a["days"], a["plans"], a["from"]["name"]) for a in auto] == [("18:00", "12345", 3, "Moncloa")]
    queued = bf.refresh(path, now=NOW)
    assert len(queued) == 2 and {j["source"] for j in bf.jobs(path)} == {"tracked", "auto"}
    assert bf.refresh(path, now=NOW) == []  # nothing new
    for j in bf.jobs(path):
        bf._set(path, j["job_key"], state="done", finished_at=NOW)
    assert bf.refresh(path, now=NOW + bf.REQUEUE_S + 1) and all(j["state"] == "queued" for j in bf.jobs(path))


def test_usual_time(path):
    with pytest.raises(ValueError, match="usual time"):
        bf.add_trip(HOME, WORK, "usual", path=path, now=NOW)
    for t in (at(20, 8, 31), at(21, 8, 29), at(22, 9, 10)):
        sc.record("plan", {**REQ, "depart": t}, [_itinerary(t)], t, served_at=t - 3600, path=path)
    assert bf.usual_time(TK, path, now=NOW) == {"at_time": "08:30", "mode": "depart", "source": "history", "plans": 2}
    out = bf.add_trip(HOME, WORK, "usual", path=path, now=NOW)
    assert out["tracked"]["at_time"] == "08:30" and out["usual"]["source"] == "history"
    assert bf.usual_time(TK, path, now=NOW)["source"] == "tracked"
    back = bf.add_trip(WORK, HOME, "usual", usual_fallback="18:00", path=path, now=NOW)
    assert back["tracked"]["at_time"] == "18:00" and back["usual"]["source"] == "default"


def test_remove_trip_drops_its_history_not_its_served_plans(path):
    bf.add_trip(HOME, WORK, "08:30", path=path, now=NOW)
    bf.store(_day(at(20)), path, now=NOW)
    sc.record("plan", REQ, [_itinerary(at(23, 9))], at(23, 9), served_at=at(23, 9), path=path)
    out = bf.remove_trip(TK, path)
    assert out == {"trip_key": TK, "untracked": True, "history_removed": 1, "jobs_removed": 1, "pins_removed": 0}
    conn = sc.connect(path)
    assert [r[0] for r in conn.execute("SELECT kind FROM served_plans")] == ["plan"]
    assert conn.execute("SELECT COUNT(*) FROM served_itineraries").fetchone()[0] == 1


# ---------- the API ----------

@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setenv("MADRIDSIM_SCORECARD", str(tmp_path / "api-scorecard.sqlite"))
    kicks = []
    monkeypatch.setattr(server._backfill, "kick", lambda: kicks.append(1))
    server._reliability_cache.clear()
    yield TestClient(server.app), kicks
    server._reliability_cache.clear()


def test_api_add_list_remove(client):
    c, kicks = client
    assert c.get("/api/scorecard/trips").json()["trips"] == []
    body = {"from": HOME, "to": WORK, "time": "08:30", "days": [1, 2, 3, 4, 5]}
    r = c.post("/api/scorecard/trips", json=body)
    assert r.status_code == 200 and r.json()["job"]["state"] == "queued" and kicks == [1]
    (t,) = c.get("/api/scorecard/trips").json()["trips"]
    assert t["at_time"] == "08:30" and t["backfill"]["state"] == "queued" and t["history"]["n"] == 0
    assert c.get("/api/scorecard").json()["backfill"] == {"queued": 1, "running": 0}
    assert c.post("/api/scorecard/trips", json={**body, "time": "usual", "to": {"lat": 40.5, "lon": -3.6}}).status_code == 400
    r = c.post("/api/scorecard/trips?lang=es", json={**body, "time": "usual", "to": {"lat": 40.5, "lon": -3.6}})
    assert "hora habitual" in r.json()["detail"]
    assert c.post("/api/scorecard/trips", json={**body, "from": {"lat": 0, "lon": 0}}).status_code == 400
    assert c.delete(f"/api/scorecard/trips?trip_key={TK}").json()["untracked"] is True
    assert c.get("/api/scorecard/trips").json()["trips"] == []


def test_api_track_limit_is_409(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(commute, "MAX_TRACKED", 1)
    assert c.post("/api/scorecard/trips", json={"from": HOME, "to": WORK, "time": "08:30"}).status_code == 200
    assert c.post("/api/scorecard/trips", json={"from": WORK, "to": HOME, "time": "18:00"}).status_code == 409
