"""Reliability tab payloads for modes other than Metro, shaped like /api/headways so the same table and charts
draw them: buses (gaps between buses against the EMT timetable) and, below, Cercanías (lateness).

Each builder takes the logger connection (or None when there is no database) and returns plain dicts. The
server wraps them in a 60 s cache.
"""

import re
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime

from madridsim.analysis import lateness
from madridsim.analysis.bus_gaps import stored_bus_gaps
from madridsim.analysis.delays import stored_delays
from madridsim.analysis.headways import summarize
from madridsim.gtfs.emt_schedule import DEFAULT_COLOR, DEFAULT_TEXT_COLOR, bus_line_info, bus_scheduled_headway

GAP_BIN_S, GAP_LAST_BIN = 30, 59  # histogram bins, as /api/headways: the last holds everything from 29.5 min
MIN_STOP_GAPS = 3  # a stop needs this many gaps to be ranked among the least regular
# A stop counts as polled once it has appeared on this many polls: a one-off run over a wider stop list
# (33 extra stops, 3-4 polls each, on 2026-10-22) must not make "the stops we poll" read 53 instead of 20.
MIN_POLLED_STOP_ROWS = 10


def _first_poll(conn, source: str) -> float | None:
    return conn.execute("SELECT MIN(polled_at) FROM polls WHERE source=? AND ok=1", (source,)).fetchone()[0]


def _bus_line_key(line: str) -> tuple:
    """Numeric lines by number, then lettered codes (night lines such as N1)."""
    return (not line.isdigit(), int(line) if line.isdigit() else 0, line)


def _bus_empty(head: dict, line: str | None) -> dict:
    base = {**head, "records": 0, "stops_polled": 0, "since": None}
    if line is None:
        return {**base, "lines": []}
    return {**base, "line": line, **_bus_style(line), "summary": None, "histogram": [], "hourly": [], "stations": []}


def _bus_style(line: str) -> dict:
    meta = bus_line_info().get(line, {})
    return {"color": meta.get("color", DEFAULT_COLOR), "text_color": meta.get("text_color", DEFAULT_TEXT_COLOR),
            "long_name": meta.get("long_name", "")}


def _bus_row(line: str, gaps: list[dict]) -> dict:
    ratios = [g["ratio"] for g in gaps if g["ratio"]]
    return {"line": line, **_bus_style(line), "stops": len({g["stop_id"] for g in gaps}),
            **summarize([g["gap_s"] for g in gaps]),
            "ratio_median": summarize(ratios)["median"] if ratios else None}


def buses_payload(conn, hours: float, line: str | None, stop_names: dict[str, str], now: float) -> dict:
    """Bus gaps over the last `hours`: one row per line, or with `line` that line's detail."""
    head = {"hours": hours, "now": now}
    if conn is None:
        return _bus_empty(head, line)
    since = now - hours * 3600
    try:
        gaps, _ = stored_bus_gaps(conn, since, now)
        stops_polled = conn.execute(
            "SELECT COUNT(*) FROM (SELECT stop_id FROM emt_arrivals WHERE polled_at >= ?"
            " GROUP BY stop_id HAVING COUNT(DISTINCT polled_at) >= ?)", (since, MIN_POLLED_STOP_ROWS)).fetchone()[0]
        first = _first_poll(conn, "emt")
    except sqlite3.Error:  # a database from before EMT logging: no table
        return _bus_empty(head, line)
    for g in gaps:
        scheduled = bus_scheduled_headway(g["line"], g["destination"], g["arrived_at"])
        g["scheduled_s"] = scheduled
        g["ratio"] = g["gap_s"] / scheduled if scheduled else None

    by_line: dict[str, list[dict]] = defaultdict(list)
    for g in gaps:
        by_line[g["line"]].append(g)
    if line is None:
        rows = [_bus_row(name, rs) for name, rs in sorted(by_line.items(), key=lambda kv: _bus_line_key(kv[0]))]
        return {**head, "records": len(gaps), "stops_polled": stops_polled, "since": first, "lines": rows}

    mine = by_line.get(line, [])
    bins: dict[int, int] = defaultdict(int)
    by_hour: dict[int, list[dict]] = defaultdict(list)
    by_stop: dict[tuple, list[dict]] = defaultdict(list)
    for g in mine:
        bins[min(int(g["gap_s"] // GAP_BIN_S), GAP_LAST_BIN)] += 1
        by_hour[datetime.fromtimestamp(g["arrived_at"]).hour].append(g)
        by_stop[(g["stop_id"], g["destination"])].append(g)
    hourly = []
    for hour, rs in sorted(by_hour.items()):
        scheduled = [g["scheduled_s"] for g in rs if g["scheduled_s"]]
        hourly.append({"hour": hour, **summarize([g["gap_s"] for g in rs]),
                       "scheduled_s": statistics.median(scheduled) if scheduled else None})
    stations = [{"station_key": stop, "station_name": stop_names.get(stop, stop), "destination": destination,
                 **summarize([g["gap_s"] for g in rs])}
                for (stop, destination), rs in by_stop.items() if len(rs) >= MIN_STOP_GAPS]
    stations.sort(key=lambda s: -s["cv"])
    return {**head, "line": line, "records": len(mine), "stops_polled": stops_polled, "since": first, **_bus_style(line),
            "summary": _bus_row(line, mine) if mine else None,
            "histogram": [{"bin_start_s": b * GAP_BIN_S, "count": c} for b, c in sorted(bins.items())],
            "hourly": hourly, "stations": stations}


# ---------- Cercanías ----------

def _cercanias_line_key(line: str) -> tuple:
    """C1, C2, C4, C4a, C4b, C5 ... C10: by number, then suffix."""
    m = re.match(r"([A-Za-z]*)(\d*)(.*)", line)
    return (m.group(1), int(m.group(2) or 0), m.group(3))


def _cercanias_style(line: str) -> dict:
    meta = lateness.line_info().get(line, {})
    return {"color": meta.get("color", lateness.DEFAULT_COLOR), "text_color": meta.get("text_color", lateness.DEFAULT_TEXT_COLOR)}


def cercanias_payload(conn, hours: float, line: str | None, now: float) -> dict:
    """Cercanías lateness over the last `hours`: one row per line, or with `line` that line's detail."""
    head = {"hours": hours, "now": now}
    base = {**head, "records": 0, "since": None}
    empty = {**base, "lines": []} if line is None else {
        **base, "line": line, **_cercanias_style(line), "summary": None, "histogram": [], "hourly": []}
    if conn is None:
        return empty
    try:
        visits = stored_delays(conn, now - hours * 3600)
        first = _first_poll(conn, "renfe_trip_updates")
    except sqlite3.Error:  # a database from before Renfe logging: no table
        return empty
    grouped = lateness.by_line(visits, lateness.trip_lines())
    if line is None:
        rows = [{"line": name, **_cercanias_style(name), **lateness.line_stats([v["delay_s"] for v in vs])}
                for name, vs in sorted(grouped.items(), key=lambda kv: _cercanias_line_key(kv[0]))]
        return {**head, "records": sum(len(vs) for vs in grouped.values()), "since": first, "lines": rows}
    mine = grouped.get(line, [])
    delays = [v["delay_s"] for v in mine]
    return {**head, "line": line, "records": len(mine), "since": first, **_cercanias_style(line),
            "summary": lateness.line_stats(delays) if delays else None,
            "histogram": lateness.lateness_histogram(delays), "hourly": lateness.lateness_hourly(mine)}
