"""Hourly weather for Madrid from Open-Meteo (https://open-meteo.com): no key, free for non-commercial use.
Weather data by Open-Meteo.com, CC BY 4.0 (attribution in README).

Each hourly poll fetches the forecast API with the last two days and today (`past_days=2&forecast_days=1`),
for three points in one request, and then the archive API (reanalysis, filled about a day behind) for the
last ARCHIVE_DAYS days up to yesterday. Rows are keyed by (point, hour); an archive value always replaces a
forecast one, a forecast never replaces an archive one, so the table converges on the archive. Times are
unix seconds (UTC hour starts), requested with timezone=GMT so DST changes can't shift them.

`backfill(conn, client, start, end)` loads the archive for any date range (`madridsim weather-backfill`).
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import httpx

from madridsim.logger import store

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
HOURLY = "temperature_2m,precipitation,rain,weather_code,wind_speed_10m"
ARCHIVE_DAYS = 7  # its newest days can still be model output that gets revised: re-read a week each hour (one request)
CHUNK_DAYS = 60  # archive requests per backfill call

# One grid cell each (the model grid is ~2-11 km): Puerta del Sol, Plaza de Castilla, Villaverde.
POINTS: Dict[str, Tuple[float, float]] = {
    "centre": (40.4168, -3.7038),
    "north": (40.4669, -3.6890),
    "south": (40.3480, -3.7100),
}

_UPSERT = """
INSERT INTO weather_hourly (point, ts, temperature_c, precipitation_mm, rain_mm, weather_code, wind_kmh,
                            source, updated_at)
VALUES (?,?,?,?,?,?,?,?,?)
ON CONFLICT(point, ts) DO UPDATE SET
    temperature_c = excluded.temperature_c, precipitation_mm = excluded.precipitation_mm,
    rain_mm = excluded.rain_mm, weather_code = excluded.weather_code, wind_kmh = excluded.wind_kmh,
    source = excluded.source, updated_at = excluded.updated_at
WHERE excluded.source = 'archive' OR weather_hourly.source = 'forecast'
"""


def _params(extra: dict) -> dict:
    names = list(POINTS)
    return {
        "latitude": ",".join(str(POINTS[n][0]) for n in names),
        "longitude": ",".join(str(POINTS[n][1]) for n in names),
        "hourly": HOURLY, "timezone": "GMT", "timeformat": "unixtime", **extra,
    }


def hourly_rows(body, source: str, updated_at: float, not_after: Optional[float] = None) -> List[tuple]:
    """Rows for weather_hourly from an Open-Meteo response (one location: an object; several: a list,
    in POINTS order). Hours without a temperature (archive not filled yet) are skipped, and so are
    hours after `not_after`."""
    bodies = body if isinstance(body, list) else [body]
    if len(bodies) != len(POINTS):
        raise ValueError(f"expected {len(POINTS)} locations, got {len(bodies)}")
    rows = []
    for name, b in zip(POINTS, bodies):
        h = b.get("hourly") or {}
        times = h.get("time") or []
        cols = [h.get(k) or [None] * len(times) for k in HOURLY.split(",")]
        for i, ts in enumerate(times):
            vals = [c[i] if i < len(c) else None for c in cols]
            if vals[0] is None or (not_after is not None and ts > not_after):
                continue
            temp, precip, rain, code, wind = vals
            rows.append((name, int(ts), temp, precip, rain, int(code) if code is not None else None, wind,
                         source, updated_at))
    return rows


def upsert(conn, rows: List[tuple]) -> None:
    conn.executemany(_UPSERT, rows)


async def _fetch(client: httpx.AsyncClient, source_name: str, url: str, params: dict, conn, source: str,
                 not_after: Optional[float] = None) -> int:
    polled_at = time.time()
    status = None
    try:
        resp = await client.get(url, params=params, timeout=30)
        status = resp.status_code
        resp.raise_for_status()
        body = resp.json()
        raw_path = store.archive_raw(source_name, polled_at, resp.content, "json")
        rows = hourly_rows(body, source, polled_at, not_after)
    except Exception as exc:  # noqa: BLE001
        store.record_poll(conn, source_name, polled_at, False, status, error=repr(exc)[:500])
        conn.commit()
        raise
    upsert(conn, rows)
    latency = int((time.time() - polled_at) * 1000)
    store.record_poll(conn, source_name, polled_at, True, status, len(rows), latency, raw_path=raw_path)
    conn.commit()
    return len(rows)


class WeatherLogger:
    source = "weather"
    interval = 3600

    def __init__(self, conn):
        self.conn = conn

    async def poll(self, client: httpx.AsyncClient) -> None:
        await _fetch(client, "weather", FORECAST_URL, _params({"past_days": 2, "forecast_days": 1}),
                     self.conn, "forecast")
        today = date.today()
        try:
            await _fetch(client, "weather_archive", ARCHIVE_URL, _params({
                "start_date": (today - timedelta(days=ARCHIVE_DAYS)).isoformat(),
                "end_date": (today - timedelta(days=1)).isoformat()}), self.conn, "archive", not_after=time.time())
        except Exception:  # noqa: BLE001 - recorded in polls; the forecast row is what matters now
            pass


async def backfill(conn, client: httpx.AsyncClient, start: date, end: Optional[date] = None) -> int:
    """Archive weather for start..end (inclusive, at most yesterday), in CHUNK_DAYS requests. Returns rows written."""
    end = min(end or date.today(), date.today() - timedelta(days=1))
    n = 0
    d = start
    while d <= end:
        stop = min(end, d + timedelta(days=CHUNK_DAYS - 1))
        n += await _fetch(client, "weather_archive", ARCHIVE_URL,
                          _params({"start_date": d.isoformat(), "end_date": stop.isoformat()}),
                          conn, "archive", not_after=time.time())
        d = stop + timedelta(days=1)
    return n


def summary(conn) -> dict:
    row = conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts), SUM(source='archive') FROM weather_hourly").fetchone()
    return {"rows": row[0], "first": row[1], "last": row[2], "archive_rows": row[3]}
