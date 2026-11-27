"""/api/plan with the trip's conditions read from the logger database: events, weather, fares, night notes."""
import sqlite3
from datetime import datetime

import pytest

from madridsim import config
from madridsim.routing import conditions
from madridsim.routing.montecarlo import Distributions

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
KICKOFF = datetime(2026, 11, 21, 21, 0).timestamp()


def _db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE events (source, external_id, name, url, venue, venue_name, lat, lon, start_ts, start_local, "
                 "time_known, end_ts, end_local, end_estimated, extra, first_seen, last_seen)")
    conn.execute("INSERT INTO events VALUES ('laliga','1','Real Madrid vs Celta',NULL,'bernabeu','Estadio Santiago Bernabéu',"
                 "0,0,?,'',1,?,'',1,NULL,?,?)", (KICKOFF, KICKOFF + 7200, KICKOFF - 9e5, KICKOFF - 86400))
    conn.execute("CREATE TABLE weather_hourly (point, ts, temperature_c, precipitation_mm, rain_mm, weather_code, wind_kmh, source, updated_at)")
    hour = int((KICKOFF - 3600) // 3600 * 3600)
    for p in ("centre", "north", "south"):
        conn.execute("INSERT INTO weather_hourly VALUES (?,?,?,?,?,?,?,?,?)", (p, hour, 12.0, 5.0, 5.0, 63, 8.0, "forecast", 0))
    conn.commit()
    return conn


def test_conditions_load_without_live_tables(tmp_path):
    conn = _db(tmp_path / "l.sqlite")
    c = conditions.load(conn, KICKOFF - 3600, now=KICKOFF - 3600)
    assert [e["name"] for e in c.events] == ["Real Madrid vs Celta"] and c.weather["centre"]["precipitation_mm"] == 5.0
    assert c.disruptions == []  # no metro_boards table: nothing, no error
    assert not conditions.load(None, KICKOFF)


@needs_gtfs
def test_api_plan_carries_fares_events_and_weather(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from madridsim.api import server

    path = tmp_path / "logger.sqlite"
    _db(path).close()
    monkeypatch.setattr(server, "_db", lambda: sqlite3.connect(path))
    monkeypatch.setattr(server, "_distributions", Distributions.default)
    server._conditions_cache.clear()
    r = TestClient(server.app).get("/api/plan", params={"from_lat": 40.4169, "from_lon": -3.7035, "to_lat": 40.4530,
                                                        "to_lon": -3.6882, "depart": KICKOFF - 3600, "runs": 200})
    assert r.status_code == 200
    res = r.json()
    kinds = [n["kind"] for n in res["service_notes"]]
    assert "event" in kinds and "weather" in kinds
    its = res["itineraries"]
    assert all("fare" in it for it in its) and any(it["fare"]["total"] > 0 for it in its)
    assert any(it.get("events") for it in its) and all("weather_walk" in it for it in its if it["legs"][0]["type"] == "walk")
    es = TestClient(server.app).get("/api/plan", params={"from_lat": 40.4169, "from_lon": -3.7035, "to_lat": 40.4530,
                                                         "to_lon": -3.6882, "depart": KICKOFF - 3600, "runs": 200, "lang": "es"}).json()
    assert any(n["text"].startswith("Lluvia fuerte") for n in es["service_notes"])
