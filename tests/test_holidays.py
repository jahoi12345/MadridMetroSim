from datetime import date
from pathlib import Path

from madridsim import config, holidays
from madridsim.analysis.coverage import day_type

FIXTURES = Path(__file__).parent / "fixtures"


def test_parses_the_city_calendar_csv_with_bom_and_semicolons():
    text = (FIXTURES / "calendario_laboral_sample.csv").read_bytes().decode("utf-8")
    assert text.startswith("﻿")
    hs = {h["date"]: h for h in holidays.parse_calendar_csv(text)}
    assert hs["2026-11-09"] == {"date": "2026-11-09", "type": "local", "type_es": "Festivo local de la ciudad de Madrid",
                                "name": "Nuestra Señora de la Almudena"}
    assert hs["2026-11-02"]["type"] == "national"
    assert hs["2027-03-19"]["type"] == "regional"  # "Festivo de la Comunidad"
    assert hs["2023-05-02"]["type"] == "regional"  # type column empty, the name says so
    assert "2016-05-16" in hs  # marked "laborable" in the file but typed as the moved San Isidro
    assert "2016-05-15" in hs  # a holiday on a Sunday, untyped
    assert not {"2026-11-01", "2026-11-08", "2026-11-10", "2016-05-17"} & set(hs)  # plain Sundays / working days


def test_csv_resource_is_resolved_from_ckan():
    pkg = {"result": {"resources": [
        {"format": "ICS", "url": "https://x/a.ics"},
        {"format": "CSV", "url": "https://x/calendario_laboral_2026.csv", "last_modified": "2025-10-01T00:00:00"},
        {"format": "CSV", "url": "https://x/calendario_laboral_2027.csv", "last_modified": "2026-10-26T14:59:12"},
    ]}}
    assert holidays.csv_resource_url(pkg) == "https://x/calendario_laboral_2027.csv"


def test_shipped_calendar_makes_almudena_a_sunday():
    assert "2026-11-09" in holidays.holiday_dates()
    assert "2026-11-09" in config.HOLIDAYS
    assert day_type(date(2026, 11, 9)) == "sunday"  # Monday 9 Nov 2026, Almudena (Madrid city)
    assert day_type(date(2026, 11, 10)) == "weekday"
    per_year = {}
    for h in holidays.load_holidays():
        per_year[h["date"][:4]] = per_year.get(h["date"][:4], 0) + 1
    assert all(12 <= per_year[str(y)] <= 16 for y in range(2013, 2028))


def test_school_calendar_2026_27():
    off = holidays.school_day_off
    assert off(date(2026, 10, 27)) is False  # a Tuesday in term
    assert off(date(2026, 10, 31)) is True  # Saturday
    assert off(date(2026, 11, 9)) is True  # Almudena, from holidays.json
    assert off(date(2026, 12, 22)) is False and off(date(2026, 12, 23)) is True  # Christmas starts
    assert off(date(2027, 1, 8)) is True and off(date(2027, 1, 11)) is False
    assert off(date(2027, 3, 29)) is True  # non-teaching day after Easter
    assert off(date(2027, 6, 18)) is False and off(date(2027, 6, 21)) is True  # classes end 18 June
    assert off(date(2026, 9, 7)) is False and off(date(2026, 9, 4)) is True
    assert off(date(2025, 10, 27)) is None  # no course in the file
