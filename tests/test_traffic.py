import asyncio
from pathlib import Path

import httpx
import pytest

from madridsim import config
from madridsim.logger import store, traffic
from madridsim.logger.traffic import (TrafficIncidentsLogger, TrafficPointsLogger, active_traffic_incidents,
                                      build_point_set, decimal, parse_fecha_hora, parse_incidents, parse_iso_local,
                                      parse_pm, utm_to_latlon)

FIXTURES = Path(__file__).parent / "fixtures"
# Both trimmed from the live feeds on 2026-10-27: 5 measuring points (one error=S, one M-30 point with velocidad,
# one with a blank error flag) and 3 incidents.
PM = (FIXTURES / "traffic_pm_sample.xml").read_bytes()
INCIDENTS = (FIXTURES / "traffic_incidents_sample.xml").read_bytes()


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")


def test_decimal_comma_and_utm_to_latlon():
    assert decimal("436004,103195086") == pytest.approx(436004.103195086)
    assert decimal("4478418.16670066") == pytest.approx(4478418.16670066)
    assert decimal("") is None and decimal(None) is None and decimal("n/a") is None
    # point 6650 of the city's own pmed_ubicacion_09-2026.csv: utm_x/utm_y and its latitud/longitud
    lat, lon = utm_to_latlon(443747.677432301, 4478418.16670066)
    assert lat == pytest.approx(40.45452336912739, abs=1e-7)  # 1e-7 deg ~ 1 cm
    assert lon == pytest.approx(-3.66342052337203, abs=1e-7)
    # point 3396 straight from pm.xml's decimal-comma st_x/st_y (Calle Cea Bermudez)
    lat, lon = utm_to_latlon(decimal("439245,077843593"), decimal("4476756,38438309"))
    assert (round(lat, 5), round(lon, 5)) == (40.43924, -3.71636)


def test_local_times():
    # 2026-10-27 is winter time (UTC+1)
    assert parse_fecha_hora("27/10/2026 1:25:02") == 1793060702
    # 02:30 happens twice on 2026-10-25: first in summer time (UTC+2), then in winter time
    assert parse_fecha_hora("25/10/2026 2:30:00", fold=1) - parse_fecha_hora("25/10/2026 2:30:00") == 3600
    assert parse_iso_local("2026-03-14T01:09:12.0000000") == 1773446952
    assert parse_iso_local("") is None


def test_parse_pm():
    fecha, points = parse_pm(PM)
    assert fecha == "27/10/2026 1:25:02"
    by_id = {p["id"]: p for p in points}
    assert list(by_id) == [3409, 4739, 3396, 6639, 6656]
    assert by_id[3396]["intensidad"] == 80 and by_id[3396]["carga"] == 3 and by_id[3396]["error"] == 0
    assert by_id[3396]["x"] == pytest.approx(439245.077843593)
    assert by_id[4739]["error"] == 1  # error=S: kept, marked
    assert by_id[6639]["velocidad"] == 86 and by_id[3409]["velocidad"] is None
    assert by_id[6656]["nivel"] is None and by_id[6656]["error"] is None  # -1 and a blank flag
    assert traffic.reading(by_id[4739]) == (25, 0, 2, 0, None, 1)


def test_build_point_set_keeps_points_near_bus_shapes():
    _, points = parse_pm(PM)
    lat, lon = utm_to_latlon(decimal("439245,077843593"), decimal("4476756,38438309"))  # point 3396
    shapes = {"44": [[(lat - 0.001, lon + 0.0005), (lat + 0.001, lon + 0.0005)]],  # ~42 m east of 3396
              "N21": [[(lat + 0.0013, lon), (lat + 0.003, lon)]]}  # starts ~144 m north
    kept = build_point_set(points, shapes, 150, {3396: {"tipo": "URB", "distrito": 7}})
    assert [p["id"] for p in kept] == [3396]
    assert kept[0]["lines"] == "44;N21" and 40 < kept[0]["dist_m"] < 45
    assert (kept[0]["tipo"], kept[0]["distrito"]) == ("URB", 7)
    assert [p["id"] for p in build_point_set(points, shapes, 100)] == [3396]
    assert build_point_set(points, shapes, 100)[0]["lines"] == "44"


def _points():
    return {pid: {"lat": 40.4, "lon": -3.7, "dist_m": 1.0, "lines": "1", "tipo": "URB", "distrito": 1, "descripcion": None}
            for pid in (3409, 4739, 3396, 6639, 6656)}


def test_points_logger_change_only_keepalive_and_conditional_get(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TRAFFIC_KEEPALIVE_S", 900)
    conn = store.connect(tmp_path / "t.sqlite")
    pts = _points()
    del pts[3409]  # not near a bus route
    feeds = [
        PM,
        PM,  # same fecha_hora (served again without a 304): skipped
        PM.replace(b"1:25:02", b"1:30:02").replace(b"<intensidad>80<", b"<intensidad>95<"),
        None,  # 304
        PM.replace(b"1:25:02", b"1:40:02"),  # 15 min after the first: keepalive rows for everyone
    ]
    seen_headers = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.append(req.headers.get("if-none-match"))
        body = feeds.pop(0)
        if body is None:
            return httpx.Response(304)
        return httpx.Response(200, content=body, headers={"ETag": 'W/"abc"', "Last-Modified": "Tue, 27 Oct 2026 00:30:03 GMT"})

    lg = TrafficPointsLogger(conn, pts)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for _ in range(5):
                await lg.poll(client)

    asyncio.run(go())
    assert seen_headers == [None, 'W/"abc"', 'W/"abc"', 'W/"abc"', 'W/"abc"']
    rows = conn.execute("SELECT point_id, ts, intensidad, error FROM traffic_readings ORDER BY ts, point_id").fetchall()
    t0 = 1793060702
    first = [(r[0], r[2], r[3]) for r in rows if r[1] == t0]
    assert first == [(3396, 80, 0), (4739, 25, 1), (6639, 240, 0), (6656, 0, None)]  # 3409 not kept
    assert [tuple(r) for r in rows if r[1] == t0 + 300] == [(3396, t0 + 300, 95, 0)]  # only the change
    assert {r[0] for r in rows if r[1] == t0 + 900} == {3396, 4739, 6639, 6656}  # 3396 changed back; keepalive
    snaps = conn.execute("SELECT ts, n_points, n_kept, n_rows FROM traffic_snapshots ORDER BY ts").fetchall()
    assert [tuple(s) for s in snaps] == [(t0, 5, 4, 4), (t0 + 300, 5, 4, 1), (t0 + 900, 5, 4, 4)]
    polls = conn.execute("SELECT ok, http_status, n_rows, raw_path FROM polls WHERE source='traffic_pm' ORDER BY id").fetchall()
    assert [tuple(p) for p in polls] == [(1, 200, 4, None), (1, 200, 0, None), (1, 200, 1, None), (1, 304, 0, None),
                                         (1, 200, 4, None)]  # never archives the raw XML
    assert conn.execute("SELECT COUNT(*) FROM traffic_points").fetchone()[0] == 4
    assert lg.interval == traffic.PM_RETRY_S  # Last-Modified long past: look again soon


def test_points_logger_schedules_from_last_modified(tmp_path, monkeypatch):
    conn = store.connect(tmp_path / "t.sqlite")
    lg = TrafficPointsLogger(conn, _points())
    monkeypatch.setattr(traffic.time, "time", lambda: 1793061003.0 + 60)  # a minute after Last-Modified

    lg.last_modified = "Tue, 27 Oct 2026 00:30:03 GMT"  # = 1793061003
    lg._schedule()
    assert lg.interval == traffic.PM_PERIOD_S + traffic.PM_LAG_S - 60
    monkeypatch.setattr(traffic.time, "time", lambda: 1793061003.0 + 400)  # the next file is late
    lg._schedule()
    assert lg.interval == traffic.PM_RETRY_S


def test_incidents_parse_and_dedup(tmp_path):
    inc = parse_incidents(INCIDENTS)
    assert list(inc) == ["44719", "45670", "44873"]
    a = inc["44719"]
    assert (a["cod_tipo"], a["es_obras"], a["planificada"], a["prevista"], a["estado"]) == ("RMK", 1, 1, 0, 1)
    assert a["starts_at"] == 1773446952 and a["descripcion"].startswith("Túnel de pza. Castilla")
    assert (round(a["lat"], 4), round(a["lon"], 4)) == (40.4688, -3.6886)
    assert inc["44873"]["cod_tipo"] == "LCS" and inc["44873"]["es_obras"] == 0

    conn = store.connect(tmp_path / "t.sqlite")
    calls = [INCIDENTS, INCIDENTS, INCIDENTS.replace(b"<id_incidencia>44873</id_incidencia>", b"<id_incidencia>99999</id_incidencia>")]
    handler = lambda req: httpx.Response(200, content=calls.pop(0))  # noqa: E731
    lg = TrafficIncidentsLogger(conn)
    stamps = iter([1000.0, 1300.0, 1600.0])
    real_time = traffic.time.time

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for _ in range(3):
                t = next(stamps)
                traffic.time.time = lambda t=t: t
                try:
                    await lg.poll(client)
                finally:
                    traffic.time.time = real_time

    asyncio.run(go())
    rows = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, first_seen, last_seen FROM traffic_incidents")}
    assert rows == {"44719": (1000.0, 1600.0), "45670": (1000.0, 1600.0), "44873": (1000.0, 1300.0), "99999": (1600.0, 1600.0)}
    raw = [r[0] for r in conn.execute("SELECT raw_path FROM polls WHERE source='traffic_incidents' ORDER BY id")]
    assert raw[0] and raw[1] is None and raw[2]  # archived only when the feed changed
    traffic.time.time = lambda: 1650.0
    try:
        assert {r["id"] for r in active_traffic_incidents(conn, 1650.0)} == {"44719", "45670", "99999"}
        assert {r["id"] for r in active_traffic_incidents(conn, 1400.0)} == {"44719", "45670", "44873"}
    finally:
        traffic.time.time = real_time
