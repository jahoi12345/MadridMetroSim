import asyncio
from pathlib import Path

import httpx
import pytest

from madridsim import config
from madridsim.logger import store
from datetime import datetime

from madridsim.logger.metro import MetroLogger, board_status, is_expired, parse_boards

FIXTURE = Path(__file__).parent / "fixtures" / "teleindicadores_sample.xml"


def test_parse_real_capture():
    boards = parse_boards(FIXTURE.read_bytes())
    assert len(boards) == 477
    sol_l1 = [b for b in boards if b["station_name"] == "Sol" and b["line"] == "1"]
    assert {b["destination"] for b in sol_l1} == {"Valdecarros", "Pinar de Chamartín"}
    assert all(b["issued_at"] for b in boards)
    assert all(b["next_min"] is None or 0 <= b["next_min"] <= 60 for b in boards)


def test_parse_rejects_unexpected_root():
    with pytest.raises(ValueError):
        parse_boards(b"<html></html>")


ISSUED = "2026-10-22T08:00:00.000+02:00"


def _xml(next_min: str, issued: str = ISSUED, following: str = "9") -> bytes:
    return f"""<VtelindicadoresCollection><Vtelindicadores>
    <linea>1</linea><nombreli>X</nombreli><estaciontel>1</estaciontel><idnumerica>112</idnumerica>
    <nombreest>Sol</nombreest><anden>1</anden><sentido>Valdecarros</sentido>
    <proximo>{next_min}</proximo><siguiente>{following}</siguiente>
    <FECHAHORAEMISIONPREVISION>{issued}</FECHAHORAEMISIONPREVISION>
    </Vtelindicadores></VtelindicadoresCollection>""".encode()


def test_logger_stores_only_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    responses = iter([_xml("3"), _xml("3"), _xml("2")])
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=next(responses)))
    conn = store.connect(tmp_path / "t.sqlite")
    logger = MetroLogger(conn)

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            for _ in range(3):
                await logger.poll(client)

    asyncio.run(go())
    assert conn.execute("SELECT COUNT(*) FROM polls WHERE ok=1").fetchone()[0] == 3
    assert [r[0] for r in conn.execute("SELECT next_min FROM metro_boards ORDER BY polled_at")] == [3, 2]
    assert conn.execute("SELECT next_min FROM metro_latest").fetchone()[0] == 2
    assert len(list((tmp_path / "raw" / "metro").rglob("*.xml.gz"))) >= 1


def test_logger_detects_arrivals_online(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    # 1 -> 0: an arrival (first of the chain, no gap). The 0 then freezes, a new countdown starts,
    # 1 -> 0 again: second arrival, with the gap between the two 0s' issue times.
    T = datetime.fromisoformat("2026-10-22T08:00:00+02:00").timestamp()
    issued = ["08:00:00", "08:00:40", "08:00:40", "08:01:30", "08:02:30", "08:04:25"]
    values = ["1", "0", "0", "3", "1", "0"]
    responses = iter([_xml(v, f"2026-10-22T{i}.000+02:00") for v, i in zip(values, issued)])
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=next(responses)))
    conn = store.connect(tmp_path / "t.sqlite")
    logger = MetroLogger(conn)
    clock = iter([T + 10, T + 45, T + 75, T + 100, T + 160, T + 270])
    logger.clock = lambda: next(clock)

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            for _ in range(6):
                await logger.poll(client)

    asyncio.run(go())
    rows = [tuple(r) for r in conn.execute("SELECT arrived_at - ?, headway_s FROM metro_arrivals ORDER BY arrived_at", (T,))]
    assert rows == [(40.0, None), (265.0, 225.0)]


def test_logger_detects_arrival_after_blank_proximo(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    # proximo is blank and the nearest train (3 min) is in siguiente; the next poll shows a fresh 0.
    T = datetime.fromisoformat("2026-10-22T08:00:00+02:00").timestamp()
    responses = iter([_xml("", "2026-10-22T08:00:00.000+02:00", following="3"),
                      _xml("0", "2026-10-22T08:00:40.000+02:00", following="")])
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=next(responses)))
    conn = store.connect(tmp_path / "t.sqlite")
    logger = MetroLogger(conn)
    clock = iter([T + 10, T + 45])
    logger.clock = lambda: next(clock)

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            for _ in range(2):
                await logger.poll(client)

    asyncio.run(go())
    rows = [tuple(r) for r in conn.execute("SELECT arrived_at - ?, headway_s FROM metro_arrivals", (T,))]
    assert rows == [(40.0, None)]


T0 = datetime.fromisoformat(ISSUED).timestamp()


def test_board_status():
    # Fresh countdown: minutes are recomputed from the issue time.
    assert board_status(T0, 5, 9, T0 + 120) == {"status": "countdown", "next_now": 3, "following_now": 7}
    assert board_status(T0, 0, None, T0 + 30)["status"] == "arriving"
    # A "0" still shown 10 minutes later is a frozen display, not a train.
    assert board_status(T0, 0, None, T0 + 600) == {"status": "expired", "next_now": None, "following_now": None}
    # A long countdown issued a while ago is still a valid prediction.
    assert board_status(T0, 12, None, T0 + 300)["status"] == "countdown"
    assert board_status(T0, None, None, T0)["status"] == "none"
    assert is_expired(T0, 0, T0 + 121) and not is_expired(T0, 0, T0 + 119)


def test_frozen_zero_is_not_an_arrival(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    # A 0 that's already stale when first seen (display frozen since an earlier train) isn't an arrival.
    responses = iter([_xml("2"), _xml("0", "2026-10-22T07:50:00.000+02:00"), _xml("0", "2026-10-22T07:50:00.000+02:00")])
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=next(responses)))
    conn = store.connect(tmp_path / "t.sqlite")
    logger = MetroLogger(conn)
    clock = iter([T0 + 10, T0 + 40, T0 + 70])
    logger.clock = lambda: next(clock)

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            for _ in range(3):
                await logger.poll(client)

    asyncio.run(go())
    assert conn.execute("SELECT COUNT(*) FROM metro_arrivals").fetchone()[0] == 0

def test_migrates_old_database(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE metro_boards (poll_id INTEGER, polled_at REAL, issued_at REAL, line TEXT, station_code TEXT,"
                " station_name TEXT, platform TEXT, destination TEXT, next_min INTEGER, following_min INTEGER)")
    old.commit()
    old.close()
    conn = store.connect(path)
    assert "expired" in {r[1] for r in conn.execute("PRAGMA table_info(metro_boards)")}
