import asyncio
import json
from pathlib import Path

import httpx
import pytest

from madridsim import config
from madridsim.logger import emt_alerts, seen, store
from madridsim.logger.emt_alerts import EmtAlertsLogger, active_emt_alerts, parse_alerts, store_alerts

# Trimmed from the live feed on 2026-10-27: alerts for routes 519 (line N19), 024 (line 24) and 001 (line 1).
FIXTURE = Path(__file__).parent / "fixtures" / "emt_servicealerts_sample.pb"
N19 = "B7CDFEF9-F763-4F7F-9DA4-E51BFB767495-N19"
L24 = "B2792E1B-B2EF-4DF1-9345-D9CD32CBF8A0-24"
L1 = "83CE98ED-80D5-467B-A841-BE088D79DB55-1"


@pytest.fixture(autouse=True)
def gtfs(tmp_path, monkeypatch):
    """Routes as in the real EMT GTFS: route 519 is line N19, and the line called "001" is route 361."""
    (tmp_path / "gtfs" / "emt").mkdir(parents=True)
    (tmp_path / "gtfs" / "emt" / "routes.txt").write_text(
        "route_id,agency_id,route_short_name\n001,EMT,1\n024,EMT,24\n361,EMT,001\n519,EMT,N19\n", encoding="utf-8")
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path / "gtfs")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    emt_alerts.route_lines.cache_clear()
    yield
    emt_alerts.route_lines.cache_clear()


def test_parse_real_feed_maps_route_ids_to_line_names():
    ts, alerts = parse_alerts(FIXTURE.read_bytes())
    assert ts == 1793061186
    assert set(alerts) == {N19, L24, L1}
    a = alerts[N19]
    assert a["notice_id"] == "B7CDFEF9-F763-4F7F-9DA4-E51BFB767495"
    assert (a["cause"], a["effect"]) == ("CONSTRUCTION", "DETOUR")
    assert (a["active_start"], a["active_end"]) == (1793055600, 1795906740)
    assert json.loads(a["active_periods"]) == [[1793055600, 1795906740]]
    assert a["header"].startswith("Obras: Huerta de Castañeda")
    assert a["url"].endswith(".pdf")
    assert a["entities"] == [("519", "N19", None, None)]  # empty stop_id -> None
    assert alerts[L24]["entities"] == [("024", "24", None, None)]
    assert alerts[L1]["entities"] == [("001", "1", None, None)]  # route 001 is line 1, not line "001"
    assert alerts[L1]["effect"] == "STOP_MOVED"


def test_without_gtfs_the_line_comes_from_the_alert_id(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path / "nowhere")
    emt_alerts.route_lines.cache_clear()
    _, alerts = parse_alerts(FIXTURE.read_bytes())
    assert {a["entities"][0][1] for a in alerts.values()} == {"N19", "24", "1"}


def _db(tmp_path):
    return store.connect(tmp_path / "t.sqlite")


def test_dedup_first_seen_last_seen_and_changes(tmp_path):
    conn = _db(tmp_path)
    _, alerts = parse_alerts(FIXTURE.read_bytes())
    assert store_alerts(conn, alerts, 100.0) == {N19, L24, L1}
    assert store_alerts(conn, alerts, 200.0) == set()  # unchanged: nothing rewritten
    del alerts[L24]
    alerts[N19] = dict(alerts[N19], description="ampliado")
    assert store_alerts(conn, alerts, 300.0) == {N19}
    rows = {r[0]: tuple(r[1:]) for r in conn.execute("SELECT alert_id, first_seen, last_seen, changed_at, description FROM emt_alerts")}
    assert rows[N19] == (100.0, 300.0, 300.0, "ampliado")
    assert rows[L24][:3] == (100.0, 200.0, 100.0)  # dropped out of the feed after the 200 s poll
    assert rows[L1][:3] == (100.0, 300.0, 100.0)
    assert conn.execute("SELECT COUNT(*) FROM emt_alerts").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM emt_alert_entities").fetchone()[0] == 3  # rewritten, not duplicated


def test_active_alerts_follow_the_feed_snapshot_and_the_periods(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    _, alerts = parse_alerts(FIXTURE.read_bytes())
    t0 = 1793061186.0  # N19's works run 1793055600-1795906740, the 24's detour 1793091600-1793106000 (later
    w24 = 1793095000  # that day), line 1's stop move ended at 1793037600
    monkeypatch.setattr(seen.time, "time", lambda: t0 + 500)
    assert active_emt_alerts(conn, t0) == []  # no poll logged yet
    for p in (t0, t0 + 180):
        store_alerts(conn, alerts, p)
        store.record_poll(conn, "emt_alerts", p, True, 200, len(alerts))
    now = active_emt_alerts(conn, t0 + 200)
    assert [a["alert_id"] for a in now] == [N19]
    n19 = now[0]
    assert n19["lines"] == ["N19"] and n19["stop_ids"] == []
    assert n19["routes"] == [{"route_id": "519", "line": "N19", "stop_id": None, "trip_id": None}]
    assert n19["periods"] == [(1793055600, 1795906740)] and n19["first_seen"] == t0
    assert (n19["cause"], n19["effect"], n19["start"], n19["end"]) == ("CONSTRUCTION", "DETOUR", 1793055600, 1795906740)
    # a future ts (planning ahead) uses the latest snapshot
    assert [a["alert_id"] for a in active_emt_alerts(conn, w24)] == [L24, N19]
    assert [a["alert_id"] for a in active_emt_alerts(conn, w24, lines=["N19", "1"])] == [N19]
    assert active_emt_alerts(conn, 1793106001, lines=["24"]) == []  # after the 24's period
    # the 24's alert leaves the feed: later snapshots no longer have it
    del alerts[L24]
    store_alerts(conn, alerts, t0 + 360)
    store.record_poll(conn, "emt_alerts", t0 + 360, True, 200, len(alerts))
    assert [a["alert_id"] for a in active_emt_alerts(conn, w24)] == [N19]
    assert active_emt_alerts(conn, t0 - 10) == []  # before the first poll


def test_snapshot_poll(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    monkeypatch.setattr(seen.time, "time", lambda: 10_000.0)
    for p, ok in ((1000.0, True), (1180.0, True), (1360.0, False)):
        store.record_poll(conn, "emt_alerts", p, ok)
    assert seen.snapshot_poll(conn, "emt_alerts", 1200) == 1180.0
    assert seen.snapshot_poll(conn, "emt_alerts", 1400) == 1180.0  # failed polls don't count
    assert seen.snapshot_poll(conn, "emt_alerts", 999) is None
    assert seen.snapshot_poll(conn, "emt_alerts", 1180 + 1801) is None  # logger gap: unknown
    assert seen.snapshot_poll(conn, "emt_alerts", 20_000) == 1180.0  # future: latest poll
    assert seen.snapshot_poll(conn, "traffic_incidents", 1200) is None


def test_poller_archives_raw_only_when_alerts_change(tmp_path):
    conn = _db(tmp_path)
    payload = FIXTURE.read_bytes()
    handler = lambda req: httpx.Response(200, content=payload)  # noqa: E731

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            lg = EmtAlertsLogger(conn)
            await lg.poll(client)
            await lg.poll(client)

    asyncio.run(go())
    polls = conn.execute("SELECT ok, n_rows, raw_path FROM polls WHERE source='emt_alerts' ORDER BY id").fetchall()
    assert [(p[0], p[1]) for p in polls] == [(1, 3), (1, 3)]
    assert polls[0][2] is not None and polls[1][2] is None
    assert conn.execute("SELECT COUNT(*) FROM emt_alerts WHERE last_seen > first_seen").fetchone()[0] == 3
