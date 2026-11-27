import asyncio
from datetime import date

import httpx

from madridsim import config
from madridsim.logger import store, weather


def _body(times, temps, rain=None):
    rain = rain or [0.0] * len(times)
    one = {"hourly": {"time": times, "temperature_2m": temps, "precipitation": rain, "rain": rain,
                      "weather_code": [3 if t is not None else None for t in temps], "wind_speed_10m": [5.0] * len(times)}}
    return [one, one, one]  # centre, north, south


def _rows(conn):
    return {(r["point"], r["ts"]): (r["temperature_c"], r["source"])
            for r in conn.execute("SELECT * FROM weather_hourly")}


def test_archive_replaces_forecast_and_not_the_other_way(tmp_path):
    conn = store.connect(tmp_path / "w.sqlite")
    weather.upsert(conn, weather.hourly_rows(_body([3600, 7200], [10.0, 11.0]), "forecast", 1.0))
    weather.upsert(conn, weather.hourly_rows(_body([3600, 7200], [9.5, None]), "archive", 2.0))
    rows = _rows(conn)
    assert rows[("centre", 3600)] == (9.5, "archive")
    assert rows[("centre", 7200)] == (11.0, "forecast")  # archive hour without a temperature: skipped
    weather.upsert(conn, weather.hourly_rows(_body([3600, 7200], [12.0, 12.5]), "forecast", 3.0))
    rows = _rows(conn)
    assert rows[("north", 3600)] == (9.5, "archive")  # a later forecast doesn't overwrite the archive
    assert rows[("north", 7200)] == (12.5, "forecast")  # but does refresh an older forecast
    weather.upsert(conn, weather.hourly_rows(_body([3600], [9.7]), "archive", 4.0))
    assert _rows(conn)[("south", 3600)] == (9.7, "archive")  # archive revisions replace archive
    assert len(_rows(conn)) == 6


def test_hourly_rows_needs_every_point_and_drops_future_archive_hours():
    rows = weather.hourly_rows(_body([3600, 7200], [1.0, 2.0]), "archive", 0.0, not_after=3600)
    assert [(r[0], r[1]) for r in rows] == [("centre", 3600), ("north", 3600), ("south", 3600)]
    try:
        weather.hourly_rows({"hourly": {"time": [], "temperature_2m": []}}, "forecast", 0.0)
    except ValueError:
        pass
    else:
        raise AssertionError("one location for three points should fail")


def test_poll_records_forecast_and_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    conn = store.connect(tmp_path / "w.sqlite")
    seen = []

    def handler(req):
        seen.append(req.url)
        temps = [20.0, 21.0] if "archive" in req.url.host else [25.0, 26.0]
        return httpx.Response(200, json=_body([3600, 7200], temps))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await weather.WeatherLogger(conn).poll(client)
            return await weather.backfill(conn, client, date(2026, 10, 22), date(2026, 10, 23))

    assert asyncio.run(go()) == 6
    assert [u.host for u in seen] == ["api.open-meteo.com", "archive-api.open-meteo.com", "archive-api.open-meteo.com"]
    assert seen[0].params["timezone"] == "GMT" and seen[0].params["latitude"].count(",") == 2
    assert seen[2].params["start_date"] == "2026-10-22" and seen[2].params["end_date"] == "2026-10-23"
    assert {r["source"]: r["ok"] for r in conn.execute("SELECT * FROM polls")} == {"weather": 1, "weather_archive": 1}
    assert {v for v in _rows(conn).values()} == {(20.0, "archive"), (21.0, "archive")}
