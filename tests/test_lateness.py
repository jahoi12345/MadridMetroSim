import sqlite3
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from madridsim import config
from madridsim.analysis import delays, lateness
from madridsim.analysis.lateness import by_line, lateness_histogram, lateness_hourly, line_stats
from madridsim.api import server
from madridsim.api.reliability import cercanias_payload
from madridsim.logger import store

T0 = datetime(2026, 10, 22, 7, 0).timestamp()
URL = "/api/reliability/cercanias?hours=100000"


def _at(h, m):
    return datetime(2026, 10, 22, h, m).timestamp()


def test_line_stats_shares():
    s = line_stats([0, 30, 59, 60, 299, 300, 900])
    assert (s["n"], s["median"]) == (7, 60)
    assert s["on_time"] == pytest.approx(3 / 7) and s["late5"] == pytest.approx(2 / 7)


def test_histogram_uses_one_minute_bins_and_caps_at_fifteen():
    got = {b["bin_start_s"]: b["count"] for b in lateness_histogram([0, 59, 60, 899, 900, 3600])}
    assert got == {0: 2, 60: 1, 840: 1, 900: 2}


def test_hourly_groups_by_local_hour_of_the_scheduled_time():
    visits = [{"scheduled": _at(8, 10), "delay_s": 120}, {"scheduled": _at(8, 50), "delay_s": 240},
              {"scheduled": _at(9, 5), "delay_s": 60}]
    hourly = lateness_hourly(visits)
    assert [(h["hour"], h["n"]) for h in hourly] == [(8, 2), (9, 1)]
    assert hourly[0]["median"] == 180


def test_visits_of_unknown_trips_are_skipped():
    first = {"trip_id": "T1", "delay_s": 60}
    assert by_line([first, {"trip_id": "other", "delay_s": 60}], {"T1": "C5"}) == {"C5": [first]}


@pytest.fixture
def renfe_log(tmp_path, monkeypatch):
    """Cercanías stop visits: C1 three (0, 60, 120 s late, scheduled 08:10, 08:20 and 09:05), C2 two (300, 600 s),
    C4a one (900 s) and C10 one (120 s); first Renfe poll at T0."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(delays, "madrid_trip_ids", lambda: frozenset({"T1", "T2", "T3", "T4"}))
    monkeypatch.setattr(lateness, "trip_lines", lambda: {"T1": "C1", "T2": "C2", "T3": "C4a", "T4": "C10"})
    monkeypatch.setattr(lateness, "line_info", lambda: {
        "C1": {"color": "#75B6E0", "text_color": "#FFFFFF"}, "C2": {"color": "#00A650", "text_color": "#FFFFFF"}})
    conn = store.connect(config.DB_PATH)
    store.record_poll(conn, "renfe_trip_updates", T0, True, 200, 5)
    rows = []
    for trip, stop, scheduled, delay in [("T1", "A", _at(8, 10), 0), ("T1", "B", _at(8, 20), 60), ("T1", "C", _at(9, 5), 120),
                                         ("T2", "A", _at(8, 30), 300), ("T2", "B", _at(8, 40), 600),
                                         ("T3", "A", _at(8, 45), 900), ("T4", "A", _at(9, 15), 120)]:
        arrival = int(scheduled + delay)  # the update that fixes a stop's delay comes 30 s before the arrival
        rows.append((0, arrival - 30, trip, "R", "20261022", stop, 1, arrival, delay, None, None))
    conn.executemany("INSERT INTO renfe_trip_updates (poll_id, feed_ts, trip_id, route_id, start_date, stop_id, stop_sequence,"
                     " arrival_time, arrival_delay, departure_time, departure_delay) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    server._reliability_cache.clear()
    yield TestClient(server.app)
    server._reliability_cache.clear()


def test_payload_orders_lines_naturally_and_carries_colours(renfe_log):
    data = renfe_log.get(URL).json()
    assert [r["line"] for r in data["lines"]] == ["C1", "C2", "C4a", "C10"]
    c1, c2 = data["lines"][0], data["lines"][1]
    assert (c1["n"], c1["median"], c1["late5"]) == (3, 60, 0) and c1["on_time"] == pytest.approx(1 / 3)
    assert c1["color"] == "#75B6E0" and data["lines"][2]["color"] == "#888888"  # C4a has no colour in the feed
    assert c2["late5"] == 1 and data["records"] == 7
    assert data["since"] == pytest.approx(T0, abs=1)


def test_payload_for_one_line_has_summary_histogram_hourly(renfe_log):
    d = renfe_log.get(URL + "&line=C1").json()
    assert d["summary"]["n"] == 3 and d["records"] == 3 and d["color"] == "#75B6E0"
    assert sum(b["count"] for b in d["histogram"]) == 3
    assert [(h["hour"], h["n"]) for h in d["hourly"]] == [(8, 2), (9, 1)]
    unknown = renfe_log.get(URL + "&line=C99").json()
    assert (unknown["records"], unknown["summary"], unknown["histogram"], unknown["hourly"]) == (0, None, [], [])


def test_a_line_with_one_visit_reports_without_error(renfe_log):
    row = {r["line"]: r for r in renfe_log.get(URL).json()["lines"]}["C10"]
    assert (row["n"], row["median"]) == (1, 120)


def test_no_database_or_an_empty_one_gives_no_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "missing.sqlite")
    server._reliability_cache.clear()
    client = TestClient(server.app)
    assert client.get(URL).json()["lines"] == []
    store.connect(config.DB_PATH).close()
    server._reliability_cache.clear()
    data = client.get(URL).json()
    assert (data["lines"], data["records"], data["since"]) == ([], 0, None)
    server._reliability_cache.clear()


def _real_renfe_rows() -> int:
    try:
        conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
        return conn.execute("SELECT COUNT(*) FROM renfe_trip_updates").fetchone()[0]
    except sqlite3.Error:
        return 0


@pytest.mark.skipif(not _real_renfe_rows(), reason="needs logged Renfe data")
def test_real_log_shares_are_fractions():
    conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    lines = cercanias_payload(conn, 100000, None, time.time())["lines"]
    assert lines and all(0 <= r["late5"] <= 1 and 0 <= r["on_time"] <= 1 for r in lines)
