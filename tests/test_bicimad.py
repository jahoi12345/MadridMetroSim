"""BiciMAD: the logger source (logger/bicimad.py, GBFS) and the bike legs for the planner (routing/bicimad.py)."""

import asyncio
import json
import time
from datetime import datetime

import httpx
import pytest

from madridsim import config
from madridsim.logger import bicimad as feed
from madridsim.logger import store
from madridsim.routing import bicimad, walk


def status_body(**counts):
    """station_status for stations "1" (Sol), "2" (Bilbao), "3" (not installed); counts: id -> (bikes, docks)."""
    base = {"1": (5, 10), "2": (1, 20), "3": (0, 0)}
    base.update(counts)
    stations = []
    for sid, (b, d) in base.items():
        stations.append({"station_id": sid, "num_bikes_available": b, "num_docks_available": d, "num_bikes_disabled": 0,
                         "num_docks_disabled": 1, "is_installed": sid != "3", "is_renting": True, "is_returning": True,
                         "status": "IN_SERVICE" if sid != "3" else "NOT_IN_SERVICE", "last_reported": 1794436664})
    return {"last_updated": 1794436802, "ttl": 15, "data": {"stations": stations}}


INFO = {"data": {"stations": [
    {"station_id": "1", "name": "1 - Sol", "short_name": "1", "lat": 40.4169, "lon": -3.7035, "capacity": 24,
     "address": "Puerta del Sol", "station_area": {"type": "MultiPolygon", "coordinates": []}},
    {"station_id": "2", "name": "2 - Bilbao", "lat": 40.4290, "lon": -3.7020, "capacity": 20},
    {"station_id": "3", "name": "3 - Broken", "lat": 40.42, "lon": -3.70, "capacity": 20},
    {"station_id": "4", "name": "no position"},
]}}


# ---------- the feed ----------

def test_parse_status_and_info():
    rows = feed.status_rows(status_body())
    assert rows["1"][:7] == (5, 10, 0, 1, 1, 1, "IN_SERVICE")
    assert rows["3"][4:6] == (0, 0)  # not installed: neither renting nor returning
    info = feed.info_rows(INFO, 123.0)
    assert [r[0] for r in info] == ["1", "2", "3"] and info[0][1] == "1 - Sol" and info[0][5] == 24


def test_changed_ignores_report_times():
    a = feed.status_rows(status_body())
    b = feed.status_rows(status_body(**{"2": (0, 21)}))
    b["1"] = b["1"][:7] + (999,)
    assert feed.changed(a, b) == ["2"]
    assert sorted(feed.changed({}, a)) == ["1", "2", "3"]


def test_logger_polls(tmp_path, monkeypatch):
    calls = []
    bodies = iter([status_body(), status_body(**{"1": (4, 11)})])

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("station_information"):
            return httpx.Response(200, json=INFO)
        return httpx.Response(200, json=next(bodies))

    conn = store.connect(tmp_path / "logger.sqlite")
    log = feed.BicimadLogger(conn)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await log.poll(client)
            await log.poll(client)
    asyncio.run(run())
    assert [c.rsplit("/", 1)[-1] for c in calls] == ["station_information", "station_status", "station_status"]
    assert conn.execute("SELECT COUNT(*) FROM bike_stations").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM bike_latest").fetchone()[0] == 3
    assert tuple(conn.execute("SELECT bikes, docks FROM bike_latest WHERE station_id='1'").fetchone()) == (4, 11)
    # first poll: every station; second: only the one that changed
    assert [tuple(r) for r in conn.execute("SELECT station_id, bikes FROM bike_status ORDER BY rowid")] == \
        [("1", 5), ("2", 1), ("3", 0), ("1", 4)]
    polls = [tuple(r) for r in conn.execute("SELECT source, ok, n_rows FROM polls ORDER BY id")]
    assert polls == [("bicimad_info", 1, 3), ("bicimad", 1, 3), ("bicimad", 1, 1)]
    assert len(log.requests) == 3
    # a restarted logger carries on from bike_latest (no burst of "changes") and doesn't refetch the list
    again = feed.BicimadLogger(conn)
    assert again.previous["1"][:2] == (4, 11) and time.time() - again.info_at < 60


def test_logger_failure_is_recorded(tmp_path):
    conn = store.connect(tmp_path / "logger.sqlite")
    log = feed.BicimadLogger(conn)
    log.info_at = time.time()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as client:
            await log.poll(client)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run())
    assert tuple(conn.execute("SELECT source, ok, http_status FROM polls").fetchone()) == ("bicimad", 0, 503)


# ---------- availability ----------

@pytest.fixture
def logger_db(tmp_path, monkeypatch):
    path = tmp_path / "logger.sqlite"
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(bicimad, "_live", {"at": 0.0, "value": None})
    conn = store.connect(path)
    return conn


def _latest(conn, at, rows):
    conn.executemany("INSERT OR REPLACE INTO bike_latest (station_id, bikes, docks, bikes_disabled, docks_disabled,"
                     " can_rent, can_return, status, last_reported, polled_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     [(sid, b, d, 0, 0, 1, 1, "IN_SERVICE", at, at) for sid, b, d in rows])
    conn.commit()


def test_availability_prefers_a_fresh_logger(logger_db, monkeypatch):
    now = time.time()
    _latest(logger_db, now - 100, [("1", 3, 7)])
    monkeypatch.setattr(bicimad, "_get_json", lambda url: pytest.fail("fetched the feed"))
    a = bicimad.availability(now)
    assert a.source == "logger" and a.counts["1"] == bicimad.Count(3, 7, True, True)


def test_availability_falls_back_to_the_feed_and_caches(logger_db, monkeypatch):
    now = time.time()
    _latest(logger_db, now - 3600, [("1", 3, 7)])  # stale
    fetched = []
    monkeypatch.setattr(bicimad, "_get_json", lambda url: fetched.append(url) or status_body())
    a = bicimad.availability(now)
    assert a.source == "gbfs" and a.counts["2"].bikes == 1 and not a.counts["3"].can_rent
    bicimad.availability(now)
    assert len(fetched) == 1  # cached for FETCH_TTL_S


def test_availability_none_when_nothing_answers(logger_db, monkeypatch):
    def down(url):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(bicimad, "_get_json", down)
    assert bicimad.availability() is None


# ---------- options ----------

A, B = bicimad.Station("1", "1 - Sol", 40.4169, -3.7035), bicimad.Station("2", "2 - Bilbao", 40.4290, -3.7020)


def test_usable_stations_and_warnings():
    avail = bicimad.Availability({"1": bicimad.Count(0, 9), "2": bicimad.Count(2, 0)}, time.time(), "gbfs")
    assert not bicimad._ok(avail, A, take=True) and bicimad._ok(avail, A, take=False)
    assert bicimad._ok(avail, B, take=True) and not bicimad._ok(avail, B, take=False)
    assert bicimad._ok(None, A, take=True)  # unknown: assumed usable
    leg = {"kind": "bike", "from": "2 - Bilbao", "to": "1 - Sol", "bikes": 2, "docks": 5}
    assert bicimad._warnings([leg]) == ["Only 2 bikes at BiciMAD 2 - Bilbao right now"]
    assert bicimad._warnings([{**leg, "bikes": 1, "docks": 1}]) == [
        "Only 1 bike at BiciMAD 2 - Bilbao right now", "Only 1 free dock at BiciMAD 1 - Sol right now"]


def test_ride_seconds():
    # 14.5 km/h with 10% for one-way streets and lights: 1 km in about 4.5 min
    assert bicimad.ride_seconds(1000) == pytest.approx(1000 * 1.1 / (14.5 / 3.6))


def test_notes():
    assert bicimad.notes([{"legs": []}]) == []
    live = bicimad.notes([{"bike": {"availability": "live"}}])[0]
    assert "14.5 km/h" in live and "live bike and dock counts" in live
    assert "only known for leave-now" in bicimad.notes([{"bike": {"availability": "unknown"}}])[0]


needs_graph = pytest.mark.skipif(not walk.NPZ.exists(), reason="no OSM walk graph")


@needs_graph
def test_tree_cycles_on_streets():
    t = bicimad.Tree(A, 5000)
    eff = t.to(B)
    crow = bicimad._crow(A.lat, A.lon, B.lat, B.lon)
    assert crow < eff < 2 * crow
    metres, path = t.path(A, B)
    assert crow < metres <= eff + 1 and path[0] == (A.lat, A.lon) and path[-1] == (B.lat, B.lon)
    assert bicimad.Tree(A, 200).to(B) is None  # out of range


@pytest.fixture
def real_model():
    from madridsim.routing import planner
    from madridsim.routing.model import get_model

    if not walk.NPZ.exists() or not (config.GTFS_DIR / "metro").exists():
        pytest.skip("no network data")
    ts = datetime(2026, 11, 12, 9, 0).timestamp()
    midnight, t0 = planner.service_time(ts)
    return planner, get_model(midnight.date()), midnight, t0, ts


STATIONS = [bicimad.Station("33", "33 - Puerta del Sol", 40.41693, -3.70385),
            bicimad.Station("8", "8 - Metro Alonso Martínez", 40.42764, -3.69567),
            bicimad.Station("149", "149 - Plaza de Quito", 40.45589, -3.68957),
            bicimad.Station("132", "132 - Glorieta de Cuatro Caminos", 40.44685, -3.70388)]


@needs_graph
def test_options_on_the_real_network(real_model, monkeypatch):
    planner, model, midnight, t0, ts = real_model
    monkeypatch.setattr(bicimad, "stations", lambda: STATIONS)
    o, d = (40.4168, -3.7038), (40.4560, -3.6900)  # Sol -> near Plaza de Quito (Bernabéu)
    access = planner._access(model, planner._walk_options(model, *o), t0)
    egress = planner._walk_options(model, *d, reverse=True)
    avail = bicimad.Availability({"33": bicimad.Count(1, 9), "8": bicimad.Count(5, 9), "149": bicimad.Count(5, 2),
                                  "132": bicimad.Count(6, 9)}, ts, "gbfs")
    its = bicimad.options(model, *o, *d, midnight, t0, ts, access=access, egress_opts=egress, avail=avail)
    by = {it["summary"]: it for it in its}
    assert "BiciMAD" in by
    only = by["BiciMAD"]
    assert [l["type"] for l in only["legs"]] == ["walk", "transfer", "walk"]
    bike = only["legs"][1]
    assert bike["kind"] == "bike" and bike["from_station"] == "33" and bike["to_station"] == "149"
    assert bike["metres"] == 0 and bike["bike_metres"] > 4000 and bike["bikes"] == 1 and bike["docks"] == 2
    assert bike["seconds"] == pytest.approx(bike["ride_s"] + 120, abs=1)
    assert only["warnings"] == ["Only 1 bike at BiciMAD 33 - Puerta del Sol right now",
                                "Only 2 free docks at BiciMAD 149 - Plaza de Quito right now"]
    # legs follow each other in time
    for it in its:
        for a, b in zip(it["legs"], it["legs"][1:]):
            assert b["depart"] >= a["arrive"] - 1, it["summary"]
    first = [it for s, it in by.items() if s.startswith("BiciMAD → ")]
    last = [it for s, it in by.items() if s.endswith(" → BiciMAD")]
    assert first and first[0]["legs"][1]["kind"] == "bike" and first[0]["legs"][3]["type"] == "ride"
    assert last and last[0]["legs"][-2]["kind"] == "bike" and last[0]["legs"][-2]["from_station"] == "132"
    # the planner's simulation times a bike leg (a transfer, kind bike) with its seconds
    from madridsim.routing.montecarlo import Distributions
    planner._finish(only, ts, Distributions.default(), 300, None)
    assert only["sim"]["p50"] == pytest.approx(only["planned"]["minutes"], rel=0.15)
    assert only["walk_m"] == only["legs"][0]["metres"] + only["legs"][2]["metres"]  # cycling isn't walking


@needs_graph
def test_no_bikes_no_option(real_model, monkeypatch):
    planner, model, midnight, t0, ts = real_model
    monkeypatch.setattr(bicimad, "stations", lambda: STATIONS)
    o, d = (40.4168, -3.7038), (40.4560, -3.6900)
    access = planner._access(model, planner._walk_options(model, *o), t0)
    egress = planner._walk_options(model, *d, reverse=True)
    avail = bicimad.Availability({"33": bicimad.Count(0, 9), "8": bicimad.Count(5, 9), "149": bicimad.Count(5, 9),
                                  "132": bicimad.Count(6, 9)}, ts, "gbfs")
    its = bicimad.options(model, *o, *d, midnight, t0, ts, access=access, egress_opts=egress, avail=avail)
    assert not any(l.get("from_station") == "33" for it in its for l in it["legs"])
    assert "BiciMAD" not in {it["summary"] for it in its}  # Sol was the only station near the start
    assert all("warnings" not in it or "33" not in json.dumps(it["warnings"]) for it in its)
