import sqlite3
from datetime import date, datetime, time as clock, timedelta

import pytest

from madridsim import config
from madridsim.analysis import headways
from madridsim.analysis.coverage import day_type
from madridsim.analysis.wait_check import _model_wait, band_of, check_waits, headway_at, wait_stats
from madridsim.logger import store
from madridsim.routing.montecarlo import Distributions


def test_regular_service_waits_half_the_gap():
    w = wait_stats([240.0] * 50)
    assert w["mean"] == pytest.approx(120)
    assert w["p50"] == pytest.approx(120, abs=1)
    assert w["p90"] == pytest.approx(216, abs=1)  # 90% of a uniform wait over 0..240 s


def test_irregular_service_waits_longer_than_half_the_mean_gap():
    # Gaps of 1 and 7 minutes (mean 4): a passenger lands in the long gap 7 times in 8.
    w = wait_stats([60.0, 420.0] * 20)
    assert w["mean"] == pytest.approx((60 ** 2 + 420 ** 2) / (2 * 480))
    assert w["mean"] > 240 / 2


def test_wait_quantiles_follow_the_gap_lengths():
    # P(wait <= w) = (min(w, 60) + min(w, 300)) / 360, so the median is 120 s and the 90th percentile 264 s.
    w = wait_stats([60.0, 300.0])
    assert w["p50"] == pytest.approx(120, abs=1)
    assert w["p90"] == pytest.approx(264, abs=1)


def test_headway_in_force_at_a_time_of_day():
    bands = [(6 * 3600, 7 * 3600, 450.0), (7 * 3600, 10 * 3600, 240.0)]
    assert headway_at(bands, 6.5 * 3600) == 450
    assert headway_at(bands, 7 * 3600) == 240  # a band starts at its first second
    assert headway_at(bands, 10 * 3600) is None  # outside the published service
    assert headway_at([], 8 * 3600) is None


def test_hour_bands_follow_the_coverage_grid():
    assert band_of(8 * 3600) == "AM peak"
    assert band_of(12.5 * 3600) == "Midday"
    assert band_of(15 * 3600) is None  # the afternoon between midday and the PM peak
    assert band_of(18 * 3600) == "PM peak"
    assert band_of(22 * 3600) == "Evening"


def _last_weekday() -> date:
    return next(d for d in (date.today() - timedelta(days=i) for i in range(1, 14)) if day_type(d) == "weekday")


def _at(day: date, hour: int, minute: int = 0) -> float:
    return datetime.combine(day, clock(hour, minute)).timestamp()


# The pooled Line 1 irregularity is high; the weekday 08:00-08:59 cell's own is low.
STRATIFIED = Distributions(ride_sd={"metro": 0.0}, line_gap_cv={("metro", "1"): 0.8},
                           cell_gap_cv={("metro", "1", "weekday", 8): 0.05})


def test_router_wait_uses_the_cell_of_the_time_it_is_given():
    ts = _at(_last_weekday(), 8, 30)
    in_cell, _ = _model_wait("1", 600, STRATIFIED, ts=ts)
    pooled, _ = _model_wait("1", 600, STRATIFIED)  # no time: the line's pooled figure
    assert in_cell == pytest.approx(300 * (1 + 0.05 ** 2), abs=10)
    assert pooled == pytest.approx(300 * (1 + 0.8 ** 2), abs=25)
    # an hour with no figure of its own, and a line nobody measured, fall back to the pooled figure and the default
    assert _model_wait("1", 600, STRATIFIED, ts=_at(_last_weekday(), 15, 0))[0] == pytest.approx(pooled)
    assert _model_wait("2", 600, STRATIFIED, ts=ts)[0] == pytest.approx(300 * (1 + 0.35 ** 2), abs=15)


@pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
def test_check_waits_router_column_follows_the_stratified_distributions(monkeypatch):
    monkeypatch.setattr(headways, "flag_merged", lambda records: [{**r, "merged": False} for r in records])
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    start = _at(_last_weekday(), 8, 0)
    for i in range(40):  # 40 gaps of Line 1 in the weekday AM peak, middles within 20 minutes of 08:00
        gap = 240 * (1 + 0.2 * (-1) ** i)
        conn.execute("INSERT INTO metro_arrivals VALUES ('1', 'S', 'Station', '1', 'Dest', ?, ?)", (start + i * 30 + gap / 2, gap))
    rows = {r["band"]: r for r in check_waits(conn, dists=STRATIFIED)}
    assert set(rows) == {"all", "AM peak"}
    peak, everything = rows["AM peak"], rows["all"]
    assert (peak["cv_pooled"], peak["cv_router"]) == (0.8, 0.05)
    assert peak["cv_cell"] == pytest.approx(0.2)
    assert peak["mean_s"]["router"] == pytest.approx(peak["published_s"] / 2 * (1 + 0.05 ** 2), rel=0.04)
    # the all-hours row spans several cells, so the router has the pooled figure there
    assert everything["cv_router"] == 0.8
    assert everything["mean_s"]["router"] == pytest.approx(everything["published_s"] / 2 * (1 + 0.8 ** 2), rel=0.05)
