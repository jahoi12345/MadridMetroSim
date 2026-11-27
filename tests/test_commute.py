"""Your commute report: tracked trips (the table, the cap, untracking), planning them at the usual Madrid time on
their days only (weekends and holidays skipped, never twice, never late past the grace), the per-day history and
summary maths (late days, worst days, best in hindsight), the empty and waiting states, and the endpoints."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from madridsim import config
from madridsim.analysis import commute
from madridsim.analysis import scorecard as sc

TZ = ZoneInfo("Europe/Madrid")
HOME = {"lat": 40.4169, "lon": -3.7035, "name": "Sol"}
WORK = {"lat": 40.4466, "lon": -3.6926, "name": "Nuevos Ministerios"}


def ts(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ).timestamp()


REGISTERED = ts(2026, 10, 21, 20, 0)  # a Wednesday evening


@pytest.fixture
def path(tmp_path):
    return tmp_path / "scorecard.sqlite"


def _track(path, **kw):
    args = dict(at="08:15", days=[1, 2, 3, 4, 5], label="Home → Work", path=path, now=REGISTERED)
    return commute.track(HOME, WORK, **{**args, **kw})


# ---------- the tracked_trips table ----------

def test_track_update_cap_and_untrack(path):
    t = _track(path)
    assert t["trip_key"] == sc.trip_key(HOME["lat"], HOME["lon"], WORK["lat"], WORK["lon"])
    assert t["days"] == [1, 2, 3, 4, 5] and t["at_time"] == "08:15" and t["mode"] == "depart" and t["skip_holidays"]
    t2 = _track(path, at="8:05", days="135", now=REGISTERED + 10)  # the same trip again: updated, not added
    assert t2["id"] == t["id"] and t2["at_time"] == "08:05" and t2["days"] == [1, 3, 5]
    assert len(commute.tracked(path)) == 1
    for k in range(commute.MAX_TRACKED - 1):
        commute.track({"lat": 40.40 + k / 100, "lon": -3.70}, WORK, "09:00", path=path, now=REGISTERED)
    with pytest.raises(ValueError, match="at most 10"):
        commute.track({"lat": 40.30, "lon": -3.70}, WORK, "09:00", path=path, now=REGISTERED)
    _track(path, at="08:20")  # updating a tracked trip is fine at the cap
    assert commute.untrack(t["trip_key"], path) is True and commute.untrack(t["trip_key"], path) is False
    assert len(commute.tracked(path)) == commute.MAX_TRACKED - 1


@pytest.mark.parametrize("bad", [dict(at="25:00"), dict(at="8"), dict(days=[]), dict(days=[0, 8]), dict(mode="soon")])
def test_track_rejects_bad_input(path, bad):
    with pytest.raises(ValueError):
        _track(path, **bad)
    with pytest.raises(ValueError, match="Madrid"):
        commute.track({"lat": 48.85, "lon": 2.35}, WORK, "08:15", path=path)


def test_tracked_reads_an_old_or_missing_database(tmp_path):
    assert commute.tracked(tmp_path / "missing.sqlite") == []


# ---------- planning at the usual time ----------

def _serve_log():
    calls = []

    def serve(trip, depart=None, arrive_by=None):
        calls.append((trip["trip_key"], depart, arrive_by))
        return "served"
    return calls, serve


def test_planned_at_the_usual_madrid_time_on_weekdays_only(path):
    _track(path)
    calls, serve = _serve_log()
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 14)) == []  # Thursday, a minute early
    done = commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 15, ))
    assert [d["date"] for d in done] == ["2026-10-22"] and calls[-1][1:] == (ts(2026, 10, 22, 8, 15), None)
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 16)) == []  # once a day
    assert commute.serve_due(serve, path, now=ts(2026, 10, 23, 8, 20))[0]["date"] == "2026-10-23"  # Friday
    for day in (24, 25):  # the weekend
        assert commute.serve_due(serve, path, now=ts(2026, 10, day, 8, 30)) == []
    # Monday, after the clock change of Sunday 25 October: still 08:15 on the wall clock (07:15 UTC, not 06:15)
    done = commute.serve_due(serve, path, now=ts(2026, 10, 26, 8, 15))
    assert done and calls[-1][1] == ts(2026, 10, 26, 8, 15) and datetime.fromtimestamp(calls[-1][1], ZoneInfo('UTC')).hour == 7
    assert len(calls) == 3
    t = commute.tracked(path)[0]
    assert t["last_served_date"] == "2026-10-26" and t["last_status"] == "served"


def test_a_missed_day_is_skipped_not_planned_late(path):
    _track(path)
    calls, serve = _serve_log()
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 15) + commute.GRACE_S + 1) == []
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 9, 40))  # a restart within the grace still plans it


def test_holidays_skipped_unless_asked(path, monkeypatch):
    monkeypatch.setattr(config, "HOLIDAYS", config.HOLIDAYS | {"2026-10-22"})
    _track(path)
    calls, serve = _serve_log()
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 15)) == []
    _track(path, skip_holidays=False, now=REGISTERED + 1)
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 8, 15))


def test_registered_after_todays_time_starts_tomorrow(path):
    t = _track(path, now=ts(2026, 10, 22, 9, 0))
    calls, serve = _serve_log()
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 9, 1)) == []
    assert commute.next_serve(t, ts(2026, 10, 22, 9, 1)) == ts(2026, 10, 23, 8, 15)
    assert commute.next_serve(t, ts(2026, 10, 23, 9, 0)) == ts(2026, 10, 23, 9, 0)  # due now (within the grace)
    assert commute.next_serve(t, ts(2026, 10, 23, 10, 30)) == ts(2026, 10, 26, 8, 15)  # Friday's missed: Monday


def test_arrive_by_trips_are_planned_ahead_of_the_deadline(path):
    _track(path, at="09:00", mode="arrive")
    calls, serve = _serve_log()
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 7, 29)) == []
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 7, 30))
    assert calls[-1][1:] == (None, ts(2026, 10, 22, 9, 0))


def test_arrive_by_just_after_midnight_is_planned_the_evening_before(path):
    t = _track(path, at="00:30", mode="arrive")  # Thursday's 00:30 deadline: planned at 23:00 on Wednesday
    calls, serve = _serve_log()
    lead = ts(2026, 10, 21, 23, 0)
    assert commute.next_serve(t, ts(2026, 10, 21, 22, 0)) == lead
    assert commute.serve_due(serve, path, now=lead - 60) == []
    assert commute.next_serve(t, lead) == lead  # due then, as next_serve said (it used to wait for midnight)
    done = commute.serve_due(serve, path, now=lead)
    assert done[0]["date"] == "2026-10-22" and calls[-1][1:] == (None, ts(2026, 10, 22, 0, 30))
    assert commute.serve_due(serve, path, now=ts(2026, 10, 22, 0, 5)) == []  # not again after midnight
    assert len(calls) == 1


def test_a_failing_plan_is_recorded_and_not_retried_that_day(path):
    _track(path)

    def broken(trip, **kw):
        raise RuntimeError("no model")
    done = commute.serve_due(broken, path, now=ts(2026, 10, 22, 8, 15))
    assert done[0]["status"].startswith("error: RuntimeError")
    assert commute.serve_due(broken, path, now=ts(2026, 10, 22, 8, 16)) == []


# ---------- the report ----------

def _plan(path, depart, p=(26.0, 29.0, 34.0), actual=(30.0, 33.0), kind="tracked", arrive_by=None, on_time=None,
          summaries=("Metro 1", "Metro 10 → 6"), status="scored"):
    """A served plan of two options, scored with rank r taking actual[r] minutes (None: not replayable)."""
    its = []
    for k, s in enumerate(summaries):
        legs = [{"type": "walk", "from": "Start", "to": "Sol", "seconds": 60, "depart": depart, "arrive": depart + 60},
                {"type": "ride", "mode": "metro", "line": "1", "from": "Sol", "to": "Nuevos Ministerios",
                 "depart": depart + 120, "arrive": depart + 1500}]
        its.append({"legs": legs, "summary": s, "planned": {"depart": depart, "arrive": depart + 1500},
                    "sim": {"p10": p[0] + k, "p50": p[1] + k, "p90": p[2] + k, "on_time": on_time,
                            "arrive_p90": depart + (p[2] + k) * 60, "histogram": None}})
    req = {"from_lat": HOME["lat"], "from_lon": HOME["lon"], "to_lat": WORK["lat"], "to_lon": WORK["lon"],
           "depart": depart, "arrive_by": arrive_by, "live": False}
    pid = sc.record(kind, req, its, depart, served_at=depart, path=path)
    conn = sc.connect(path)
    with conn:
        for rank, a in enumerate(actual):
            if a is None:
                conn.execute("UPDATE served_itineraries SET outcome='metro_no_train_logged' WHERE plan_id=? AND rank=?", (pid, rank))
            else:
                conn.execute("UPDATE served_itineraries SET outcome='ok', actual_minutes=?, actual_arrive=?, observed=1,"
                             " emt_ride_planned=0 WHERE plan_id=? AND rank=?", (a, depart + a * 60, pid, rank))
        if status != "pending":
            conn.execute("UPDATE served_plans SET status=? WHERE id=?", (status, pid))
    conn.close()
    return pid


TRIP = [{"from": HOME, "to": WORK, "label": "Home → Work"}]


def test_summary_maths_late_days_worst_and_hindsight(path):
    _track(path)
    days = [22, 23, 26, 27]
    # took 30, 39 (late: p90 34), 28, 37 (late); option 2 (Metro 10 → 6) beat it by 4 min on the 23rd, 2 on the 27th
    actual = [(30.0, 33.0), (39.0, 35.0), (28.0, 28.5), (37.0, 35.0)]
    for d, a in zip(days, actual):
        _plan(path, ts(2026, 10, d, 8, 15), actual=a)
    _plan(path, ts(2026, 10, 22, 19, 0), actual=(50.0, 50.0), kind="plan")  # an ad-hoc plan that day: the tracked one wins
    rep = commute.report(TRIP, days=14, path=path, now=ts(2026, 10, 27, 15, 0))
    t = rep["trips"][0]
    assert t["state"] == "ready" and t["label"] == "Home → Work" and t["tracked"]["at_time"] == "08:15"
    assert [d["date"] for d in t["history"]] == ["2026-10-22", "2026-10-23", "2026-10-26", "2026-10-27"]
    assert t["history"][0]["kind"] == "tracked" and t["history"][0]["other_plans"] == 1
    assert t["note"] == "Next planned tomorrow at 08:15."
    s = t["summary"]
    assert s["days"] == 4 and s["mean_actual_min"] == pytest.approx(33.5) and s["mean_p50_min"] == 29.0
    assert s["late_days"] == 2 and s["late_dates"] == ["2026-10-23", "2026-10-27"] and s["happened"] == 0.5
    assert t["headline"] == ("Your Home → Work trip took 34 min on average (we said 29); "
                             "it was late against our 9-in-10 time on 2 of 4 days.")
    assert [w["date"] for w in s["worst"]] == ["2026-10-23", "2026-10-27", "2026-10-22"]
    assert s["worst"][0]["vs_p50_min"] == 10.0
    h = s["hindsight"]
    assert h["days_compared"] == 4 and h["first_was_best"] == 2  # 0.5 min quicker on the 26th doesn't count
    assert h["alternatives"] == [{"summary": "Metro 10 → 6", "days": 2, "avg_saved_min": 3.0}]
    assert "Metro 10 → 6 would have been 3 min quicker on 2 days" in h["sentence"]
    assert t["history"][1]["hindsight"] == {"rank": 1, "summary": "Metro 10 → 6", "actual_minutes": 35.0, "saved_min": 4.0,
                                            "compared": 2}


def test_never_late_and_arrive_by_wording(path):
    _plan(path, ts(2026, 10, 22, 8, 15), actual=(30.0, None))
    t = commute.report(TRIP, path=path, now=ts(2026, 10, 23, 12, 0))["trips"][0]
    assert t["headline"].endswith("it was never late against our 9-in-10 time (1 day).")
    assert t["summary"]["hindsight"] is None  # the other option couldn't be replayed
    _plan(path, ts(2026, 10, 23, 8, 15), actual=(30.0, 31.0), arrive_by=ts(2026, 10, 23, 8, 44), on_time=0.85)
    _plan(path, ts(2026, 10, 26, 8, 15), actual=(28.0, 31.0), arrive_by=ts(2026, 10, 26, 8, 44), on_time=0.85)
    t = commute.report(TRIP, path=path, now=ts(2026, 10, 27, 12, 0))["trips"][0]
    assert "late against what we promised on 1 of 3 days" in t["headline"]  # one p90 day, two deadline days
    assert t["history"][1]["late"] is True and t["history"][1]["past_promise_min"] == 1.0


def test_empty_and_waiting_states(path):
    now = ts(2026, 10, 22, 20, 0)
    t = commute.report(TRIP, path=path, now=now)["trips"][0]  # no database at all
    assert t["state"] == "empty" and t["history"] == [] and t["tracked"] is None and "Track it daily" in t["message"]
    _track(path)
    rep = commute.report(TRIP, path=path, now=now)
    t = rep["trips"][0]
    assert t["state"] == "empty" and t["next_serve_at"] == ts(2026, 10, 23, 8, 15)
    assert t["message"].startswith("We'll start scoring this trip tomorrow at 08:15")
    _plan(path, ts(2026, 10, 23, 8, 15), status="pending")
    t = commute.report(TRIP, path=path, now=ts(2026, 10, 23, 8, 20))["trips"][0]
    assert t["state"] == "waiting" and t["message"].startswith("Planned today at 08:15")
    assert "first result comes today at 1" in t["message"]


def test_tracked_trips_the_browser_forgot_still_come_back(path):
    _track(path)
    rep = commute.report([], path=path, now=REGISTERED + 60)
    assert len(rep["trips"]) == 1 and rep["trips"][0]["sent"] is False
    assert rep["trips"][0]["label"] == "Sol → Nuevos Ministerios"  # named by its places: "Home" may have moved
    assert rep["n_tracked"] == 1 and rep["max_tracked"] == commute.MAX_TRACKED
    dup = commute.report(TRIP + TRIP, path=path, now=REGISTERED + 60)
    assert len(dup["trips"]) == 1 and dup["trips"][0]["sent"] is True


def test_parse_trips():
    assert commute.parse_trips("40.4,-3.7>40.45,-3.69;") == [{"from": {"lat": 40.4, "lon": -3.7}, "to": {"lat": 40.45, "lon": -3.69}}]
    with pytest.raises(ValueError):
        commute.parse_trips("40.4,-3.7")


# ---------- the API ----------

def _one(depart):
    legs = [{"type": "ride", "mode": "metro", "line": "1", "from": "Sol", "to": "Nuevos Ministerios",
             "depart": depart + 120, "arrive": depart + 1500, "path": [(40.0, -3.0)] * 5}]
    return {"legs": legs, "summary": "Metro 1", "planned": {"depart": depart, "arrive": depart + 1500},
            "sim": {"p10": 25.0, "p50": 27.0, "p90": 31.0, "on_time": None, "arrive_p90": depart + 31 * 60, "histogram": None}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setenv("MADRIDSIM_SCORECARD", str(tmp_path / "api-scorecard.sqlite"))
    yield TestClient(server.app), server  # no startup: no background loops


def test_endpoints_track_report_untrack(client):
    c, _ = client
    r = c.post("/api/commute", json={"trips": [{"from": HOME, "to": WORK, "label": "Home → Work"}]}).json()
    assert r["trips"][0]["state"] == "empty" and r["trips"][0]["tracked"] is None
    body = {"from": HOME, "to": WORK, "time": "08:15", "days": [1, 2, 3, 4, 5], "label": "Home → Work"}
    t = c.post("/api/commute/track", json=body).json()
    assert t["tracked"]["at_time"] == "08:15" and t["next_serve_at"] and t["max_tracked"] == 10
    assert c.post("/api/commute/track", json={**body, "time": "nope"}).status_code == 400
    r = c.get(f"/api/commute?trips={HOME['lat']},{HOME['lon']}>{WORK['lat']},{WORK['lon']}&days=14").json()
    assert r["days"] == 14 and r["trips"][0]["tracked"]["days"] == [1, 2, 3, 4, 5]
    assert r["trips"][0]["message"].startswith("We'll start scoring this trip")
    assert c.get("/api/commute?trips=garbage").status_code == 400
    for k in range(9):
        assert c.post("/api/commute/track", json={**body, "from": {"lat": 40.40 + k / 100, "lon": -3.70}}).status_code == 200
    assert c.post("/api/commute/track", json={**body, "from": {"lat": 40.30, "lon": -3.70}}).status_code == 409
    key = t["tracked"]["trip_key"]
    assert c.delete(f"/api/commute/track?trip_key={key}").json() == {"trip_key": key, "removed": True}


def test_serve_tracked_stores_a_live_false_plan_of_kind_tracked(client, monkeypatch):
    c, server = client
    seen = {}

    def fake_plan(*a, **k):
        seen.update(k)
        return {"depart": a[4], "service_date": "2026-10-22", "day_type": "weekday", "itineraries": [_one(a[4])]}
    monkeypatch.setattr(server, "plan", fake_plan)
    monkeypatch.setattr(server, "_live_data", lambda now: pytest.fail("a tracked plan must not read live data"))
    monkeypatch.setattr(server, "_distributions", lambda: None)
    monkeypatch.setattr(server, "_alert_book", lambda ts: None)
    t = commute.track(HOME, WORK, "08:15", now=REGISTERED)
    at = ts(2026, 10, 22, 8, 15)
    assert server._serve_tracked(t, depart=at) == "served"
    assert seen["use_live"] is False and seen["live"] is None
    assert server._serve_tracked(t, depart=at) == "deduped"  # the scorecard's dedupe holds
    conn = sc.connect()
    row = conn.execute("SELECT kind, trip_key, depart, live_param FROM served_plans").fetchone()
    assert tuple(row) == ("tracked", t["trip_key"], at, 0)
    # a request served meanwhile is stored as itself
    q = f"/api/plan?from_lat={HOME['lat']}&from_lon={HOME['lon']}&to_lat={WORK['lat']}&to_lon={WORK['lon']}&depart={at + 7}"
    assert c.get(q).status_code == 200
    assert [r[0] for r in conn.execute("SELECT kind FROM served_plans ORDER BY id")] == ["tracked", "plan"]
    done = commute.serve_due(server._serve_tracked, now=ts(2026, 10, 23, 8, 15))
    assert done[0]["status"] == "served"


def test_commute_report_rejects_a_trip_that_is_not_an_object(client):
    c, _ = client
    r = c.post("/api/commute", json={"trips": ["abc"]})
    assert r.status_code == 400 and "object" in r.json()["detail"]
