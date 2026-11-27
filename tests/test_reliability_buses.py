import sqlite3
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from madridsim import config
from madridsim.api import server
from madridsim.api.reliability import buses_payload
from madridsim.logger import store

T0 = datetime(2026, 10, 22, 8, 0).timestamp()  # a Thursday morning: line 27 has a 6-minute timetable
URL = "/api/reliability/buses?hours=100000"


@pytest.fixture
def bus_log(tmp_path, monkeypatch, emt_feed):
    """Two hours of EMT polling from T0, and buses: line 27 to Plaza Castilla every 10 minutes at stops S1 and S2,
    line 001 to Moncloa every 8 minutes and line N1 every 15 minutes at S1 (N1 has no timetable)."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    conn = store.connect(config.DB_PATH)
    for i in range(1946):
        store.record_poll(conn, "emt", T0 + i * 3.7, True, 200, 3)

    def add_bus(stop, line, dest, bus, arrive_at):  # last sighting 20 s out: arrival timed exactly at arrive_at
        conn.execute("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m) VALUES (0,?,?,?,?,?,20,50)", (arrive_at - 20, stop, line, dest, bus))

    for stop in ("S1", "S2"):
        for k in range(10):
            add_bus(stop, "27", "PLAZA CASTILLA", f"27-{stop}-{k}", T0 + 300 + 600 * k)
    for k in range(11):
        add_bus("S1", "001", "MONCLOA", f"001-{k}", T0 + 200 + 480 * k)
    for k in range(6):
        add_bus("S1", "N1", "PLAZA CASTILLA", f"N1-{k}", T0 + 400 + 900 * k)
    conn.commit()
    conn.close()
    server._reliability_cache.clear()
    yield TestClient(server.app)
    server._reliability_cache.clear()


def _rows(client):
    return {r["line"]: r for r in client.get(URL).json()["lines"]}


def test_summary_lists_lines_with_gap_stats_and_timetable_ratio(bus_log):
    data = bus_log.get(URL).json()
    row = {r["line"]: r for r in data["lines"]}["27"]
    assert (data["stops_polled"], row["stops"], row["n"], row["median"]) == (2, 2, 18, 600)
    assert row["ratio_median"] == pytest.approx(600 / 360)
    assert row["color"] == "#0178BC" and row["long_name"].endswith("Plaza de Castilla")
    assert data["since"] == pytest.approx(T0, abs=5) and data["records"] > 18


def test_a_stop_seen_on_only_a_few_polls_is_not_counted_as_polled(bus_log):
    # A one-off test run of a wider stop list listed 33 extra stops 3-4 times each on 2026-10-22.
    conn = store.connect(config.DB_PATH)
    for i in range(3):
        conn.execute("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m) VALUES (0,?,?,?,?,?,300,900)", (T0 + 60 * i, "S9", "27", "PLAZA CASTILLA", f"x{i}"))
    conn.commit()
    conn.close()
    assert bus_log.get(URL).json()["stops_polled"] == 2


def test_line_without_a_timetable_has_no_ratio_and_lettered_codes_sort_last(bus_log):
    rows = bus_log.get(URL).json()["lines"]
    assert {r["line"]: r for r in rows}["N1"]["ratio_median"] is None
    assert [r["line"] for r in rows][-1] == "N1"
    assert {r["line"] for r in rows} == {"001", "27", "N1"}


def test_001_and_1_are_different_lines(bus_log):
    detail = bus_log.get(URL + "&line=1").json()
    assert detail["records"] == 0 and detail["summary"] is None
    assert bus_log.get(URL + "&line=001").json()["records"] == 10


def test_detail_has_histogram_hourly_timetable_and_stop_names(bus_log):
    d = bus_log.get(URL + "&line=27").json()
    assert d["summary"]["ratio_median"] == pytest.approx(600 / 360)
    assert sum(b["count"] for b in d["histogram"]) == d["summary"]["n"]
    assert {b["bin_start_s"] for b in d["histogram"]} == {600}
    assert [h["hour"] for h in d["hourly"]] == [8, 9] and d["hourly"][0]["scheduled_s"] == 360
    assert {s["station_name"] for s in d["stations"]} == {"Plaza de Castilla", "Embajadores"}
    assert d["stations"][0]["destination"] == "PLAZA CASTILLA" and d["stops_polled"] == 2


def test_a_line_with_one_gap_reports_without_error(bus_log):
    conn = store.connect(config.DB_PATH)
    for at in (T0 + 1000, T0 + 1700):
        conn.execute("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m) VALUES (0,?,?,?,?,?,20,50)", (at - 20, "S1", "14", "CONDE DE CASAL", f"14-{at}"))
    conn.commit()
    conn.close()
    row = _rows(bus_log)["14"]
    assert (row["n"], row["median"], row["cv"]) == (1, 700, 0.0)


def test_no_database_or_no_emt_rows_gives_an_empty_list(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "missing.sqlite")
    server._reliability_cache.clear()
    client = TestClient(server.app)
    assert client.get(URL).json()["lines"] == [] and client.get(URL).json()["records"] == 0
    detail = client.get(URL + "&line=27").json()
    assert (detail["summary"], detail["histogram"], detail["hourly"], detail["stations"]) == (None, [], [], [])
    store.connect(config.DB_PATH).close()  # now an empty database
    server._reliability_cache.clear()
    data = client.get(URL).json()
    assert (data["lines"], data["stops_polled"], data["since"]) == ([], 0, None)
    server._reliability_cache.clear()


def _real_emt_rows() -> int:
    try:
        conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
        return conn.execute("SELECT COUNT(*) FROM emt_arrivals").fetchone()[0]
    except sqlite3.Error:
        return 0


@pytest.mark.skipif(not _real_emt_rows(), reason="needs logged EMT data")
def test_real_log_gives_plausible_lines():
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    data = buses_payload(conn, 100000, None, {}, time.time())
    assert data["lines"] and all(30 <= r["median"] <= 3600 for r in data["lines"])
