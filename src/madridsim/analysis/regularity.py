"""Best and worst times to travel: how regular each line is by day type and service hour, from the logged data.

A cell is one (day type, hour of the service day) of one line. The service day starts at 04:00 (see
coverage.service_slot), so 00:30 on a Saturday is hour 24 of Friday. Fridays get their own row because Metro
publishes a Friday timetable (gtfs.network); holidays count as Sundays (coverage.day_type).

Metro and buses: each gap between trains (buses) at one platform (stop) counts in the cell of the arrival that
ends it. A cell gives the wait for someone turning up at a random moment, sum(h^2) / (2 sum(h)), which is
mean * (1 + CV^2) / 2: half the gap when trains are evenly spaced, longer when they bunch. Also the gap CV, the
median and the 90th percentile.

Cercanías: trains run to a timetable, so a cell is how late they ran at their stops (analysis/delays.py), by the
scheduled time: mean lateness, the 90th percentile, and the share 5+ minutes late.

A cell with fewer than MIN_CELL_N samples carries only its counts, so a handful of gaps never paints a
best or worst hour. `days` per cell and the dates per day type are there so the UI can say how thin the data is.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Iterable

from madridsim.analysis.coverage import day_type as base_day_type
from madridsim.analysis.coverage import SERVICE_DAY_START_HOUR, service_slot
from madridsim.analysis.headways import summarize

DAY_TYPES = ["weekday", "friday", "saturday", "sunday"]
MIN_CELL_N = {"metro": 30, "buses": 10, "cercanias": 20}  # fewer samples than this: counts only, no values
LATE_S = 300  # "5+ minutes late", as analysis/lateness.py


def day_kind(d: date, holidays: set[str] | None = None) -> str:
    """weekday (Mon-Thu), friday, saturday or sunday (Sundays and public holidays)."""
    kind = base_day_type(d, holidays)
    return "friday" if kind == "weekday" and d.weekday() == 4 else kind


def window_start(now: float, days: int) -> float:
    """04:00 of the service day `days - 1` days before now's: the window holds `days` service days, today's included."""
    today, _ = service_slot(now)
    first = today - timedelta(days=days - 1)
    return datetime(first.year, first.month, first.day, SERVICE_DAY_START_HOUR).timestamp()


def gap_stats(gaps: list[float]) -> dict:
    """wait_s: expected wait for a random arrival, sum(h^2) / (2 sum(h)); and the gap summary (median, p90, cv)."""
    s = summarize(gaps)
    total = sum(gaps)
    return {"wait_s": sum(h * h for h in gaps) / (2 * total) if total else 0.0,
            "median": s["median"], "p90": s["p90"], "cv": s["cv"], "mean": s["mean"]}


def lateness_stats(delays: list[float]) -> dict:
    """mean / median / p90 lateness in seconds (early already clipped to 0) and the share 5+ min late."""
    s = summarize(delays)
    return {"mean": s["mean"], "median": s["median"], "p90": s["p90"],
            "late5": sum(d >= LATE_S for d in delays) / len(delays)}


def grid(samples: Iterable[tuple[float, float]], kind: str, min_n: int, holidays: set[str] | None = None) -> dict:
    """samples: (timestamp, value) with value a gap ("gaps") or a lateness ("lateness") in seconds.
    Returns {"kind", "hours", "day_types", "dates", "min_n", "cells"}: one cell per (day type, hour) with any sample,
    with n and days always, and the stats only when n >= min_n ("sparse" says which)."""
    values: dict[tuple[str, int], list[float]] = defaultdict(list)
    dates: dict[tuple[str, int], set[date]] = defaultdict(set)
    per_date: dict[tuple[str, date], int] = defaultdict(int)
    for ts, v in samples:
        d, hour = service_slot(ts)
        dt = day_kind(d, holidays)
        values[(dt, hour)].append(v)
        dates[(dt, hour)].add(d)
        per_date[(dt, d)] += 1
    # A row's dates are those with at least min_n samples in it: the last minutes of a log that spill past 04:00
    # don't make one more day.
    by_type: dict[str, set[date]] = defaultdict(set)
    for (dt, d), n in per_date.items():
        if n >= min_n:
            by_type[dt].add(d)
    stats = gap_stats if kind == "gaps" else lateness_stats
    cells = []
    for (dt, hour), vs in sorted(values.items(), key=lambda kv: (DAY_TYPES.index(kv[0][0]), kv[0][1])):
        cell = {"day_type": dt, "hour": hour, "n": len(vs), "days": len(dates[(dt, hour)]), "sparse": len(vs) < min_n}
        if not cell["sparse"]:
            cell.update(stats(vs))
        cells.append(cell)
    hours = sorted({c["hour"] for c in cells})
    return {"kind": kind, "min_n": min_n, "day_types": DAY_TYPES,
            "hours": list(range(hours[0], hours[-1] + 1)) if hours else [],
            "dates": {dt: sorted(x.isoformat() for x in by_type.get(dt, ())) for dt in DAY_TYPES},
            "cells": cells}


def best_worst(cells: list[dict], metric: str, k: int = 3) -> tuple[list[dict], list[dict]]:
    """The k cells with the lowest and the highest `metric`, among cells with enough samples."""
    ranked = sorted((c for c in cells if not c["sparse"]), key=lambda c: c[metric])
    return ranked[:k], ranked[::-1][:k]


# ---------- per mode, every line at once (the server caches the result) ----------

def metro_grids(conn, since: float, holidays: set[str] | None = None) -> dict[str, dict]:
    """GTFS line name -> grid of clean Metro gaps since `since`, each with "excluded": how many of the line's gaps
    were left out, across a feed dropout (headways.flag_dropouts) or with a train missed at the platform (merged)."""
    from madridsim.analysis.headways import clean_gaps, flag_dropouts, line_silences, stored_arrivals
    from madridsim.gtfs.network import gtfs_line

    records = flag_dropouts(stored_arrivals(conn, since), line_silences(conn, since))
    excluded: dict[str, dict[str, int]] = defaultdict(lambda: {"merged": 0, "dropout": 0})
    for r in records:
        if r["headway_s"] is not None and (r.get("merged") or r.get("dropout")):
            excluded[gtfs_line(r["line"])]["merged" if r.get("merged") else "dropout"] += 1
    by_line: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in clean_gaps(records):
        by_line[gtfs_line(r["line"])].append((r["arrived_at"], r["headway_s"]))
    return {line: {**grid(s, "gaps", MIN_CELL_N["metro"], holidays), "excluded": excluded[line]}
            for line, s in by_line.items()}


def bus_grids(conn, since: float, now: float, holidays: set[str] | None = None) -> dict[str, dict]:
    from madridsim.analysis.bus_gaps import stored_bus_gaps

    gaps, _ = stored_bus_gaps(conn, since, now)
    by_line: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for g in gaps:
        by_line[g["line"]].append((g["arrived_at"], g["gap_s"]))
    return {line: grid(s, "gaps", MIN_CELL_N["buses"], holidays) for line, s in by_line.items()}


def cercanias_grids(conn, since: float, now: float, holidays: set[str] | None = None) -> dict[str, dict]:
    from madridsim.analysis import lateness
    from madridsim.analysis.delays import stored_delays

    # The scheduled time is the predicted arrival less the reported delay, so a glitched delay can put it days
    # away: only visits scheduled inside the window count.
    visits = stored_delays(conn, since, until=now)
    return {line: grid(((v["scheduled"], v["delay_s"]) for v in vs if since <= v["scheduled"] <= now), "lateness",
                       MIN_CELL_N["cercanias"], holidays)
            for line, vs in lateness.by_line(visits, lateness.trip_lines()).items()}


def mode_grids(conn, mode: str, days: int, now: float) -> dict:
    """{"since", "lines": {line: grid}} for one mode over the last `days` service days."""
    since = window_start(now, days)
    if mode == "metro":
        lines = metro_grids(conn, since)
    elif mode == "buses":
        lines = bus_grids(conn, since, now)
    elif mode == "cercanias":
        lines = cercanias_grids(conn, since, now)
    else:
        raise ValueError(f"unknown mode {mode!r}")
    return {"since": since, "lines": lines}
