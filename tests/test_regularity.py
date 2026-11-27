from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from madridsim import config
from madridsim.analysis import headways, regularity
from madridsim.analysis.regularity import best_worst, day_kind, gap_stats, grid, window_start
from madridsim.api import server
from madridsim.logger import store

THU = datetime(2026, 10, 22, 8, 0)  # Thursday 22 October 2026


def _ts(*args) -> float:
    return datetime(*args).timestamp()


def _cell(g: dict, day_type: str, hour: int) -> dict | None:
    return next((c for c in g["cells"] if c["day_type"] == day_type and c["hour"] == hour), None)


def test_day_kinds_split_friday_and_count_holidays_as_sunday():
    assert [day_kind(date(2026, 10, d), set()) for d in (22, 23, 24, 25, 26)] == \
        ["weekday", "friday", "saturday", "sunday", "weekday"]
    assert day_kind(date(2026, 10, 23), {"2026-10-23"}) == "sunday"  # a holiday Friday runs the Sunday timetable


def test_wait_for_a_random_arrival_grows_with_irregularity():
    assert gap_stats([120.0] * 10)["wait_s"] == pytest.approx(60)  # even gaps: half the gap
    s = gap_stats([60.0, 180.0])  # same mean gap, bunched: (60^2 + 180^2) / (2 * 240)
    assert s["wait_s"] == pytest.approx(75)
    assert s["wait_s"] == pytest.approx(s["mean"] * (1 + s["cv"] ** 2) / 2)


def test_after_midnight_gaps_go_to_the_previous_service_day():
    sat_0030 = [(_ts(2026, 10, 24, 0, 30) + i, 300.0) for i in range(5)]  # Friday night, hour 24
    sun_0110 = [(_ts(2026, 10, 25, 1, 10) + i, 600.0) for i in range(5)]  # Saturday night, hour 25
    mon_0350 = [(_ts(2026, 10, 26, 3, 50), 900.0)] * 5  # still Sunday's service day: hour 27
    mon_0400 = [(_ts(2026, 10, 26, 4, 0), 900.0)] * 5  # Monday's service day starts: hour 4
    g = grid(sat_0030 + sun_0110 + mon_0350 + mon_0400, "gaps", min_n=5, holidays=set())
    assert _cell(g, "friday", 24)["n"] == 5 and _cell(g, "friday", 0) is None
    assert _cell(g, "saturday", 25)["wait_s"] == pytest.approx(300)
    assert _cell(g, "sunday", 27)["n"] == 5 and _cell(g, "weekday", 4)["n"] == 5
    assert g["hours"] == list(range(4, 28))  # contiguous from the first to the last hour seen
    assert g["dates"]["friday"] == ["2026-10-23"] and g["dates"]["sunday"] == ["2026-10-25"]


def test_cells_with_too_few_samples_keep_only_their_counts():
    t = THU.timestamp()
    samples = [(t + 60 * i, 240.0) for i in range(30)] + [(t + 3600 + 60 * i, 240.0) for i in range(29)]
    g = grid(samples, "gaps", min_n=30, holidays=set())
    full, thin = _cell(g, "weekday", 8), _cell(g, "weekday", 9)
    assert not full["sparse"] and full["wait_s"] == pytest.approx(120) and full["p90"] == pytest.approx(240)
    assert thin == {"day_type": "weekday", "hour": 9, "n": 29, "days": 1, "sparse": True}
    best, worst = best_worst(g["cells"], "wait_s")
    assert best == worst == [full]  # a thin cell never ranks


def test_cell_days_and_row_dates_need_enough_samples():
    thu, mon = THU.timestamp(), datetime(2026, 10, 26, 8, 0).timestamp()
    samples = [(thu + i, 200.0) for i in range(10)] + [(mon + i, 400.0) for i in range(3)]
    g = grid(samples, "gaps", min_n=5, holidays=set())
    assert _cell(g, "weekday", 8)["days"] == 2
    assert g["dates"]["weekday"] == ["2026-10-22"]  # Monday's 3 samples don't make it a day of data


def test_lateness_cells():
    t = THU.timestamp()
    g = grid([(t + i, d) for i, d in enumerate([0, 0, 60, 300, 600] * 4)], "lateness", min_n=20, holidays=set())
    c = _cell(g, "weekday", 8)
    assert c["late5"] == pytest.approx(0.4) and c["mean"] == pytest.approx(192) and "wait_s" not in c


def test_window_holds_whole_service_days():
    now = _ts(2026, 10, 27, 1, 30)  # still Monday 26's service day
    assert window_start(now, 1) == _ts(2026, 10, 26, 4, 0)
    assert window_start(now, 14) == _ts(2026, 10, 13, 4, 0)


def test_metro_leaves_out_gaps_across_a_feed_dropout(monkeypatch):
    t = THU.timestamp()

    def rec(at, headway, merged=False):
        return {"line": "51", "arrived_at": at, "headway_s": headway, "merged": merged}
    end = t + 39 * 300 + 1800  # 40 gaps of 5 min, then a line dropout makes a 30-minute "gap"
    records = [rec(t, None)] + [rec(t + i * 300, 300.0) for i in range(1, 40)] + [rec(end, 1800.0)]
    records.append(rec(end + 300, 300.0, merged=True))
    monkeypatch.setattr(headways, "stored_arrivals", lambda conn, since: records)
    silence = (end - 1500, end - 600)  # inside the 30-minute gap only
    monkeypatch.setattr(headways, "line_silences", lambda conn, since: {"51": [silence]})
    g = regularity.metro_grids(None, 0, holidays=set())["ML1"]  # live line 51 is GTFS ML1
    assert g["excluded"] == {"merged": 1, "dropout": 1}
    assert sum(c["n"] for c in g["cells"]) == 39
    assert all(c.get("p90", 0) == pytest.approx(300) for c in g["cells"] if not c["sparse"])


def test_endpoint_without_data_gives_an_empty_grid(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "missing.sqlite")
    server._regularity_cache.clear()
    client = TestClient(server.app)
    assert client.get("/api/regularity?mode=trams&line=1").status_code == 400
    data = client.get("/api/regularity?mode=metro&line=1").json()
    assert (data["cells"], data["hours"], data["kind"], data["days"]) == ([], [], "gaps", 14)
    store.connect(config.DB_PATH).close()  # now an empty database
    server._regularity_cache.clear()
    data = client.get("/api/regularity?mode=buses&line=27&days=7").json()
    assert (data["cells"], data["min_n"], data["days"]) == ([], regularity.MIN_CELL_N["buses"], 7)
    assert data["since"] == window_start(data["now"], 7)
    server._regularity_cache.clear()
