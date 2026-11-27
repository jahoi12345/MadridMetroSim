import asyncio

import httpx
import pytest
from google.transit import gtfs_realtime_pb2

from madridsim import config
from madridsim.logger import store
from madridsim.logger.renfe import renfe_loggers


def _positions_feed() -> bytes:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = 1_800_000_000
    ent = feed.entity.add(id="1")
    ent.vehicle.vehicle.id = "train-1"
    ent.vehicle.position.latitude, ent.vehicle.position.longitude = 40.4, -3.7
    return feed.SerializeToString()


def test_trip_update_failure_does_not_skip_vehicle_positions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url == config.RENFE_TRIP_UPDATES_URL:
            raise httpx.ReadTimeout("hung", request=req)
        return httpx.Response(200, content=_positions_feed())

    conn = store.connect(tmp_path / "t.sqlite")
    trips, positions = renfe_loggers(conn)
    assert (trips.source, positions.source) == ("renfe_trip_updates", "renfe_vehicle_positions")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(httpx.ReadTimeout):
                await trips.poll(client)
            await positions.poll(client)

    asyncio.run(go())
    polls = dict(conn.execute("SELECT source, ok FROM polls"))
    assert polls == {"renfe_trip_updates": 0, "renfe_vehicle_positions": 1}
    assert conn.execute("SELECT COUNT(*) FROM renfe_vehicle_positions").fetchone()[0] == 1


# ---------- cancelled trips and skipped stops ----------

FIXTURE = __import__("pathlib").Path(__file__).parent / "fixtures" / "renfe_trip_updates_sample.pb"


def test_trip_update_rows_keep_cancelled_trips_and_skipped_stops():
    """Trimmed from the real feed of 2026-10-22 05:58: a scheduled trip, a cancelled one (CANCELED and nothing else)
    and one running 40 min late whose next stops are SKIPPED."""
    from madridsim.logger.renfe import TRIP_UPDATE_COLUMNS, parse_feed, trip_update_rows

    rows = [dict(zip(TRIP_UPDATE_COLUMNS, r)) for r in trip_update_rows(7, parse_feed(FIXTURE.read_bytes()))]
    assert all(len(r) == len(TRIP_UPDATE_COLUMNS) for r in rows)
    by_trip = {}
    for r in rows:
        by_trip.setdefault(r["trip_id"], []).append(r)
    ok, = by_trip["1093J21509C2"]
    assert ok["trip_relationship"] is None and ok["stop_relationship"] is None and ok["arrival_delay"] == 0
    cancelled, = by_trip["1093J20417C4b"]
    assert cancelled["trip_relationship"] == "CANCELED" and cancelled["stop_id"] is None and cancelled["arrival_delay"] is None
    late = by_trip["1093J20003C3"]
    assert [r["stop_relationship"] for r in late] == [None, "SKIPPED", "SKIPPED"]
    assert late[0]["arrival_delay"] == 2400 and late[1]["arrival_time"] is None


def test_an_older_database_gets_the_new_columns_and_the_poll_stores_them(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)  # the table as it was before the relationship columns
    old.execute("CREATE TABLE renfe_trip_updates (poll_id INTEGER NOT NULL, feed_ts INTEGER, trip_id TEXT, route_id TEXT,"
                " start_date TEXT, stop_id TEXT, stop_sequence INTEGER, arrival_time INTEGER, arrival_delay INTEGER,"
                " departure_time INTEGER, departure_delay INTEGER)")
    old.execute("INSERT INTO renfe_trip_updates VALUES (1, 100, 'T', NULL, NULL, 'S', 1, 160, 60, NULL, NULL)")
    old.commit()
    old.close()
    conn = store.connect(path)
    trips, _ = renfe_loggers(conn)

    async def go():
        transport = httpx.MockTransport(lambda req: httpx.Response(200, content=FIXTURE.read_bytes()))
        async with httpx.AsyncClient(transport=transport) as client:
            await trips.poll(client)

    asyncio.run(go())
    assert conn.execute("SELECT trip_relationship FROM renfe_trip_updates WHERE trip_id='T'").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM renfe_trip_updates WHERE trip_relationship='CANCELED'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM renfe_trip_updates WHERE stop_relationship='SKIPPED'").fetchone()[0] == 2
    # the delays the lateness fit reads are unchanged: the cancelled trip's row has no stop and no arrival
    from madridsim.analysis.delays import stop_delays
    assert {r["trip_id"] for r in stop_delays(conn, 0, trip_ids=frozenset({"T", "1093J20417C4b", "1093J20003C3", "1093J21509C2"}))} \
        <= {"T", "1093J20003C3", "1093J21509C2"}
