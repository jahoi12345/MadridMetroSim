"""/api/status and /api/health: the live transit feeds and the logger's other data sources, listed apart."""
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from madridsim import config
from madridsim.api import server
from madridsim.logger import store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(server, "load_network", lambda: SimpleNamespace(sources={}))
    monkeypatch.setattr(server, "_disk_usage", lambda: {"db_bytes": 0, "raw_bytes": 0, "raw_files": 0})
    return TestClient(server.app)


def test_every_source_has_an_interval():
    assert set(server.LIVE_SOURCES + server.OTHER_SOURCES) == set(server.INTERVALS)
    assert not set(server.LIVE_SOURCES) & set(server.OTHER_SOURCES)


def test_status_without_a_database(client):
    data = client.get("/api/status").json()
    assert [s["source"] for s in data["sources"]] == server.LIVE_SOURCES
    assert [s["source"] for s in data["other_sources"]] == server.OTHER_SOURCES
    assert {s["state"] for s in data["sources"] + data["other_sources"]} == {"never"}


def test_status_states_scale_with_each_sources_interval(client):
    now = time.time()
    conn = store.connect(config.DB_PATH)
    store.record_poll(conn, "metro", now - 10, True, 200, 300, 120)
    store.record_poll(conn, "emt", now - 3600, True, 200, 10, 90)            # 60 s feed, silent for an hour
    store.record_poll(conn, "weather", now - 2 * 3600, True, 200, 72, 300)   # hourly: two hours is fine
    store.record_poll(conn, "weather_archive", now - 6 * 3600, True, 200, 72, 300)  # six hours: stopped
    store.record_poll(conn, "events_laliga", now - 2 * 86400, True, 200, 19, 400)  # daily: two days is fine
    store.record_poll(conn, "events_ucl", now - 60, False, 500, error="boom")
    store.record_poll(conn, "traffic_pm", now - 300, True, 304, 0, 50)
    conn.commit()
    conn.close()
    data = client.get("/api/status").json()
    live = {s["source"]: s["state"] for s in data["sources"]}
    other = {s["source"]: s for s in data["other_sources"]}
    assert live == {"metro": "ok", "renfe_trip_updates": "never", "renfe_vehicle_positions": "never", "emt": "stopped"}
    assert {k: v["state"] for k, v in other.items()} == {
        "emt_alerts": "never", "traffic_pm": "ok", "traffic_incidents": "never", "weather": "ok",
        "weather_archive": "stopped", "events_laliga": "ok", "events_ucl": "failing", "events_arena": "never",
        "events_ifema": "never", "bicimad": "never", "bicimad_info": "never"}
    assert other["events_laliga"]["interval"] == 86400
    assert other["events_ucl"]["last_error"]["error"] == "boom"

    health = client.get("/api/health?hours=3").json()
    assert set(health["sources"]) == set(server.LIVE_SOURCES + server.OTHER_SOURCES)
    assert sum(b["polls"] for b in health["sources"]["weather"]) == 1
    assert sum(b["ok"] for b in health["sources"]["events_ucl"]) == 0
