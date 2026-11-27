"""Logging coverage: which (day type, hour) slots have been observed on enough separate days.

An hour of a given service day counts as covered when successful Metro polls fall in at least
MIN_MINUTES distinct minutes of it. Hours before 04:00 belong to the previous service day (the
Metro runs until ~01:30), so a Saturday 00:30 poll counts towards "Friday-night" weekday hour 24.
Public holidays (config.HOLIDAYS) run the Sunday timetable and count as Sundays.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta

from madridsim import config

MIN_MINUTES = 45
TARGET_DAYS = 5
SERVICE_HOURS = list(range(6, 26))  # 06:00 .. 01:59 of the next calendar day
DAY_TYPES = ["weekday", "saturday", "sunday"]
SERVICE_DAY_START_HOUR = 4


# Travel-relevant hour ranges, labelled in the frontend grid and prioritized in "needed".
BANDS = [(7, 10, "AM peak"), (11, 14, "Midday"), (17, 20, "PM peak"), (21, 24, "Evening")]


def in_band(hour: int) -> bool:
    return any(lo <= hour < hi for lo, hi, _ in BANDS)


def service_slot(ts: float) -> tuple[date, int]:
    """(service date, hour-of-service-day) for a timestamp; hours after midnight become 24, 25, ..."""
    dt = datetime.fromtimestamp(ts)
    if dt.hour < SERVICE_DAY_START_HOUR:
        return (dt - timedelta(days=1)).date(), dt.hour + 24
    return dt.date(), dt.hour


def day_type(d: date, holidays: set[str] | None = None) -> str:
    holidays = config.HOLIDAYS if holidays is None else holidays
    if d.isoformat() in holidays or d.weekday() == 6:
        return "sunday"
    return "saturday" if d.weekday() == 5 else "weekday"


def covered_hours(poll_times, min_minutes: int = MIN_MINUTES) -> set[tuple[date, int]]:
    minutes: dict[tuple[date, int], set[int]] = defaultdict(set)
    for ts in poll_times:
        minutes[service_slot(ts)].add(datetime.fromtimestamp(ts).minute)
    return {slot for slot, mins in minutes.items() if len(mins) >= min_minutes}


def coverage(poll_times, target_days: int = TARGET_DAYS, min_minutes: int = MIN_MINUTES,
             holidays: set[str] | None = None) -> dict:
    hours = covered_hours(poll_times, min_minutes)
    cells: dict[tuple[str, int], list[str]] = defaultdict(list)
    for d, h in sorted(hours):
        if h in SERVICE_HOURS:
            cells[(day_type(d, holidays), h)].append(d.isoformat())
    grid = [
        {"day_type": dt, "hour": h, "days": len(cells[(dt, h)]), "dates": cells[(dt, h)]}
        for dt in DAY_TYPES for h in SERVICE_HOURS
    ]
    # Least-covered first; among equals, the travel-relevant bands (peaks, midday, evening) first.
    needed = sorted(
        (c for c in grid if c["days"] < target_days),
        key=lambda c: (c["days"], not in_band(c["hour"]), DAY_TYPES.index(c["day_type"]), c["hour"]),
    )
    return {
        "target_days": target_days,
        "min_minutes": min_minutes,
        "hours": SERVICE_HOURS,
        "day_types": DAY_TYPES,
        "bands": [{"start": lo, "end": hi, "label": label} for lo, hi, label in BANDS],
        "cells": grid,
        "cells_met": sum(c["days"] >= target_days for c in grid),
        "cells_total": len(grid),
        "hours_logged": sum(1 for _, h in hours if h in SERVICE_HOURS),
        "days_logged": len({d for d, _ in hours}),
        "needed": [{"day_type": c["day_type"], "hour": c["hour"], "days": c["days"]} for c in needed[:6]],
    }


def coverage_from_db(conn) -> dict:
    polls = [r[0] for r in conn.execute("SELECT polled_at FROM polls WHERE source='metro' AND ok=1")]
    return coverage(polls)
