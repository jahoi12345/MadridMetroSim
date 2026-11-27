"""Shared live ETA links (api/share.py): what is stored, expiry, the phone's progress, and where the traveller is."""

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from madridsim.api import share

T0 = 1_800_000_000.0  # a fixed "now"


@pytest.fixture(autouse=True)
def shares_db(tmp_path, monkeypatch):
    path = tmp_path / "shares.sqlite"
    monkeypatch.setenv("MADRIDSIM_SHARES", str(path))
    share._timeline_cache.clear()
    monkeypatch.setattr(share, "_live_departure", lambda leg, ready, now: None)  # no live data unless a test says
    return path


def line(lat0, lon0, lat1, lon1, n=11):
    return [[lat0 + (lat1 - lat0) * i / (n - 1), lon0 + (lon1 - lon0) * i / (n - 1)] for i in range(n)]


def itinerary(start=T0 + 600):
    """Walk 5 min (~600 m north), wait 2 min, ride Metro 1 for 10 min, walk 5 min."""
    w1 = line(40.4100, -3.7000, 40.4154, -3.7000)
    ride = line(40.4154, -3.7000, 40.4400, -3.7000)
    w2 = line(40.4400, -3.7000, 40.4420, -3.6990)
    return {"summary": "Metro 1", "sim": {"p50": 22}, "legs": [
        {"type": "walk", "from": "Start", "to": "Sol", "metres": 600, "seconds": 300, "depart": start,
         "arrive": start + 300, "path": w1, "secret": "dropped"},
        {"type": "ride", "mode": "metro", "line": "1", "color": "#38A3DC", "headsign": "Pinar de Chamartín",
         "from": "Sol", "to": "Bilbao", "from_stop": "M:SOL|1", "to_stop": "M:BILBAO|1", "stops": 3,
         "ready": start + 300, "depart": start + 420, "arrive": start + 1020, "path": ride, "_live": {"times": [1]}},
        {"type": "walk", "from": "Bilbao", "to": "Destination", "metres": 250, "seconds": 300, "depart": start + 1020,
         "arrive": start + 1320, "path": w2},
    ]}


def make(**kw):
    body = {"itinerary": itinerary(), "destination": "Café", "source": "app", **kw}
    return share.create(body, now=T0)


# ---------- what is stored ----------

def test_clean_keeps_the_trip_only():
    it = share.clean_itinerary(itinerary(), hide=False)
    assert [l["type"] for l in it["legs"]] == ["walk", "ride", "walk"]
    assert "secret" not in it["legs"][0] and "_live" not in it["legs"][1] and "sim" not in it
    assert it["legs"][1]["line"] == "1" and it["legs"][1]["from_stop"] == "M:SOL|1"
    assert all(len(str(c).split(".")[-1]) <= 5 for p in it["legs"][0]["path"] for c in p)  # ~1 m


def test_start_of_first_walk_is_hidden():
    full = itinerary()["legs"][0]["path"]
    cut = share.clean_itinerary(itinerary())["legs"][0]["path"]
    assert share._metres(full[0], cut[0]) == pytest.approx(share.HIDE_START_M, abs=2)
    assert cut[-1] == [round(c, 5) for c in full[-1]]
    assert share.clean_itinerary(itinerary(), hide=False)["legs"][0]["path"][0] == [round(c, 5) for c in full[0]]


@pytest.mark.parametrize("bad", [None, {}, {"legs": []}, {"legs": [{"type": "fly", "depart": 1, "arrive": 2}]},
                                 {"legs": [{"type": "walk", "depart": "x", "arrive": 2}]}])
def test_bad_itineraries(bad):
    with pytest.raises(ValueError):
        share.clean_itinerary(bad)


def test_long_paths_are_thinned():
    it = itinerary()
    it["legs"][1]["path"] = line(40.41, -3.70, 40.44, -3.70, n=5000)
    p = share.clean_itinerary(it)["legs"][1]["path"]
    assert len(p) <= share.MAX_PATH_POINTS + 2 and p[-1] == [40.44, -3.7]


# ---------- tokens and expiry ----------

def test_create_and_expire():
    made = make()
    assert len(made["token"]) >= 24 and made["token"] != make()["token"]
    assert made["expires_at"] == pytest.approx(T0 + 600 + 1320 + share.TTL_AFTER_ARRIVAL_S)
    s = share.load(made["token"], now=T0 + 3000)
    assert s["destination"] == "Café" and s["itinerary"]["legs"][2]["arrive"] == T0 + 600 + 1320
    assert share.load(made["token"], now=made["expires_at"] + 1) is None
    assert share.load("nope-not-a-token", now=T0) is None


def test_start_shifts_the_legs():
    made = make(start=T0 + 900)  # left 5 min later than planned
    s = share.load(made["token"], now=T0)
    assert s["itinerary"]["legs"][0]["depart"] == T0 + 900 and s["itinerary"]["legs"][1]["ready"] == T0 + 900 + 300
    assert made["arrive"] == T0 + 900 + 1320


def test_too_far_ahead_or_over():
    with pytest.raises(ValueError):
        share.create({"itinerary": itinerary(start=T0 + 2 * 86400)}, now=T0)
    with pytest.raises(ValueError):
        share.create({"itinerary": itinerary(start=T0 - 6 * 3600)}, now=T0)


def test_expired_rows_are_purged(shares_db):
    old = make()
    share.create({"itinerary": itinerary(start=T0 + 86000)}, now=T0 + 20_000)  # purges what expired by then
    import sqlite3
    tokens = {r[0] for r in sqlite3.connect(shares_db).execute("SELECT token FROM shares")}
    assert old["token"] not in tokens and len(tokens) == 1


# ---------- progress from the phone ----------

def times(shift=0):
    s = T0 + 600
    return [[s, s + 300], [s + 420 + shift, s + 1020 + shift], [s + 1020 + shift, s + 1320 + shift]]


def test_progress_is_kept_and_used():
    tok = make()["token"]
    r = share.record_progress(tok, {"leg": 1, "phase": "wait", "eta": T0 + 1920 + 240, "missed": True,
                                    "times": times(240)}, now=T0 + 800)
    assert r["stored"]
    s = share.load(tok, now=T0 + 960)
    assert s["progress"]["missed"] and s["missed_count"] == 1
    v = share.view(s, now=T0 + 960)
    assert v["timeline"]["source"] == "app" and v["timeline"]["eta"] == T0 + 1920 + 240
    assert v["position"]["phase"] == "wait" and v["position"]["leg"] == 1  # the later train isn't here yet
    # 20 minutes without news: the phone's last times still stand, marked stale
    assert share.view(share.load(tok, now=T0 + 800 + 1300), now=T0 + 800 + 1300)["timeline"]["source"] == "app_stale"


def test_progress_validation_and_throttle():
    tok = make()["token"]
    for bad in [{"leg": 9, "phase": "walk", "eta": T0}, {"leg": 0, "phase": "fly", "eta": T0},
                {"leg": 0, "phase": "walk", "eta": "soon"}, {"leg": 0, "phase": "walk", "eta": T0, "times": [[1, 2]]}]:
        with pytest.raises(ValueError):
            share.record_progress(tok, bad, now=T0)
    with pytest.raises(KeyError):
        share.record_progress("x" * 24, {"leg": 0, "phase": "walk", "eta": T0}, now=T0)
    assert share.record_progress(tok, {"leg": 0, "phase": "walk", "eta": T0 + 1900}, now=T0 + 700)["stored"]
    assert not share.record_progress(tok, {"leg": 0, "phase": "walk", "eta": T0 + 1900}, now=T0 + 702)["stored"]


def test_progress_extends_expiry_but_not_forever():
    made = make()
    late = share.record_progress(made["token"], {"leg": 1, "phase": "wait", "eta": T0 + 5 * 3600}, now=T0 + 900)
    assert late["expires_at"] == T0 + 5 * 3600 + share.TTL_AFTER_ARRIVAL_S
    share.record_progress(made["token"], {"leg": 1, "phase": "wait", "eta": T0 + 20 * 3600}, now=T0 + 6 * 3600)
    far = share.record_progress(made["token"], {"leg": 1, "phase": "wait", "eta": T0 + 43 * 3600}, now=T0 + 20 * 3600)
    assert far["expires_at"] == made["created_at"] + share.MAX_LIFETIME_S


def test_ended_trip():
    tok = make()["token"]
    share.record_progress(tok, {"leg": 1, "phase": "ride", "eta": T0 + 1920, "ended": True}, now=T0 + 1100)
    v = share.view(share.load(tok, now=T0 + 1150), now=T0 + 1150)
    assert v["position"]["status"] == "ended"


# ---------- where the traveller is ----------

def test_position_through_the_trip():
    legs = share.clean_itinerary(itinerary(), hide=False)["legs"]
    tt = times()
    s = T0 + 600
    assert share.position(legs, tt, s - 60)["status"] == "upcoming"
    p = share.position(legs, tt, s + 150)
    assert (p["leg"], p["phase"], p["fraction"]) == (0, "walk", 0.5)
    assert p["lat"] == pytest.approx((40.4100 + 40.4154) / 2, abs=1e-4)
    w = share.position(legs, tt, s + 360)
    assert (w["leg"], w["phase"]) == (1, "wait") and w["lat"] == pytest.approx(40.4154, abs=1e-5)
    r = share.position(legs, tt, s + 720)
    assert (r["leg"], r["phase"]) == (1, "ride") and 40.4154 < r["lat"] < 40.44
    assert share.position(legs, tt, s + 1400)["status"] == "arrived"


def test_bike_leg_phase():
    assert share._phase({"type": "transfer", "kind": "bike"}) == "bike"
    assert share._phase({"type": "transfer", "kind": "walk"}) == "change"


def test_live_retime_moves_the_next_ride(monkeypatch):
    tok = make()["token"]
    s = T0 + 600
    monkeypatch.setattr(share, "_live_departure", lambda leg, ready, now: s + 420 + 180)  # the train is 3 min later
    v = share.view(share.load(tok, now=s + 100), now=s + 100)
    assert v["timeline"]["source"] == "live" and v["timeline"]["live_legs"] == [1]
    assert v["timeline"]["times"][1] == [s + 600, s + 1200] and v["timeline"]["eta"] == s + 1500
    # once the train has gone, nothing to re-time
    assert share.view(share.load(tok, now=s + 900), now=s + 900)["timeline"]["source"] == "plan"


def test_live_retime_ignores_small_moves(monkeypatch):
    tok = make()["token"]
    s = T0 + 600
    monkeypatch.setattr(share, "_live_departure", lambda leg, ready, now: s + 420 + 10)
    tl = share.view(share.load(tok, now=s + 100), now=s + 100)["timeline"]
    assert tl["times"][1][0] == s + 420 and tl["live_legs"] == [1]


# ---------- the endpoints ----------

@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(share.router)
    return TestClient(app)


def test_api_round_trip(client):
    import time

    now = time.time()
    r = client.post("/api/share?lang=es", json={"itinerary": itinerary(start=now + 60), "destination": "Café"},
                    headers={"x-forwarded-proto": "https", "x-forwarded-host": "madridmetro.example.ts.net"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["url"] == f"https://madridmetro.example.ts.net/static/share.html?t={body['token']}"
    assert body["tailnet_only"] and "tailnet" in body["note"]
    g = client.get(f"/api/share/{body['token']}")
    assert g.status_code == 200
    v = g.json()
    assert v["destination"] == "Café" and v["position"]["status"] == "upcoming" and v["timeline"]["source"] == "plan"
    p = client.post(f"/api/share/{body['token']}/progress", json={"leg": 0, "phase": "walk", "eta": now + 1500})
    assert p.status_code == 200 and p.json()["stored"]
    assert client.get(f"/api/share/{body['token']}").json()["timeline"]["eta"] == pytest.approx(now + 1500)


def test_api_errors(client):
    assert client.get("/api/share/" + "a" * 24).status_code == 404
    assert client.post("/api/share", json={"itinerary": {"legs": []}}).status_code == 400
    assert client.post("/api/share", content=b"{not json").status_code == 400
    assert client.post("/api/share/" + "a" * 24 + "/progress", json={"leg": 0, "phase": "walk", "eta": 1}).status_code == 404
    huge = {"itinerary": itinerary(), "pad": "x" * (share.MAX_BODY_BYTES + 10)}
    assert client.post("/api/share", json=huge).status_code == 413


def test_link_uses_the_request_host(client):
    import time

    r = client.post("/api/share", json={"itinerary": itinerary(start=time.time() + 60)})
    assert r.json()["url"].startswith("http://testserver/static/share.html?t=")
    assert not math.isnan(r.json()["expires_at"])
