"""Gaps between buses, from the logged EMT arrival estimates.

For every polled stop EMT lists the buses on their way, each with the seconds it has left. A bus's countdown
runs down and it drops off the list, so a "visit" (one bus approaching one stop on one line) that ends with
at most ARRIVAL_MAX_ESTIMATE_S to go is an arrival, timed from its last sighting plus that estimate. Of the
visits logged on 2026-10-22, 77% ended that way; 16% vanished with over 5 minutes to go (diverted, or the bus
left the line) and are not counted. A stop is polled about every 74 s, so an arrival is good to 30-40 s and a
gap to about a minute.

Since 2026-10-23 a stop is polled only every ~190 s (37 stops every 3 min), and a bus is then last seen anywhere
from 0 to ~250 s out: the fixed 120 s rule called a third of real arrivals "vanished early", and those in turn
dropped the gaps around them. So `stored_bus_gaps` passes each visit's own polling round, the time to the stop's
next poll (`next_polls`): a visit is an arrival when its last estimate is within that round plus ROUND_SLACK_S,
timed at most one round after the last sighting. Checked by thinning the 74 s log of 2026-10-22 (10:40-23:05) to
190 s rounds: 7,448 gaps against 3,219 with the fixed rule (6,700 from the full log), the all-lines CV 0.590 against
0.600 from the full log (per line: median difference 0.00, p10/p90 -0.04/+0.10 over 43 lines), arrival times
within sd 44 s of the full log's. On 2026-10-22..27 it doubled the gaps found (66,270 against 35,201).

The polls table has no stop column, and a poll that finds no buses leaves no emt_arrivals row, so "the stop
was polled after the bus left" is established another way: the logger polls its stops round-robin (any two
successive polls are about 3.7 s apart), so while successive successful polls stay within MAX_POLL_SPACING_S
of each other the stop was polled too, unless a failed poll names it (its error begins "stop <id>:").
Checked on 8,416 visits: 99.7% confirmed this way against 99.8% by the stop's own next row.

A gap is left out when it may not be one bus after another: too long, across an outage, or with a bus that
vanished early whose projected arrival falls inside it (it may have come, unseen).
"""

import bisect
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from madridsim.analysis.headways import _has_gap

ARRIVAL_MAX_ESTIMATE_S = 120  # a visit ending with more than this to go is not an arrival
CONFIRM_WINDOW_S = 180  # polling must have run unbroken this long after the last sighting
MAX_POLL_SPACING_S = 30  # successive successful polls (any stop) further apart than this are an outage
VISIT_SPLIT_S = 1200  # more than this between sightings of one bus at one stop starts a new visit
STOP_ROUND_S = 90  # a stop is polled about every 74 s (p90 88 s): a bus is gone by the next poll
MAX_BUS_GAP_S = 3600
ROUND_SLACK_S = 90  # a bus last seen up to this much beyond the next poll may still have arrived (estimates run late)


@dataclass(frozen=True)
class Visit:
    """One bus approaching one stop on one line, as of its last sighting."""

    stop_id: str
    line: str
    destination: str | None
    bus_id: str
    last_seen: float
    last_estimate: int


def find_visits(rows: Iterable[tuple]) -> list[Visit]:
    """Rows are (stop_id, line, destination, bus_id, polled_at, estimate_s) ordered by (stop_id, line, bus_id,
    polled_at). Rows with no bus or no estimate are skipped."""
    visits: list[Visit] = []
    key = None
    for stop_id, line, destination, bus_id, polled_at, estimate in rows:
        if bus_id is None or estimate is None:
            continue
        visit = Visit(stop_id, line, destination, bus_id, polled_at, estimate)
        if (stop_id, line, bus_id) == key and polled_at - visits[-1].last_seen <= VISIT_SPLIT_S:
            visits[-1] = visit
        else:
            visits.append(visit)
        key = (stop_id, line, bus_id)
    return visits


def polled_through(poll_times: list[float], failed: dict[str, list[float]], stop_id: str, t0: float, t1: float) -> bool:
    """True when the stop was polled successfully all through [t0, t1]: successful polls (any stop, sorted) never
    further apart than MAX_POLL_SPACING_S, and no failed poll of this stop inside."""
    if _has_gap(poll_times, t0, t1, MAX_POLL_SPACING_S):
        return False
    blocked = failed.get(stop_id, ())
    i = bisect.bisect_left(blocked, t0)
    return not (i < len(blocked) and blocked[i] <= t1)


def next_polls(stop_polls: dict[str, list[float]], visits: list[Visit]) -> dict[Visit, float]:
    """Each visit's polling round: seconds from its last sighting to the stop's next poll that returned buses.
    A stop polled but empty leaves no row, so a round longer than 2.5 x the stop's median is not trusted
    (the visit then keeps the fixed rule)."""
    medians = {}
    for stop, times in stop_polls.items():
        steps = sorted(b - a for a, b in zip(times, times[1:]))
        medians[stop] = steps[len(steps) // 2] if steps else None
    out = {}
    for v in visits:
        times = stop_polls.get(v.stop_id, ())
        i = bisect.bisect_right(times, v.last_seen)
        if i < len(times) and medians[v.stop_id] and times[i] - v.last_seen <= 2.5 * medians[v.stop_id]:
            out[v] = times[i] - v.last_seen
    return out


def classify(visits: list[Visit], poll_times: list[float], failed: dict[str, list[float]],
             now: float, rounds: dict[Visit, float] | None = None) -> tuple[list[dict], list[dict]]:
    """(arrivals, untimed). A visit counts once CONFIRM_WINDOW_S of unbroken polling has passed since its last
    sighting: close to the stop it is an arrival, otherwise a bus that left the list early (`untimed`, with the
    time it was projected to arrive). Visits still approaching, or with polling broken after them, are neither.
    With `rounds` (see `next_polls`) "close" and the timing cap follow the visit's own polling round."""
    arrivals, untimed = [], []
    rounds = rounds or {}
    for v in visits:
        r = rounds.get(v)
        close = ARRIVAL_MAX_ESTIMATE_S if r is None else max(ARRIVAL_MAX_ESTIMATE_S, r + ROUND_SLACK_S)
        cap = STOP_ROUND_S if r is None else max(STOP_ROUND_S, r)
        end = v.last_seen + (CONFIRM_WINDOW_S if r is None else max(CONFIRM_WINDOW_S, r + 30))
        if end > now or not polled_through(poll_times, failed, v.stop_id, v.last_seen, end):
            continue
        where = {"stop_id": v.stop_id, "line": v.line, "destination": v.destination}
        if v.last_estimate <= close:
            arrivals.append({**where, "bus_id": v.bus_id, "arrived_at": v.last_seen + min(v.last_estimate, cap)})
        else:
            untimed.append({**where, "projected_at": v.last_seen + v.last_estimate})
    return arrivals, untimed


def bus_gaps(arrivals: list[dict], untimed: list[dict], poll_times: list[float],
             failed: dict[str, list[float]]) -> tuple[list[dict], dict[str, int]]:
    """Gaps between consecutive arrivals of one line towards one destination at one stop, and how many candidate
    gaps were dropped, by the first reason that applies."""
    dropped = {"not_positive": 0, "too_long": 0, "outage": 0, "untimed_bus": 0}
    streams: dict[tuple, list[float]] = defaultdict(list)
    for a in arrivals:
        streams[(a["stop_id"], a["line"], a["destination"])].append(a["arrived_at"])
    hidden: dict[tuple, list[float]] = defaultdict(list)
    for u in untimed:
        hidden[(u["stop_id"], u["line"], u["destination"])].append(u["projected_at"])
    for times in hidden.values():
        times.sort()
    gaps = []
    for key, times in streams.items():
        times.sort()
        for a, b in zip(times, times[1:]):
            lost = hidden.get(key, [])
            i = bisect.bisect_right(lost, a)
            if b - a <= 0:
                reason = "not_positive"
            elif b - a > MAX_BUS_GAP_S:
                reason = "too_long"
            elif not polled_through(poll_times, failed, key[0], a, b):
                reason = "outage"
            elif i < len(lost) and lost[i] < b:
                reason = "untimed_bus"
            else:
                gaps.append({"stop_id": key[0], "line": key[1], "destination": key[2], "arrived_at": b, "gap_s": b - a})
                continue
            dropped[reason] += 1
    return gaps, dropped


# INDEXED BY: left alone, SQLite serves the ORDER BY from the (stop, line, time) index and filters the window row by
# row, so a one-hour window reads the whole log. The time index (made by logger.store on every writable connect)
# searches just the window and sorts it.
ROWS_SQL = ("SELECT stop_id, line, destination, bus_id, polled_at, estimate_s FROM emt_arrivals"
            " INDEXED BY emt_arrivals_time WHERE polled_at >= ? AND polled_at < ? AND bus_id IS NOT NULL"
            " ORDER BY stop_id, line, bus_id, polled_at")


def stored_arrivals(conn, since: float, now: float | None = None) -> tuple[list[dict], list[dict], list[float], dict]:
    """(arrivals, untimed, poll times, failed polls by stop) from rows logged in [since, now): what `bus_gaps`
    takes. Nothing logged at or after `now` is read, so a backtest can fit on the past alone."""
    now = time.time() if now is None else now
    visits = find_visits(conn.execute(ROWS_SQL, (since, now)))
    stop_polls: dict[str, list[float]] = defaultdict(list)
    for stop_id, polled_at in conn.execute(
            "SELECT DISTINCT stop_id, polled_at FROM emt_arrivals INDEXED BY emt_arrivals_time"
            " WHERE polled_at >= ? AND polled_at < ? ORDER BY polled_at", (since, now)):
        stop_polls[stop_id].append(polled_at)
    poll_times = [t for (t,) in conn.execute(
        "SELECT polled_at FROM polls WHERE source='emt' AND ok=1 AND polled_at >= ? AND polled_at < ? ORDER BY polled_at",
        (since, now))]
    failed: dict[str, list[float]] = defaultdict(list)
    for polled_at, error in conn.execute(
            "SELECT polled_at, error FROM polls WHERE source='emt' AND ok=0 AND polled_at >= ? AND polled_at < ?"
            " ORDER BY polled_at", (since, now)):
        named = re.match(r"stop (\S+?):", error or "")
        if named:
            failed[named.group(1)].append(polled_at)
    arrivals, untimed = classify(visits, poll_times, failed, now, next_polls(stop_polls, visits))
    return arrivals, untimed, poll_times, failed


def stored_bus_gaps(conn, since: float, now: float | None = None) -> tuple[list[dict], dict[str, int]]:
    """Bus gaps (and the dropped counts) from the logger database, for arrivals since `since`."""
    arrivals, untimed, poll_times, failed = stored_arrivals(conn, since, now)
    gaps, dropped = bus_gaps(arrivals, untimed, poll_times, failed)
    return [g for g in gaps if g["arrived_at"] >= since], dropped
