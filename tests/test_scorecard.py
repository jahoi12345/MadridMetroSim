"""Prediction scorecard: storing served plans, dedupe and pruning, scoring on a synthetic logged trip, the report
and /api/scorecard (empty and filled), and the API hook never failing a request."""

import sqlite3
from datetime import datetime

import numpy as np
import pytest

from madridsim.analysis import scorecard as sc
from madridsim.logger import store
from madridsim.trains import Route

T0 = datetime(2026, 10, 23, 9, 0).timestamp()  # a Friday morning
REQ = {"from_lat": 40.4169, "from_lon": -3.7035, "to_lat": 40.4531, "to_lon": -3.6883, "depart": None, "arrive_by": None, "live": None}


def _route():
    names = ["A", "B", "C", "D", "E"]
    return Route("1:E", "1", "metro", "E", False, names, names, [0.0, 120.0, 240.0, 360.0, 480.0])


def _hist(lo=6.0, hi=18.0, peak=10.0, bins=24):
    """A triangular-ish histogram of simulated minutes."""
    edges = list(np.linspace(lo, hi, bins + 1))
    mids = [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    counts = [max(1, int(100 - 18 * abs(m - peak))) for m in mids]
    return {"counts": counts, "edges": [round(e, 2) for e in edges]}


def _metro_legs(depart=T0, mode="metro"):
    return [
        {"type": "walk", "from": "Start", "to": "A", "metres": 70, "seconds": 60, "depart": depart, "arrive": depart + 60,
         "path": [(40.0, -3.0)] * 50},
        {"type": "ride", "mode": mode, "line": "1", "headsign": "E", "from_stop": "M:A|1", "to_stop": "M:D|1", "from": "A",
         "to": "D", "headway": 300, "wait": 90, "ride_seconds": 360.0, "kind": "frequency", "depart": depart + 150,
         "arrive": depart + 510, "path": [(40.0, -3.0)] * 200},
        {"type": "walk", "from": "D", "to": "Destination", "metres": 70, "seconds": 60, "depart": depart + 510,
         "arrive": depart + 570, "path": [(40.0, -3.0)] * 50},
    ]


def _itinerary(depart=T0, p=(8.0, 10.0, 13.0), on_time=None, legs=None, summary="Metro 1"):
    legs = legs or _metro_legs(depart)
    return {"legs": legs, "summary": summary,
            "planned": {"depart": legs[0]["depart"], "arrive": legs[-1]["arrive"], "minutes": 9.5},
            "sim": {"p10": p[0], "p50": p[1], "p90": p[2], "mean": p[1], "on_time": on_time,
                    "arrive_p50": depart + p[1] * 60, "arrive_p90": depart + p[2] * 60, "histogram": _hist()}}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "scorecard.sqlite"


@pytest.fixture
def logger_db(tmp_path):
    p = tmp_path / "logger.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(store.SCHEMA)
    ts = np.arange(T0 - 3600, T0 + 5 * 3600, 30)
    conn.executemany("INSERT INTO metro_boards (poll_id, polled_at, line, station_code, station_name, platform) VALUES (0, ?, '1', 'x', 'A', '1')",
                     [(float(t),) for t in ts])
    conn.executemany("INSERT INTO polls (source, polled_at, ok) VALUES ('metro', ?, 1)", [(float(t),) for t in ts])

    def log(station, times):
        conn.executemany("INSERT INTO metro_arrivals VALUES ('1', 'x', ?, '1', 'E', ?, NULL)", [(station, t) for t in times])

    log("A", [T0 - 300, T0 + 100, T0 + 400])  # ready at the platform at +60: the +100 train
    log("B", [T0 - 180, T0 + 230, T0 + 520])
    log("D", [T0 + 480, T0 + 790])  # it reaches D at +480, so the trip ends at +540 (9 min)
    conn.commit()
    conn.close()
    return p


def _score(logger_db, path, now):
    return sc.score_pending(logger_db, path, now=now, routes={"1:E": _route()})


# ---------- storage ----------

def test_record_stores_the_plan_compactly(path):
    its = [_itinerary(), _itinerary(p=(9.0, 12.0, 16.0), summary="Metro 1 → C4")]
    pid = sc.record("plan", REQ, its, T0, served_at=T0, service_date="2026-10-23", day_type="weekday", path=path)
    conn = sc.connect(path)
    p = dict(conn.execute("SELECT * FROM served_plans").fetchone())
    assert p["id"] == pid and p["kind"] == "plan" and p["status"] == "pending" and p["n_itineraries"] == 2
    assert p["score_after"] == pytest.approx(T0 + 16 * 60 + sc.SCORE_DELAY_S)  # the latest p90 arrival + 3 h
    assert p["code_hash"] and conn.execute("SELECT fingerprint FROM code_versions WHERE code_hash=?", (p["code_hash"],)).fetchone()
    assert p["trip_key"] == "40.417,-3.704>40.453,-3.688"
    rows = [dict(r) for r in conn.execute("SELECT * FROM served_itineraries ORDER BY rank")]
    assert [r["rank"] for r in rows] == [0, 1] and rows[0]["summary"] == "Metro 1" and rows[0]["p90"] == 13.0
    assert rows[0]["origin"] == "A" and rows[0]["dest"] == "D" and rows[0]["mode_mix"] == "metro"
    legs = sc._unpack(rows[0]["legs"])
    assert len(legs) == 3 and all("path" not in l for l in legs) and legs[1]["from_stop"] == "M:A|1"
    assert len(rows[0]["legs"]) < 600  # geometry dropped, compressed


def test_identical_requests_within_a_minute_are_stored_once(path):
    its = [_itinerary()]
    assert sc.record("plan", REQ, its, T0, served_at=T0, path=path)
    assert sc.record("plan", REQ, its, T0 + 30, served_at=T0 + 30, path=path) is None
    assert sc.record("plan", {**REQ, "arrive_by": T0 + 900}, its, T0, served_at=T0 + 30, path=path)  # another request
    assert sc.record("evaluate", REQ, its, T0, served_at=T0 + 30, path=path)  # another endpoint
    assert sc.record("plan", REQ, its, T0 + 61, served_at=T0 + 61, path=path)
    assert sc.connect(path).execute("SELECT COUNT(*) FROM served_plans").fetchone()[0] == 4


def test_nothing_to_store_without_itineraries(path):
    assert sc.record("plan", REQ, [], T0, served_at=T0, path=path) is None


def test_prune_drops_old_plans_and_caps_the_count(path, monkeypatch):
    for k in range(5):
        sc.record("plan", {**REQ, "depart": T0 + k}, [_itinerary()], T0, served_at=T0 - (100 - k) * 86400 if k < 2 else T0 + k,
                  path=path)
    conn = sc.connect(path)
    monkeypatch.setattr(sc, "MAX_PLANS", 2)
    assert sc.prune(conn, T0 + 10) == 3  # two over 90 days old, then the oldest beyond the cap
    assert [r[0] for r in conn.execute("SELECT served_at FROM served_plans ORDER BY served_at")] == [T0 + 3, T0 + 4]
    assert conn.execute("SELECT COUNT(*) FROM served_itineraries").fetchone()[0] == 2


# ---------- scoring ----------

def test_a_plan_is_scored_on_the_logged_trip(path, logger_db):
    sc.record("plan", REQ, [_itinerary()], T0, served_at=T0, path=path)
    early = _score(logger_db, path, now=T0 + 3600)
    assert not early.get("scored")  # the trip ended under 3 hours ago: not yet
    done = _score(logger_db, path, now=T0 + 13 * 60 + sc.SCORE_DELAY_S + 1)
    assert done["scored"] == 1
    conn = sc.connect(path)
    p = conn.execute("SELECT status, reason FROM served_plans").fetchone()
    assert tuple(p) == ("scored", None)
    it = dict(conn.execute("SELECT * FROM served_itineraries").fetchone())
    assert it["outcome"] == "ok" and it["actual_arrive"] == T0 + 540 and it["actual_minutes"] == 9.0
    assert it["observed"] == 1.0 and not it["emt_ride_planned"]
    assert '"board": %r' % (T0 + 100) in it["replay"]
    assert sc._get_meta(conn, "last_run")["scored"] == 1


def test_unscorable_plans_say_why(path, logger_db):
    ligero = _metro_legs(mode="metro_ligero")
    sc.record("plan", {**REQ, "depart": 1}, [_itinerary(legs=ligero)], T0, served_at=T0, path=path)
    walk = [_metro_legs()[0] | {"to": "Destination"}]
    sc.record("plan", {**REQ, "depart": 2}, [_itinerary(legs=walk, summary="Walk")], T0, served_at=T0, path=path)
    r = _score(logger_db, path, now=T0 + 4 * 3600)
    assert r["unscorable"] == 2
    reasons = {row[0] for row in sc.connect(path).execute("SELECT reason FROM served_plans")}
    assert reasons == {"unobservable_mode_metro_ligero", "walk_only"}


def test_plans_wait_for_logs_then_give_up(path, logger_db):
    later = T0 + 10 * 3600  # the logger has nothing after T0 + 5 h
    sc.record("plan", REQ, [_itinerary(depart=later)], later, served_at=later, path=path)
    r = _score(logger_db, path, now=later + 4 * 3600)
    assert r["waiting_for_logs"] == 1
    r = _score(logger_db, path, now=later + 4 * 3600 + sc.GIVE_UP_S)
    assert r["unscorable"] == 1
    assert tuple(sc.connect(path).execute("SELECT status, reason FROM served_plans").fetchone()) == ("unscorable", "no_logs")


# ---------- the scorecard ----------

def test_a_model_that_fails_to_load_is_recorded_not_raised():
    def broken(depart):
        raise FileNotFoundError("no GTFS for that day")

    legs = [{"type": "ride", "mode": "cercanias", "line": "C3"}]
    got = sc.replay_itinerary(legs, T0, None, model_for=broken)  # one bad plan mustn't abort the scoring run
    assert got["outcome"].startswith("error: FileNotFoundError")


def test_p_by_reads_the_histogram():
    h = {"counts": [1, 1, 2], "edges": [0.0, 1.0, 2.0, 3.0]}
    assert sc.p_by(h, -1) == 0.0 and sc.p_by(h, 5) == 1.0
    assert sc.p_by(h, 1.0) == pytest.approx(0.25)
    assert sc.p_by(h, 2.5) == pytest.approx(0.75)


def test_report_empty_state(path):
    rep = sc.report(path, days=30, now=T0)  # no file yet
    assert rep["headline"] is None and rep["counts"]["served"] == 0 and rep["recent"] == []
    sc.record("plan", REQ, [_itinerary()], T0, served_at=T0, path=path)
    rep = sc.report(path, days=30, now=T0 + 60)
    assert rep["headline"] is None and rep["counts"]["pending"] == 1
    assert rep["next_score_at"] == pytest.approx(T0 + 13 * 60 + sc.SCORE_DELAY_S)


def test_report_after_scoring(path, logger_db):
    sc.record("plan", REQ, [_itinerary()], T0, served_at=T0, path=path)  # 9 min: inside p10-p90, by p90
    # an arrive-by plan: said 70% for a deadline at +8.5 min; the trip took 9 min, so it was late
    sc.record("plan", {**REQ, "arrive_by": T0 + 510}, [_itinerary(on_time=0.7)], T0, served_at=T0 + 1, path=path)
    _score(logger_db, path, now=T0 + 5 * 3600)
    rep = sc.report(path, days=30, now=T0 + 5 * 3600)
    assert rep["counts"]["scored"] == 2 and rep["headline"]["n"] == 2
    assert rep["headline"]["said"] == pytest.approx((0.9 + 0.7) / 2) and rep["headline"]["happened"] == 0.5
    o = rep["overall"]
    assert o["coverage"]["inside"] == 1.0 and o["p50_bias_min"]["mean"] == -1.0
    assert o["pairs"] == 2 * 8 + 1 and rep["calibration"] and sum(b["n"] for b in rep["calibration"]) == o["pairs"]
    assert set(rep["by_mode_mix"]) == {"metro"} and set(rep["by_promise"]) == {"p90", "deadline"}
    assert len(rep["by_code"]) == 1
    first = rep["recent"][0]  # newest first
    assert first["arrive_by"] == T0 + 510 and first["happened"] is False and first["said"] == 0.7
    assert first["actual_minutes"] == 9.0 and first["origin"] == "A" and first["replay"][0]["line"] == "1"
    assert "Scorecard" in sc.text_report(rep)


# ---------- the API ----------

@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setenv("MADRIDSIM_SCORECARD", str(tmp_path / "api-scorecard.sqlite"))
    server._reliability_cache.clear()
    yield TestClient(server.app), server  # not as a context manager: no startup, so no scoring thread
    server._reliability_cache.clear()


def test_endpoint_empty_then_filled(client, tmp_path, logger_db):
    c, server = client
    r = c.get("/api/scorecard?days=30").json()
    assert r["headline"] is None and r["counts"]["served"] == 0 and r["scoring"] is False
    sc.record("plan", REQ, [_itinerary()], T0, served_at=T0)
    sc.score_pending(logger_db, now=T0 + 5 * 3600, routes={"1:E": _route()})
    server._reliability_cache.clear()
    r = c.get(f"/api/scorecard?days={(__import__('time').time() - T0) / 86400 + 1}").json()
    assert r["headline"] == {"n": 1, "said": 0.9, "happened": 1.0, "history": 0, "served": 1}
    assert r["recent"][0]["actual_minutes"] == 9.0


def test_served_plans_are_stored_and_a_storage_failure_never_fails_the_request(client, monkeypatch):
    c, server = client
    monkeypatch.setattr(server, "_live_data", lambda now: None)
    monkeypatch.setattr(server, "_distributions", lambda: None)
    monkeypatch.setattr(server, "plan", lambda *a, **k: {"depart": T0, "service_date": "2026-10-23", "day_type": "weekday",
                                                         "itineraries": [_itinerary()]})
    q = "/api/plan?from_lat=40.4169&from_lon=-3.7035&to_lat=40.4531&to_lon=-3.6883&depart=%r" % T0
    assert c.get(q).status_code == 200
    c.get(q)  # the same request again within a minute
    conn = sc.connect()
    assert conn.execute("SELECT COUNT(*) FROM served_plans").fetchone()[0] == 1
    assert conn.execute("SELECT depart_param, service_date FROM served_plans").fetchone()[1] == "2026-10-23"

    def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(sc, "record", broken)
    r = c.get(q.replace("depart=", "runs=200&depart="))
    assert r.status_code == 200 and r.json()["itineraries"]
