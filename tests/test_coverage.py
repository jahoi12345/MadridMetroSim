from datetime import date, datetime

from madridsim.analysis.coverage import coverage, covered_hours, day_type, service_slot


def _polls(start: datetime, minutes: int, every: int = 30) -> list[float]:
    t0 = start.timestamp()
    return [t0 + i * every for i in range(minutes * 60 // every)]


def test_after_midnight_belongs_to_previous_service_day():
    assert service_slot(datetime(2026, 10, 24, 0, 30).timestamp()) == (date(2026, 10, 23), 24)
    assert service_slot(datetime(2026, 10, 24, 6, 10).timestamp()) == (date(2026, 10, 24), 6)


def test_day_types_and_holidays():
    assert day_type(date(2026, 10, 23), set()) == "weekday"  # Friday
    assert day_type(date(2026, 10, 24), set()) == "saturday"
    assert day_type(date(2026, 10, 25), set()) == "sunday"
    assert day_type(date(2026, 11, 9), {"2026-11-09"}) == "sunday"


def test_partial_hour_is_not_covered():
    full = _polls(datetime(2026, 10, 24, 8, 0), 60)
    partial = _polls(datetime(2026, 10, 24, 9, 0), 20)
    assert covered_hours(full + partial) == {(date(2026, 10, 24), 8)}


def test_grid_counts_distinct_days():
    polls = []
    for day in (17, 24, 31):  # three Saturdays, 08:00-09:00
        polls += _polls(datetime(2026, 10, day, 8, 0), 60)
    polls += _polls(datetime(2026, 10, 24, 8, 0), 60)  # duplicate polls on one day don't add a day
    cov = coverage(polls, target_days=3, holidays=set())
    cell = next(c for c in cov["cells"] if c["day_type"] == "saturday" and c["hour"] == 8)
    assert cell["days"] == 3 and cell["dates"] == ["2026-10-17", "2026-10-24", "2026-10-31"]
    assert cov["cells_met"] == 1 and cov["cells_total"] == 3 * 20
    assert cov["needed"][0]["days"] == 0


def test_needed_prefers_travel_bands():
    cov = coverage([], holidays=set())
    assert all(7 <= n["hour"] < 10 or 11 <= n["hour"] < 14 or 17 <= n["hour"] < 20 or 21 <= n["hour"] < 24
               for n in cov["needed"])
