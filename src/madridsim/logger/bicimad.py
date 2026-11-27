"""BiciMAD (Madrid's public bikes, run by EMT) station availability, from the system's open GBFS 2.3 feed.

Source: https://madrid.publicbikesystem.net/customer/gbfs/v2/gbfs.json (PBSC, the operator's platform; anonymous,
no key, `ttl` 15 s). It holds the same stations and counts as EMT MobilityLabs' `v1|v2|v3/transport/bicimad/
stations/` (676-678 stations), which would cost one call of the shared MobilityLabs account's 20,000 a day per
poll; the EMT bus logger already uses most of those, so GBFS is the source and MobilityLabs is not polled.

- station_status (~290 KB, ~12 KB gzipped): every BICIMAD_INTERVAL s (default 180 s, 480 requests a day).
  bike_latest holds each station's current counts (all of them, every poll); bike_status gets a row only when a
  station's counts or state change (the history, like metro_boards).
- station_information (~560 KB: each station's area polygon): once a day (BICIMAD_INFO_INTERVAL), into
  bike_stations (id, name, position, capacity; the polygons are not kept).
No raw archive: the change rows are the record (a raw copy would be ~6 MB a day gzipped for little more).

Every request is a row in `polls` (sources "bicimad" and "bicimad_info"); the logger also writes an INFO line
once an hour with the requests made in the last hour and since midnight.
"""

from __future__ import annotations

import logging
import time

import httpx

from madridsim import config
from madridsim.logger import store

log = logging.getLogger("madridsim.logger")

STATUS_URL = config.BICIMAD_GBFS_URL + "en/station_status"
INFO_URL = config.BICIMAD_GBFS_URL + "en/station_information"

STATUS_FIELDS = ("bikes", "docks", "bikes_disabled", "docks_disabled", "can_rent", "can_return", "status")


def status_rows(body: dict) -> dict[str, tuple]:
    """station_status -> station_id -> (bikes, docks, bikes_disabled, docks_disabled, can_rent, can_return, status,
    last_reported). Stations without an id are skipped."""
    out = {}
    for s in (body.get("data") or {}).get("stations") or []:
        sid = str(s.get("station_id") or "")
        if not sid:
            continue
        out[sid] = (
            int(s.get("num_bikes_available") or 0), int(s.get("num_docks_available") or 0),
            int(s.get("num_bikes_disabled") or 0), int(s.get("num_docks_disabled") or 0),
            int(bool(s.get("is_renting"))) if s.get("is_installed", True) else 0,
            int(bool(s.get("is_returning"))) if s.get("is_installed", True) else 0,
            str(s.get("status") or ""), s.get("last_reported"),
        )
    return out


def info_rows(body: dict, updated_at: float) -> list[tuple]:
    """station_information -> rows for bike_stations: (station_id, name, short_name, lat, lon, capacity, address,
    updated_at). Stations without a position are skipped."""
    rows = []
    for s in (body.get("data") or {}).get("stations") or []:
        sid, lat, lon = str(s.get("station_id") or ""), s.get("lat"), s.get("lon")
        if not sid or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        rows.append((sid, s.get("name") or sid, s.get("short_name"), float(lat), float(lon),
                     s.get("capacity"), s.get("address"), updated_at))
    return rows


def changed(previous: dict[str, tuple], current: dict[str, tuple]) -> list[str]:
    """Stations whose counts or state differ from `previous` (last_reported alone doesn't count)."""
    return [sid for sid, row in current.items() if previous.get(sid, (None,))[:7] != row[:7]]


class BicimadLogger:
    source = "bicimad"

    def __init__(self, conn):
        self.conn = conn
        self.previous: dict[str, tuple] = {
            r[0]: tuple(r[1:]) for r in conn.execute(
                "SELECT station_id, bikes, docks, bikes_disabled, docks_disabled, can_rent, can_return, status, last_reported"
                " FROM bike_latest")}
        row = conn.execute("SELECT MAX(polled_at) FROM polls WHERE source = 'bicimad_info' AND ok = 1").fetchone()
        self.info_at = row[0] or 0.0
        self.requests: list[float] = []  # request times, for the hourly count line
        self.reported_at = time.time()

    @property
    def interval(self) -> int:
        return config.BICIMAD_INTERVAL

    async def _get(self, client: httpx.AsyncClient, source: str, url: str):
        polled_at = time.time()
        self.requests.append(polled_at)
        status = None
        try:
            resp = await client.get(url, timeout=30)
            status = resp.status_code
            resp.raise_for_status()
            return polled_at, status, resp.json()
        except Exception as exc:  # noqa: BLE001
            store.record_poll(self.conn, source, polled_at, False, status, error=repr(exc)[:500])
            self.conn.commit()
            raise

    async def poll(self, client: httpx.AsyncClient) -> None:
        if time.time() - self.info_at >= config.BICIMAD_INFO_INTERVAL:
            try:
                await self._poll_info(client)
            except Exception as exc:  # noqa: BLE001 - recorded in polls; the counts matter more
                log.warning("bicimad station list failed: %r", exc)
        await self._poll_status(client)
        self._report()

    async def _poll_info(self, client: httpx.AsyncClient) -> None:
        polled_at, status, body = await self._get(client, "bicimad_info", INFO_URL)
        rows = info_rows(body, polled_at)
        self.conn.executemany(
            "INSERT INTO bike_stations (station_id, name, short_name, lat, lon, capacity, address, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(station_id) DO UPDATE SET name=excluded.name,"
            " short_name=excluded.short_name, lat=excluded.lat, lon=excluded.lon, capacity=excluded.capacity,"
            " address=excluded.address, updated_at=excluded.updated_at", rows)
        store.record_poll(self.conn, "bicimad_info", polled_at, True, status, len(rows),
                          int((time.time() - polled_at) * 1000))
        self.conn.commit()
        self.info_at = polled_at

    async def _poll_status(self, client: httpx.AsyncClient) -> None:
        polled_at, status, body = await self._get(client, self.source, STATUS_URL)
        current = status_rows(body)
        if not current:
            store.record_poll(self.conn, self.source, polled_at, False, status, error="no stations in station_status")
            self.conn.commit()
            raise RuntimeError("bicimad: no stations in station_status")
        moved = changed(self.previous, current)
        poll_id = store.record_poll(self.conn, self.source, polled_at, True, status, len(moved),
                                    int((time.time() - polled_at) * 1000))
        self.conn.executemany(
            "INSERT INTO bike_status (poll_id, polled_at, station_id, bikes, docks, bikes_disabled, docks_disabled,"
            " can_rent, can_return, status, last_reported) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(poll_id, polled_at, sid, *current[sid]) for sid in moved])
        self.conn.executemany(
            "INSERT INTO bike_latest (station_id, bikes, docks, bikes_disabled, docks_disabled, can_rent, can_return,"
            " status, last_reported, polled_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(station_id) DO UPDATE SET"
            " bikes=excluded.bikes, docks=excluded.docks, bikes_disabled=excluded.bikes_disabled,"
            " docks_disabled=excluded.docks_disabled, can_rent=excluded.can_rent, can_return=excluded.can_return,"
            " status=excluded.status, last_reported=excluded.last_reported, polled_at=excluded.polled_at",
            [(sid, *row, polled_at) for sid, row in current.items()])
        self.conn.commit()
        self.previous = current

    def _report(self) -> None:
        """Once an hour: how many requests went to the feed (last hour, since local midnight)."""
        now = time.time()
        if now - self.reported_at < 3600:
            return
        lt = time.localtime(now)
        midnight = now - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)
        self.requests = [t for t in self.requests if t >= min(midnight, now - 3600)]
        log.info("bicimad: %d requests in the last hour, %d since midnight (GBFS, no API quota)",
                 sum(t >= now - 3600 for t in self.requests), sum(t >= midnight for t in self.requests))
        self.reported_at = now
