"""Renfe GTFS-Realtime (trip updates + vehicle positions). Public, no key. National feed; filter to Madrid later."""

import time

import httpx
from google.transit import gtfs_realtime_pb2

from madridsim import config
from madridsim.logger import store


def parse_feed(payload: bytes) -> gtfs_realtime_pb2.FeedMessage:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(payload)
    return feed


TRIP_UPDATE_COLUMNS = ("poll_id", "feed_ts", "trip_id", "route_id", "start_date", "stop_id", "stop_sequence",
                       "arrival_time", "arrival_delay", "departure_time", "departure_delay",
                       "trip_relationship", "stop_relationship")


def _relationship(enum, msg) -> str | None:
    """The schedule_relationship of a trip or stop update by name, or None when SCHEDULED (the default) or unset."""
    try:
        value = msg.schedule_relationship
        return None if value == 0 else enum.Name(value)
    except (AttributeError, ValueError):  # an older binding, or a value it doesn't know
        value = getattr(msg, "schedule_relationship", 0)
        return str(value) if value else None


def trip_update_rows(poll_id: int, feed) -> list[tuple]:
    """One row per stop update (TRIP_UPDATE_COLUMNS). A trip with no stop updates gets one row with no stop when it
    carries a delay or isn't simply scheduled: Renfe sends cancelled trips that way (schedule_relationship
    CANCELED, nothing else), and partly cancelled runs mark their remaining stops SKIPPED."""
    rows = []
    feed_ts = feed.header.timestamp or None
    trip_enum = gtfs_realtime_pb2.TripDescriptor.ScheduleRelationship
    stop_enum = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.ScheduleRelationship
    for ent in feed.entity:
        if not ent.HasField("trip_update"):
            continue
        tu = ent.trip_update
        trip_rel = _relationship(trip_enum, tu.trip)
        for stu in tu.stop_time_update:
            arr = stu.arrival if stu.HasField("arrival") else None
            dep = stu.departure if stu.HasField("departure") else None
            rows.append((
                poll_id, feed_ts, tu.trip.trip_id, tu.trip.route_id or None, tu.trip.start_date or None,
                stu.stop_id or None, stu.stop_sequence or None,
                arr.time or None if arr else None, arr.delay if arr and arr.HasField("delay") else None,
                dep.time or None if dep else None, dep.delay if dep and dep.HasField("delay") else None,
                trip_rel, _relationship(stop_enum, stu),
            ))
        if not tu.stop_time_update and (tu.HasField("delay") or trip_rel):
            delay = tu.delay if tu.HasField("delay") else None
            rows.append((poll_id, feed_ts, tu.trip.trip_id, tu.trip.route_id or None, tu.trip.start_date or None,
                         None, None, None, delay, None, delay, trip_rel, None))
    return rows


def vehicle_rows(poll_id: int, feed) -> list[tuple]:
    rows = []
    feed_ts = feed.header.timestamp or None
    for ent in feed.entity:
        if not ent.HasField("vehicle"):
            continue
        v = ent.vehicle
        rows.append((
            poll_id, feed_ts, v.trip.trip_id or None, v.vehicle.id or v.vehicle.label or None,
            v.position.latitude if v.HasField("position") else None,
            v.position.longitude if v.HasField("position") else None,
            v.stop_id or None, v.current_status, v.timestamp or None,
        ))
    return rows


class RenfeFeed:
    """One Renfe feed, polled on its own loop (see `renfe_loggers`). Renfe's trip_updates endpoint hangs
    past the timeout on ~1% of polls; when both feeds were fetched one after the other, such a failure
    also skipped that cycle's vehicle positions, without recording it, and delayed both by the backoff."""

    def __init__(self, conn, kind: str, url: str, to_rows, table: str, ncols: int, columns: tuple[str, ...] | None = None):
        self.conn = conn
        self.source = f"renfe_{kind}"
        self.url, self.to_rows, self.table, self.ncols = url, to_rows, table, ncols
        self.columns = columns  # named, so the table may have more columns than these

    @property
    def interval(self) -> int:
        return config.RENFE_INTERVAL

    async def poll(self, client: httpx.AsyncClient) -> None:
        polled_at = time.time()
        status = None
        try:
            resp = await client.get(self.url, timeout=20)
            status = resp.status_code
            resp.raise_for_status()
            raw_path = store.archive_raw(self.source, polled_at, resp.content, "pb")
            feed = parse_feed(resp.content)
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, self.source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            raise
        latency = int((time.time() - polled_at) * 1000)
        poll_id = store.record_poll(self.conn, self.source, polled_at, True, status, len(feed.entity), latency, raw_path=raw_path)
        cols = f" ({', '.join(self.columns)})" if self.columns else ""
        self.conn.executemany(f"INSERT INTO {self.table}{cols} VALUES ({','.join('?' * self.ncols)})", self.to_rows(poll_id, feed))
        self.conn.commit()


def renfe_loggers(conn) -> list[RenfeFeed]:
    """Trip updates and vehicle positions, each polled independently."""
    return [
        RenfeFeed(conn, "trip_updates", config.RENFE_TRIP_UPDATES_URL, trip_update_rows, "renfe_trip_updates",
                  len(TRIP_UPDATE_COLUMNS), TRIP_UPDATE_COLUMNS),
        RenfeFeed(conn, "vehicle_positions", config.RENFE_VEHICLE_POSITIONS_URL, vehicle_rows, "renfe_vehicle_positions", 9),
    ]
