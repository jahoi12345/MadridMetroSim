"""Cercanías lateness by line, from the logged Renfe trip updates.

analysis/delays.py reads each stop visit's delay (the last update made within two minutes of the predicted
arrival); this groups those visits by line and summarizes them. Lateness is judged against the published
timetable: on 2026-10-22 the scheduled time implied by the feed matched the static timetable to within a
minute in 99.7% of sampled visits. Early counts as on time (delay 0).
"""

import csv
from collections import defaultdict
from datetime import datetime
from functools import lru_cache

from madridsim import config
from madridsim.analysis.delays import ON_TIME_S
from madridsim.analysis.headways import summarize

LATE_S = 300  # "5+ minutes late"
LATE_BIN_S, LATE_LAST_BIN = 60, 15  # histogram: one-minute bins, the last holding 15 minutes or more
DEFAULT_COLOR, DEFAULT_TEXT_COLOR = "#888888", "#FFFFFF"


def _rows(name: str):
    with open(config.GTFS_DIR / "cercanias" / name, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


@lru_cache(maxsize=1)
def trip_lines() -> dict[str, str]:
    """Trip id -> line name (the route's short name, e.g. C5, C4a) for the Madrid Cercanías timetable."""
    if not (config.GTFS_DIR / "cercanias" / "trips.txt").exists():
        return {}
    short = {r["route_id"]: r["route_short_name"] for r in _rows("routes.txt")}
    return {t["trip_id"]: short[t["route_id"]] for t in _rows("trips.txt") if t["route_id"] in short}


@lru_cache(maxsize=1)
def line_info() -> dict[str, dict[str, str]]:
    """Line name -> {"color", "text_color"}, '#'-prefixed, from the feed's routes."""
    if not (config.GTFS_DIR / "cercanias" / "routes.txt").exists():
        return {}
    info: dict[str, dict[str, str]] = {}
    for r in _rows("routes.txt"):
        info.setdefault(r["route_short_name"], {"color": "#" + r["route_color"] if r["route_color"] else DEFAULT_COLOR,
                                                "text_color": "#" + r["route_text_color"] if r["route_text_color"] else DEFAULT_TEXT_COLOR})
    return info


def line_stats(delays: list[float]) -> dict:
    """n, median / p10 / p90 lateness in seconds, and the shares within a minute and 5+ minutes late (0-1)."""
    s = summarize(delays)
    return {"n": s["n"], "median": s["median"], "p10": s["p10"], "p90": s["p90"],
            "on_time": sum(d < ON_TIME_S for d in delays) / len(delays),
            "late5": sum(d >= LATE_S for d in delays) / len(delays)}


def by_line(visits: list[dict], lines: dict[str, str]) -> dict[str, list[dict]]:
    """Group stop visits by line; visits of trips not in `lines` are left out."""
    out: dict[str, list[dict]] = defaultdict(list)
    for v in visits:
        line = lines.get(v["trip_id"])
        if line is not None:
            out[line].append(v)
    return dict(out)


def lateness_histogram(delays: list[float]) -> list[dict]:
    bins: dict[int, int] = defaultdict(int)
    for d in delays:
        bins[min(int(d // LATE_BIN_S), LATE_LAST_BIN)] += 1
    return [{"bin_start_s": b * LATE_BIN_S, "count": c} for b, c in sorted(bins.items())]


def lateness_hourly(visits: list[dict]) -> list[dict]:
    """By the local hour of each visit's scheduled time: n and median / p10 / p90 lateness."""
    by_hour: dict[int, list[float]] = defaultdict(list)
    for v in visits:
        by_hour[datetime.fromtimestamp(v["scheduled"]).hour].append(v["delay_s"])
    out = []
    for hour, delays in sorted(by_hour.items()):
        s = summarize(delays)
        out.append({"hour": hour, "n": s["n"], "median": s["median"], "p10": s["p10"], "p90": s["p90"]})
    return out
