"""Metro headways measured from the logged arrivals, used in place of the published ones where there is enough data.

The planner takes a Metro ride's wait from its line's headway in the model: the published bands or, for Line 3
(which the expired Metro GTFS lacks), an assumption. The logged gaps between trains show what the lines really
run (`madridsim check-waits`: on 2026-10-22 trains came about 12% closer together than published, Line 3 about
35%). A band (line, day type, time window) takes the mean logged gap in its window when
- it holds at least MIN_GAPS gaps, and
- they come from MIN_DAYS different days of that day type (MIN_DAYS_ASSUMED for a line with no published
  headway, where the alternative is a guess). The gaps between stations of one line are the same trains, so
  their count overstates the evidence; separate days are what shows a pattern from a bad day. A day type the
  window holds fewer than MIN_DAYS logged days of (`logged_days`: a 14-day window has two Fridays, two Saturdays,
  two Sundays) needs all of them (with ADAPTIVE_MIN_DAYS; off, those day types never qualified and always ran on
  the published headway, up to ~9% longer than the trains: docs/timing_calibration_2026-11.md).
Every other band keeps the published headway.

Ride times too (`hop_times`): Metro's GTFS gets each line's end-to-end time about right but spreads it badly over
the stations. On 2026-10-22..28, followed train by train, the short central hops ran 15-40 s over the schedule
(Line 2 Sol -> Sevilla +32 s on a scheduled 51 s, Line 4 Goya -> Lista +40 s on 91 s) and the long outer ones
50-80 s under it (Line 2 Ventas -> La Elipa -71 s on 210 s), the same in both directions, so it is the timetable
and not a board's timing (a board logging late would lengthen the hop into its station and shorten the one out of
it). A central ride came out 10-20% slower than planned (Argüelles -> Goya on Line 4: 11 min, planned 9). A hop
timed on at least HOP_MIN_SAMPLES trains on HOP_MIN_DAYS days takes its logged mean, by part of the day (trains run
faster from LATE_HOUR); the others keep the schedule.

The model itself stays as built from the schedule: `adjust` returns a copy with the measured bands and ride times,
so it follows the logs without rebuilding the cached model.
"""

import json
import logging
import math
import os
import sqlite3
import threading
import time
from dataclasses import replace

from madridsim import config
from madridsim.gtfs.network import gtfs_line
from madridsim.routing.model import Model, day_type_of, metro_topology

MIN_GAPS = 100
MIN_DAYS = 3
MIN_DAYS_ASSUMED = 1
# A day type with fewer than MIN_DAYS logged days in the window needs every one it has (`days_needed`), instead of
# never qualifying (False: the rule before 2026-11-11, under which Fridays, Saturdays and Sundays kept the published
# headway). The rollback switch for the 2026-11 timing calibration.
ADAPTIVE_MIN_DAYS = True
# A band (published windows run for hours: the evening one to 01:30) is cut into pieces of this many seconds, each
# taking its own logged mean gap where it has enough (`_split_band`): late at night, trains thin out within a band (on
# 2026-10-29..11-10 the gaps after 01:00 ran 8% over the band's mean). None: one headway per band, as before
# 2026-11-12, the rollback switch (docs/timing_calibration_2026-11.md).
SUB_BAND_S: int | None = 1800
SLOT_S = 300  # published bands start and end on multiples of this
WINDOW_DAYS = 14
REFRESH_S = 3 * 3600
# The measurement a snapshot was built with: one built by an older version is rebuilt at once, not REFRESH_S later.
# 2: hops into a section break timed on the arriving trains (2026-11-12). A deploy that changes how the gaps or hops
# are measured bumps it, so the server doesn't plan on the old figures for up to REFRESH_S after a restart.
SNAPSHOT_VERSION = 2
RETRY_S = 600  # after a failed refresh
SNAPSHOT = config.DATA_DIR / "router" / "measured_headways.json"
# Measured hop (station to station) times
HOP_MIN_SAMPLES = 50  # trains timed over a hop, in its part of the day, for the logged time to replace the schedule
HOP_MIN_DAYS = 2  # ... on this many service days
HOP_FIRST_PASS_MIN = 20  # trains needed for a hop's first-pass median (which centres the second pass's matching)
HOP_MIN_MATCH = 0.5  # a hop few trains can be followed over (under this share of the route's median count) is a mismatch
HOP_RATIO = (0.5, 2.0)  # a measured hop outside this ratio of the scheduled one is not used ...
# ... unless it runs into a section break and is within this of it: trains run slowly into the platform they turn
# back from, so a short hop can take twice its timetabled time and still be the same trains (Montecarmelo -> Tres
# Olivos: 63 s scheduled, ~135 s logged)
HOP_MAX_OFF_S = 120
LATE_HOUR = 22  # service hours from this one on are "late" (trains run faster), the others "day"
USE_HOP_TIMES = True  # plan Metro rides on the measured hop times (False: the timetable's, as before 2026-10-28)

_lock = threading.Lock()
_log = logging.getLogger("madridsim.measured")
_state: dict = {"snapshot": None, "refreshing": False}
_adjusted: dict[str, tuple] = {}  # service date -> (model adjusted, snapshot used, adjusted copy)


def gap_sums(gaps: list[dict]) -> dict[str, dict[str, list[float]]]:
    """Logged gaps (from `clean_gaps`) -> {"day type|line|slot": {service date: [gaps, total seconds]}}, a gap
    counted in the slot (SLOT_S of the service day) and on the day it was half way through."""
    from madridsim.routing.planner import service_time

    cells: dict[str, dict[str, list[float]]] = {}
    for r in gaps:
        midnight, secs = service_time(r["arrived_at"] - r["headway_s"] / 2)
        key = f"{day_type_of(midnight.date())}|{gtfs_line(r['line'])}|{int(secs // SLOT_S)}"
        one = cells.setdefault(key, {}).setdefault(midnight.date().isoformat(), [0, 0.0])
        one[0] += 1
        one[1] += r["headway_s"]
    return cells


def hop_part(service_hour: float) -> str:
    return "late" if service_hour >= LATE_HOUR else "day"


def hop_times(records: list[dict], routes: dict | None = None) -> dict[str, dict]:
    """Logged Metro arrivals (headways.stored_arrivals records) -> {trains route id: {"n": hops on the route,
    "hops": {hop index: {part: [trains, mean seconds, days]}}}}, part "day", "late" (`hop_part`, by the hour the
    train left the hop's first station) or "all".

    Trains are followed station to station (analysis/ride_times.follow_trains). A first pass on the scheduled
    hops gives each hop's median; the second, the one measured, follows them on those medians, so a hop the
    schedule has a minute off isn't matched lopsidedly. Hops followed on fewer than HOP_MIN_MATCH of the route's
    usual count, or off the schedule by more than HOP_RATIO, are left out."""
    from statistics import median

    from madridsim.analysis.coverage import service_slot
    from madridsim.analysis.ride_times import follow_trains, metro_route_times

    routes, times = metro_route_times(records, routes)
    out: dict[str, dict] = {}
    for rid, by_i in times.items():
        route = routes[rid]
        sched = [b - a for a, b in zip(route.cum_s, route.cum_s[1:])]
        first: dict[int, list[float]] = {}
        for chain in follow_trains(by_i, sched, getattr(route, "section_breaks", None) or ()):
            for (i, ta), (_, tb) in zip(chain, chain[1:]):
                first.setdefault(i, []).append(tb - ta)
        centred = [median(first[i]) if len(first.get(i, ())) >= HOP_FIRST_PASS_MIN else s for i, s in enumerate(sched)]
        samples: dict[int, list[tuple[float, str, str]]] = {}
        for chain in follow_trains(by_i, centred, getattr(route, "section_breaks", None) or ()):
            for (i, ta), (_, tb) in zip(chain, chain[1:]):
                day, hour = service_slot(ta)
                samples.setdefault(i, []).append((tb - ta, hop_part(hour), day.isoformat()))
        if not samples:
            continue
        usual = median(len(v) for v in samples.values())
        hops = {}
        for i, v in samples.items():
            if len(v) < HOP_MIN_MATCH * usual:
                continue
            stats = {}
            for part in ("day", "late", "all"):
                sel = [(dt, d) for dt, p, d in v if part in ("all", p)]
                if sel:
                    mean = sum(dt for dt, _ in sel) / len(sel)
                    into_break = i + 1 in (getattr(route, "section_breaks", None) or ())
                    if HOP_RATIO[0] <= mean / sched[i] <= HOP_RATIO[1] or (into_break and abs(mean - sched[i]) <= HOP_MAX_OFF_S):
                        stats[part] = [len(sel), round(mean, 1), len({d for _, d in sel})]
            if stats:
                hops[str(i)] = stats
        if hops:
            out[rid] = {"n": len(sched), "hops": hops}
    return out


def _hop_seconds(stats: dict | None, part: str) -> float | None:
    for key in (part, "all"):
        s = (stats or {}).get(key)
        if s and s[0] >= HOP_MIN_SAMPLES and s[2] >= HOP_MIN_DAYS:
            return float(s[1])
    return None


def measured_offsets(offsets: list[float], info: dict, part: str, start: int = 0) -> tuple[list[float], int]:
    """A band's stop offsets with each hop's measured time where there is one (`hop_times` info of its trains.py
    route, whose station `start` is the band's first stop; a loop's second lap repeats the first), and how many
    hops changed."""
    n = info["n"]
    out, changed = [offsets[0]], 0
    for k in range(len(offsets) - 1):
        got = _hop_seconds(info["hops"].get(str((start + k) % n)), part)
        changed += got is not None
        out.append(out[-1] + (got if got is not None else offsets[k + 1] - offsets[k]))
    return out, changed


def window_mean(cells: dict, day_type: str, line: str, start: float, end: float) -> tuple[float, int, int] | None:
    """(mean gap in seconds, gaps, days) logged for `line` on `day_type` days within [start, end) of the service
    day (whole slots only), or None if there are none."""
    n, total, days = 0, 0.0, set()
    for slot in range(math.ceil(start / SLOT_S), int(end // SLOT_S)):
        for day, (k, s) in cells.get(f"{day_type}|{line}|{slot}", {}).items():
            n += k
            total += s
            days.add(day)
    return (total / n, n, len(days)) if n else None


def logged_days(cells: dict) -> dict[str, int]:
    """Day type -> how many service days of it the measured gaps (`gap_sums` cells) cover, on any line."""
    days: dict[str, set] = {}
    for key, by_day in cells.items():
        days.setdefault(key.split("|", 1)[0], set()).update(by_day)
    return {dt: len(v) for dt, v in days.items()}


def days_needed(published: bool, available: int) -> int:
    """Separate days of logged gaps a band needs to take their mean: MIN_DAYS (MIN_DAYS_ASSUMED for a line with no
    published headway), or with ADAPTIVE_MIN_DAYS every day of that day type the window has logged when it has
    fewer (at least one)."""
    need = MIN_DAYS if published else MIN_DAYS_ASSUMED
    return max(1, min(need, available)) if ADAPTIVE_MIN_DAYS else need


def _split_band(band, cells: dict, day_type: str, line: str, available: int, by_day: dict) -> list:
    """`band` cut into SUB_BAND_S pieces, each with the mean logged gap of its own time where that has MIN_GAPS gaps
    from `days_needed` days, else the band's headway; the band itself when no piece differs. A band's window is its
    trains' departures from the route's first stop, so a piece's gaps are read half the route's running time later,
    where its trains are mid-route."""
    shift = band.offsets[-1] / 2 if band.offsets else 0.0
    days = days_needed(bool(by_day.get(day_type) or by_day.get("weekday")), available)
    edges = [band.start] + [t for t in range(int(band.start // SUB_BAND_S + 1) * SUB_BAND_S, int(band.end), SUB_BAND_S)
                            if t > band.start] + [band.end]
    pieces = []
    for a, b in zip(edges, edges[1:]):
        got = window_mean(cells, day_type, line, a + shift, b + shift)
        headway = got[0] if got and got[1] >= MIN_GAPS and got[2] >= days else band.headway
        if pieces and abs(pieces[-1].headway - headway) < 1e-9:
            pieces[-1] = replace(pieces[-1], end=b)
        else:
            pieces.append(replace(band, start=a, end=b, headway=headway))
    return pieces if len(pieces) > 1 else [band]


def _refresh() -> dict:
    from madridsim.analysis.headways import clean_gaps, stored_arrivals
    from madridsim.logger import store

    try:
        with _lock:
            snapshot = {"built_at": time.time(), "window_days": WINDOW_DAYS, "cells": {}, "version": SNAPSHOT_VERSION}
            if config.DB_PATH.exists():
                conn = store.connect(readonly=True)
                try:
                    records = stored_arrivals(conn, time.time() - WINDOW_DAYS * 86400)
                    snapshot["cells"] = gap_sums(clean_gaps(records))
                    snapshot["hops"] = hop_times(records)
                    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
                    tmp = SNAPSHOT.with_suffix(".tmp")
                    tmp.write_text(json.dumps(snapshot))
                    os.replace(tmp, SNAPSHOT)
                except sqlite3.OperationalError:  # no table yet
                    pass
                finally:
                    conn.close()
            _state["snapshot"] = snapshot
            _state["failed_at"] = None
    except Exception:
        _state["failed_at"] = time.time()  # the old figures keep serving; tried again after RETRY_S
        _log.exception("measured headways not refreshed")
        raise
    finally:
        _state["refreshing"] = False  # else one unexpected error froze the measured headways for good
    return snapshot


def current() -> dict:
    """The measured gaps: from memory or the file the last refresh wrote. Rebuilt in the background once
    REFRESH_S old or built by an older measurement (SNAPSHOT_VERSION; the old figures serve meanwhile, about a
    minute); the first one is built before returning."""
    snapshot = _state["snapshot"]
    if snapshot is None:
        try:
            snapshot = json.loads(SNAPSHOT.read_text())
        except (OSError, ValueError):
            return _refresh()
        _state["snapshot"] = snapshot
    stale = (time.time() - snapshot["built_at"] > REFRESH_S or "hops" not in snapshot  # (a file from before hop times)
             or snapshot.get("version") != SNAPSHOT_VERSION)
    if (stale and not _state["refreshing"]
            and time.time() - (_state.get("failed_at") or 0) > RETRY_S):
        _state["refreshing"] = True
        threading.Thread(target=_refresh_quietly, daemon=True).start()
    return snapshot


def _refresh_quietly() -> None:
    try:
        _refresh()
    except Exception:  # noqa: BLE001 - logged by _refresh
        pass


def adjust(model: Model, snapshot: dict | None = None) -> Model:
    """A copy of `model` whose Metro bands take their headway, and their ride times (`hop_times`, when
    USE_HOP_TIMES), from the logs where there is enough of it."""
    from madridsim.gtfs.network import load_network

    snapshot = current() if snapshot is None else snapshot
    cells = snapshot["cells"]
    hop_info = (snapshot.get("hops") or {}) if USE_HOP_TIMES else {}
    if not cells and not hop_info:
        return model
    cached = _adjusted.get(model.service_date)
    if cached and cached[0] is model and cached[1] is snapshot:
        return cached[2]
    published = load_network().scheduled_headways
    chosen: dict[tuple, float | None] = {}  # (line, start, end) -> measured headway, or None
    available = logged_days(cells).get(model.day_type, 0) if cells else 0
    routes = []
    timed_routes, timed_hops, all_hops = set(), 0, 0
    # Lines 7, 9 and 10 are a route per section (model._metro), but the logged gaps are pooled by line, and most
    # of a line's boards are on its trunk: only the longest section of a topology route takes the line's gaps.
    longest: dict[str, int] = {}
    for r in model.routes:
        if (topo := metro_topology(r)) is not None:
            longest[topo[0]] = max(longest.get(topo[0], 0), len(r.stops))
    for r in model.routes:
        if r.mode != "metro" or r.kind != "freq":
            routes.append(r)
            continue
        topo = metro_topology(r)
        info = hop_info.get(topo[0]) if topo else None
        branch = topo is not None and len(r.stops) < longest[topo[0]]
        offsets_for: dict[str, list[float]] = {}  # part of the day -> measured offsets (bands share them)
        bands = []
        for b in r.bands:
            key = (r.line, b.start, b.end)
            if not branch and key not in chosen:
                got = window_mean(cells, model.day_type, r.line, b.start, b.end) if cells else None
                by_day = published.get(r.line, {})
                days = days_needed(bool(by_day.get(model.day_type) or by_day.get("weekday")), available)
                chosen[key] = got[0] if got and got[1] >= MIN_GAPS and got[2] >= days else None
            changes = {"headway": chosen[key]} if not branch and chosen[key] else {}
            if info:
                part = hop_part((b.start + b.end) / 2 / 3600)
                if part not in offsets_for:
                    offsets_for[part], n_changed = measured_offsets(b.offsets, info, part, topo[1])
                    if n_changed:
                        timed_routes.add(r.id)
                    timed_hops += n_changed
                    all_hops += len(b.offsets) - 1
                changes["offsets"] = offsets_for[part]
            band = replace(b, **changes) if changes else b
            bands.extend(_split_band(band, cells, model.day_type, r.line, available, published.get(r.line, {}))
                         if SUB_BAND_S and not branch and cells else [band])
        routes.append(replace(r, bands=bands))
    measured = [k for k, h in chosen.items() if h]
    assumptions = model.assumptions
    if measured:
        lines = sorted({k[0] for k in measured}, key=lambda x: (len(x), x))
        assumptions = assumptions + [f"Metro headways measured from logged arrivals in {len(measured)} of {len(chosen)} "
                                     f"line/time windows (lines {', '.join(lines)}); the others use the published ones"]
    if timed_hops:
        assumptions = assumptions + [f"Metro ride times measured from logged trains on {timed_hops} of {all_hops} "
                                     f"station-to-station hops ({len(timed_routes)} routes); the others use the timetable"]
    result = replace(model, routes=routes, assumptions=assumptions)
    _adjusted[model.service_date] = (model, snapshot, result)
    return result
