"""Backtest: does the Monte Carlo's "85% on time" come true 85% of the time?

For historical (origin, destination, departure) cases, plan as of that time, predict with the Monte Carlo
(`routing.montecarlo.simulate`) fitted only on data logged before then, and replay the planned itinerary on
what the logger saw to get the arrival that would have happened. Then compare: calibration of P(on time) for
several deadlines per case (reliability table, Brier score), coverage of the p10-p90 interval, the PIT
histogram (where each actual arrival falls in its predicted distribution) and the bias of p50, overall and by
mode mix, day type, hour band and how many days of training data the fit had.

No leakage. Each case is planned with `Distributions.from_db` (and the measured Metro headways the planner
uses, `routing.measured`) fitted on the WINDOW_DAYS before a cutoff at or before its departure (the latest
multiple of `refit_hours` after 04:00, the start of the service day): `from_db(until_ts=cutoff)` where it takes
one, else `from_db` on a connection whose logged tables are TEMP views restricted to [cutoff - WINDOW_DAYS,
cutoff) (`connect_as_of`, also used for the measured headways), with the clock it reads set to the cutoff.

The replay (`replay`), leg by leg, with t the time the passenger is ready:
- Walks and transfers take their planned time. Walking isn't observable, so the outcome has no walking
  spread; the "transit" variant of the prediction removes it from the model too (walking at the planner's
  speed, fixed entry/interchange times) for a like-for-like comparison. The "model" variant is the Monte
  Carlo exactly as the planner runs it.
- Metro: the first train logged arriving at the boarding platform at or after t (`metro_arrivals`, plus a
  train seen at a station up to FILL_REACH before or after and shifted by the scheduled time, when this platform
  missed it: detection misses ~a quarter of trains at a given board; a platform with no board, or one missing
  most trains, starts from its busiest neighbour's, see `Observed.board_times`). The train is then tracked hop by hop to the
  alighting station: at each station the logged arrival nearest the expected time (within a tolerance that
  widens with the time since the last match) is the same train. A ride's tail with no match (e.g. the last
  hop into a terminus, which has no board) runs on the scheduled hop times; `observed` is the fraction of the
  ride's scheduled time covered by matched stations. Boarding is not allowed while the line's boards were
  not updating (`line_alive`: no metro_boards row for the line for LINE_STALE_S, e.g. Line 7 vanishing from
  the feed on 2026-10-25 11:42-12:03), so feed dropouts aren't counted as lateness.
- Cercanías: every timetabled train from the boarding to the alighting stop (any line, as the planner
  offers them) with its actual times: scheduled + the delay Renfe reported at that stop (`delays.stored_delays`),
  or at the trip's nearest stop in time when that stop has no update. The first to leave at or after t is
  taken. If that train was never seen in the feed the case is left out (it may have run, or been cancelled).
- EMT: only at the stops the logger samples (37). The first bus of the line logged arriving at or after t
  (`bus_gaps`, each stop's own polling round deciding what counts as an arrival: EMT_POLL_ROUNDS); its arrival
  at the alighting stop when that stop is sampled too (same bus id), else the planned ride time, and then the case is reported apart (`emt_ride_planned`), not in the headline metrics.
- Metro Ligero: no live data, so cases using it are left out. So would be a Metro loop whose boards can't be
  told apart by direction (Lines 6 and 12 can: by platform, trains.LOOP_PLATFORM_ROUTES; see `replay_metro`).

Every case that can't be replayed is counted under its reason in the report.

Known limits: a Metro train is "caught" when it arrives at or after t (dwell ignored, detections are good to
~30 s); short-turning trains are not modelled (nor are they by the planner). Clock-change days are planned on
the GTFS clock (planner.service_day_start), so they are backtested like any other.
"""

import bisect
import inspect
import json
import math
import random
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import fmean, median
from unittest import mock

import numpy as np

from madridsim.analysis.coverage import BANDS, day_type, service_slot
from madridsim.trains import LOOP_DIRECTION_LABELS

WINDOW_DAYS = 14  # what from_db and the measured headways read
SERVICE_DAY_START_H = 4
DEADLINE_OFFSETS_MIN = (-4, -2, 0, 2, 4, 7, 10, 15)  # deadlines per case: planned arrival + these minutes
CASE_HOURS = (6.0, 23.5)  # departures sampled in this part of the day
STRATA = (("metro", 0.6), ("cercanias", 0.25), ("emt", 0.15))  # how origin/destination pairs are drawn
REPLAY_HORIZON_S = 4 * 3600  # a case needs this much logged data after its departure

# Metro replay
MAX_WAIT_S = 45 * 60  # no train logged within this: not replayable
PRE_EVIDENCE_S = 30 * 60  # the platform (or a neighbour) must have logged a train this long before t
DEDUPE_S = 90  # trains closer than this at one platform are one train (neighbours' shifted times) ...
OWN_DEDUPE_S = 60  # ... or, between two the platform logged itself, this
FILL_RATIO = 1.6  # a gap this many times the local median gap may hide a missed train ...
FILL_MARGIN = 0.3  # ... which a neighbour's train fills when this share of the median gap clear of both ends
FILL_REACH = 3  # neighbours this many stations either side fill gaps
SPARSE_SHARE = 0.6  # a platform logging fewer than this share of its busiest neighbour's trains starts from that one's
TRACK_TOL_S = 75  # tracking a train: base tolerance at the next station ...
TRACK_TOL_FRAC = 0.15  # ... plus this share of the time since the last station it was matched at
LINE_STALE_S = 240  # a line with no board row for this long wasn't updating (feed dropout)
POLL_GAP_S = 120

# Cercanías replay
RT_SAME_STOP_S = 1800  # a Renfe stop record within this of the scheduled time is that stop visit
RT_NEAREST_S = 1200  # else the trip's delay at its nearest stop within this

CANCEL_LOOKBACK_S = 3 * 3600  # a cancellation reported this long before a stop's time still counts


def cancellations_from_raw(folder: Path, start: float, end: float, trip_ids=None):
    """(trip_id, feed time) of every CANCELED trip in archived Renfe trip updates (*.pb.gz, one per poll) whose
    feed time is in [start, end): the logger keeps these raw responses, so this recovers cancellations logged
    before the database stored them."""
    import gzip

    from google.transit import gtfs_realtime_pb2

    canceled = gtfs_realtime_pb2.TripDescriptor.CANCELED
    days = {(datetime.fromtimestamp(start) + timedelta(days=k)).strftime("%Y-%m-%d")
            for k in range(int((end - start) // 86400) + 2)}
    for day_dir in sorted(p for p in folder.iterdir() if p.is_dir() and p.name in days):
        for f in sorted(day_dir.glob("*.pb.gz")):
            feed = gtfs_realtime_pb2.FeedMessage()
            try:
                feed.ParseFromString(gzip.decompress(f.read_bytes()))
            except Exception:  # noqa: BLE001 - a truncated archive file is skipped
                continue
            ts = feed.header.timestamp
            if not (start <= ts < end):
                continue
            for e in feed.entity:
                if e.HasField("trip_update") and e.trip_update.trip.schedule_relationship == canceled:
                    trip_id = e.trip_update.trip.trip_id
                    if trip_ids is None or trip_id in trip_ids:
                        yield trip_id, ts


# EMT replay
EMT_POLL_SPACING_S = 30
# A bus is an arrival when its last estimate falls within its stop's own polling round (bus_gaps.next_polls), as the
# gaps the Monte Carlo is fitted on are found. False (before 2026-11-12): the fixed 120 s rule, which with stops
# polled every ~190 s since 2026-10-23 missed ~30% of the buses (13,631 arrivals against 19,168 on 2026-11-05), so
# replayed bus waits came out ~1.2 x the headway (docs/timing_calibration_2026-11.md). The rollback switch.
EMT_POLL_ROUNDS = True


# ---------- as-of fits ----------

AS_OF_TABLES = {"metro_arrivals": "arrived_at", "renfe_trip_updates": "feed_ts", "emt_arrivals": "polled_at",
                "polls": "polled_at", "metro_boards": "polled_at", "metro_departures": "departed_at"}


def connect_as_of(path, cutoff: float, window_days: float = WINDOW_DAYS) -> sqlite3.Connection:
    """A read-only connection on which the logged tables only hold rows from [cutoff - window_days, cutoff):
    TEMP views of the same names shadow the tables (SQLite resolves unqualified names in temp first)."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    lo = float(cutoff - window_days * 86400)
    for table, col in AS_OF_TABLES.items():
        if table in have:
            extra = f" AND arrival_time < {float(cutoff)!r}" if table == "renfe_trip_updates" else ""
            conn.execute(f"CREATE TEMP VIEW {table} AS SELECT * FROM main.{table} "
                         f"WHERE {col} >= {lo!r} AND {col} < {float(cutoff)!r}{extra}")
    return conn


@dataclass
class Fit:
    cutoff: float
    dists: object  # Distributions
    snapshot: dict  # routing.measured snapshot (measured Metro headways and hop times) as of the cutoff
    training_days: int  # complete service days before the cutoff's with at least TRAINING_DAY_GAPS clean Metro gaps
    note: str


TRAINING_DAY_GAPS = 2000


def fit_as_of(path, cutoff: float) -> Fit:
    """Distributions and measured headways from the WINDOW_DAYS before `cutoff` only. `from_db(until_ts=...)`
    when it takes one, on the plain read-only connection (its own queries stop at until_ts); otherwise
    `from_db` on the as-of views. Either way the clock it may read is set to the cutoff."""
    from madridsim.analysis.headways import clean_gaps, stored_arrivals
    from madridsim.routing.measured import gap_sums, hop_times
    from madridsim.routing.montecarlo import Distributions

    params = inspect.signature(Distributions.from_db).parameters
    native = "until_ts" in params
    plain = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    plain.row_factory = sqlite3.Row
    view = connect_as_of(path, cutoff)
    try:
        with mock.patch("time.time", return_value=float(cutoff)):
            dists = Distributions.from_db(plain, until_ts=float(cutoff)) if native else Distributions.from_db(view)
            records = stored_arrivals(view, cutoff - WINDOW_DAYS * 86400)
            gaps = clean_gaps(records)
    finally:
        plain.close()
        view.close()
    today = service_slot(cutoff)[0]
    per_day = Counter(d for d in (service_slot(g["arrived_at"])[0] for g in gaps) if d < today)
    snapshot = {"built_at": float(cutoff), "window_days": WINDOW_DAYS, "cells": gap_sums(gaps), "hops": hop_times(records)}
    return Fit(cutoff, dists, snapshot, sum(1 for n in per_day.values() if n >= TRAINING_DAY_GAPS),
               "; ".join(dists.notes) + (" [from_db(until_ts)]" if native else " [from_db on as-of views]"))


def cutoff_for(ts: float, refit_hours: float) -> float:
    """The latest refit time at or before ts: 04:00 of its service day plus a multiple of refit_hours."""
    day, _ = service_slot(ts)
    start = datetime.combine(day, datetime.min.time()).replace(hour=SERVICE_DAY_START_H).timestamp()
    step = refit_hours * 3600
    return start + math.floor((ts - start) / step) * step


@contextmanager
def measured_snapshot(snapshot: dict):
    """Plan with these measured Metro headways instead of the ones routing.measured would load."""
    from madridsim.routing import measured

    with mock.patch.object(measured, "current", lambda: snapshot):
        yield


def transit_only(dists):
    """The same model without walking spread (planner speed, fixed entry and interchange times): what the
    replay can observe."""
    from madridsim.routing import transfers

    return replace(dists, walk_speed_mean=transfers.WALK_SPEED_MS, walk_speed_sd=0.0, fixed_sd=0.0)


# ---------- what happened ----------

def _sorted_unique(values) -> np.ndarray:
    return np.unique(np.asarray(values, dtype=float))


def _has_gap(times: np.ndarray, t0: float, t1: float, max_gap: float) -> bool:
    i, j = np.searchsorted(times, t0, "left"), np.searchsorted(times, t1, "right")
    edges = np.concatenate(([t0], times[i:j], [t1]))
    return bool((np.diff(edges) > max_gap).any())


class Observed:
    """Logged vehicle movements over the backtest window, indexed for the replay.

    metro: (trains route id, station index) -> sorted arrival times; line_rows: GTFS line -> times the line's
    boards changed (metro_boards rows); polls: source -> successful poll times; renfe: trip_id -> sorted
    [(scheduled, delay, stop_id)]; emt: (stop, line) -> sorted [(arrived_at, bus_id)]."""

    def __init__(self, routes: dict | None = None):
        if routes is None:
            from madridsim.trains import load_routes

            routes = load_routes()
        self.routes = routes
        self.metro: dict[tuple, np.ndarray] = {}
        self.line_rows: dict[str, np.ndarray] = {}
        self.polls: dict[str, np.ndarray] = {}
        self.renfe: dict[str, list] = {}
        self.renfe_cancelled: dict[str, list[float]] = {}  # trip_id -> sorted feed times it was reported CANCELED
        self.emt: dict[tuple, list] = {}
        self.emt_stops: set[str] = set()
        self.emt_seen: dict[str, list[float]] = {}  # stop -> sorted times a bus was listed there
        self.emt_failed: dict[str, list[float]] = {}
        self._board_cache: dict[tuple, np.ndarray] = {}

    @classmethod
    def load(cls, conn, start: float, end: float, routes: dict | None = None, renfe_trip_ids=None,
             renfe_raw: Path | None = None) -> "Observed":
        """renfe_raw: a folder of archived Renfe trip updates (data/raw/renfe_trip_updates) to read cancellations
        from, for databases logged before renfe_trip_updates had trip_relationship."""
        from madridsim.analysis import bus_gaps
        from madridsim.analysis.delays import stored_delays
        from madridsim.gtfs.network import gtfs_line, normalize
        from madridsim.trains import _route_for_board

        obs = cls(routes)
        by_line = defaultdict(list)
        for r in obs.routes.values():
            by_line[r.line].append(r)
        place, metro = {}, defaultdict(list)
        for line, name, dest, platform, at in conn.execute(
                "SELECT line, station_name, destination, platform, arrived_at FROM metro_arrivals WHERE arrived_at>=? AND arrived_at<?",
                (start, end)):
            key = (line, name, dest, platform)
            if key not in place:  # on the loops the platform is the direction (trains.LOOP_PLATFORM_ROUTES)
                route, i = _route_for_board(by_line, gtfs_line(line), normalize(name), normalize(dest or ""), platform)
                place[key] = (route.id, i) if route is not None else None
            if place[key]:
                metro[place[key]].append(at)
        obs.metro = {k: _sorted_unique(v) for k, v in metro.items()}
        rows = defaultdict(list)
        for line, at in conn.execute("SELECT line, polled_at FROM metro_boards WHERE polled_at>=? AND polled_at<?", (start, end)):
            rows[gtfs_line(line)].append(at)
        obs.line_rows = {k: _sorted_unique(v) for k, v in rows.items()}
        for source in ("metro", "renfe_trip_updates", "emt"):
            obs.polls[source] = _sorted_unique([r[0] for r in conn.execute(
                "SELECT polled_at FROM polls WHERE source=? AND ok=1 AND polled_at>=? AND polled_at<?", (source, start, end))])
        renfe = defaultdict(list)
        for r in stored_delays(conn, start, renfe_trip_ids):
            if r["scheduled"] < end:
                renfe[r["trip_id"]].append((r["scheduled"], r["delay_s"], r["stop_id"]))
        obs.renfe = {k: sorted(v) for k, v in renfe.items()}
        cancelled = defaultdict(list)
        if "trip_relationship" in {r[1] for r in conn.execute("PRAGMA table_info(renfe_trip_updates)")}:
            for trip_id, ts in conn.execute("SELECT trip_id, feed_ts FROM renfe_trip_updates WHERE trip_relationship='CANCELED' "
                                            "AND feed_ts>=? AND feed_ts<?", (start - CANCEL_LOOKBACK_S, end)):
                cancelled[trip_id].append(ts)
        if renfe_raw:
            for trip_id, ts in cancellations_from_raw(Path(renfe_raw), start - CANCEL_LOOKBACK_S, end, renfe_trip_ids):
                cancelled[trip_id].append(ts)
        obs.renfe_cancelled = {k: sorted(set(v)) for k, v in cancelled.items()}
        visits = bus_gaps.find_visits(sorted(conn.execute(
            "SELECT stop_id, line, destination, bus_id, polled_at, estimate_s FROM emt_arrivals "
            "WHERE polled_at>=? AND polled_at<? AND bus_id IS NOT NULL", (start, end)),
            key=lambda r: (r[0], r[1] or "", r[3], r[4])))
        failed = defaultdict(list)
        import re

        for polled_at, error in conn.execute("SELECT polled_at, error FROM polls WHERE source='emt' AND ok=0 "
                                             "AND polled_at>=? AND polled_at<? ORDER BY polled_at", (start, end)):
            m = re.match(r"stop (\S+?):", error or "")
            if m:
                failed[m.group(1)].append(polled_at)
        obs.emt_failed = dict(failed)
        rounds = None
        if EMT_POLL_ROUNDS:
            stop_polls = defaultdict(list)
            for stop_id, polled_at in conn.execute("SELECT DISTINCT stop_id, polled_at FROM emt_arrivals "
                                                   "WHERE polled_at>=? AND polled_at<? ORDER BY polled_at", (start, end)):
                stop_polls[stop_id].append(polled_at)
            rounds = bus_gaps.next_polls(stop_polls, visits)
        arrivals, _ = bus_gaps.classify(visits, list(obs.polls["emt"]), obs.emt_failed, end, rounds)
        emt = defaultdict(list)
        for a in arrivals:
            emt[(a["stop_id"], a["line"])].append((a["arrived_at"], a["bus_id"]))
        obs.emt = {k: sorted(v) for k, v in emt.items()}
        seen = defaultdict(list)
        for v in visits:
            seen[v.stop_id].append(v.last_seen)
        obs.emt_seen = {k: sorted(v) for k, v in seen.items()}
        obs.emt_stops = set(seen)
        return obs

    # --- Metro ---

    def line_alive(self, line: str, t0: float, t1: float) -> bool:
        """The line's boards kept updating through [t0, t1], and Metro polling didn't stop."""
        rows = self.line_rows.get(line)
        if rows is None or not len(rows):
            return False
        polls = self.polls.get("metro")
        if polls is not None and len(polls) and _has_gap(polls, t0, t1, POLL_GAP_S):
            return False
        return not _has_gap(rows, t0, t1, LINE_STALE_S)

    def arrivals_at(self, route, pos: int) -> np.ndarray:
        n = len(route.stations) - 1
        return self.metro.get((route.id, pos % n if route.circular else pos), np.empty(0))

    def neighbour_times(self, route, i: int, reach: int = FILL_REACH) -> list[np.ndarray]:
        """The trains the stations up to `reach` before and after station i logged, each shifted by the
        scheduled time between it and i, nearest stations first (on a loop, s_0 is also s_n). Not across a
        section break (where trains change, e.g. Line 9 at Puerta de Arganda): a station before i counts if no
        break lies from it to i, a station after i if none lies strictly between them."""
        n = len(route.stations) - 1
        breaks = set(getattr(route, "section_breaks", None) or ())
        out = []
        for d in range(1, reach + 1):
            before, after = i - d, i + d
            if before < 0 and route.circular:
                before, base = before + n, i + n
            else:
                base = i
            if before >= 0 and (route.circular or not breaks.intersection(range(before, i + 1))):
                out.append(self.arrivals_at(route, before) + (_cum(route, base) - _cum(route, before)))
            if (after <= n or route.circular) and (route.circular or not breaks.intersection(range(i + 1, after))):
                out.append(self.arrivals_at(route, after) - (_cum(route, after) - _cum(route, i)))
        return out

    def board_times(self, route, i: int) -> np.ndarray:
        """Trains at station i: its own logged arrivals, with the gaps that look like a missed train filled
        from its neighbours. A gap at least FILL_RATIO times the local median gap takes the trains the stations
        up to FILL_REACH before or after logged inside it (shifted by the scheduled time), when they fall clear
        of both ends. Only gaps are filled, so a hop time that's off can't add trains between ones this platform
        saw. A platform with no board, or one that logged fewer than SPARSE_SHARE of the trains its busiest
        neighbour did (Line 3 at Argüelles towards El Casar logged 7 trains in 70 min on 2026-10-27 while Ventura
        Rodríguez logged 18, and Moncloa has no board at all), starts from that neighbour's trains instead."""
        key = (route.id, i)
        if key in self._board_cache:
            return self._board_cache[key]
        own = _dedupe(self.arrivals_at(route, i), OWN_DEDUPE_S)
        near = self.neighbour_times(route, i)
        busiest = max(near, key=len, default=np.empty(0))  # the nearest of equally busy ones
        extra = np.sort(np.concatenate(near)) if near else np.empty(0)
        if len(own) < 2 or len(own) < SPARSE_SHARE * len(busiest):
            own = _dedupe(np.sort(np.concatenate((own, busiest))), DEDUPE_S)
        if len(own) < 2:
            out = _dedupe(np.sort(np.concatenate((own, extra))), DEDUPE_S)
        else:
            gaps = np.diff(own)
            added = []
            for k, g in enumerate(gaps):
                med = float(np.median(gaps[max(0, k - 5):k + 6]))
                if g < FILL_RATIO * med:
                    continue
                margin = max(DEDUPE_S, FILL_MARGIN * med)
                a, b = own[k], own[k + 1]
                inside = extra[(extra >= a + margin) & (extra <= b - margin)]
                prev = a
                for e in inside:
                    if e - prev >= margin:
                        added.append(e)
                        prev = e
            out = np.sort(np.concatenate((own, added)))
        self._board_cache[key] = out
        return out

    # --- Cercanías ---

    def renfe_actual(self, trip_id: str, stop_id: str, scheduled: float) -> tuple[float | None, str]:
        """(actual time, how) of a trip at a stop scheduled at `scheduled`: "observed" from the stop's own
        delay, "interpolated" between the trip's stops before and after it in time, "nearest" from the only
        one of those, or (None, "unobserved")."""
        recs = self.renfe.get(trip_id)
        if not recs:
            return None, "unobserved"
        same = [r for r in recs if r[2] == stop_id and abs(r[0] - scheduled) <= RT_SAME_STOP_S]
        if same:
            s, d, _ = min(same, key=lambda r: abs(r[0] - scheduled))
            return s + d, "observed"
        before = [r for r in recs if scheduled - RT_NEAREST_S <= r[0] <= scheduled]
        after = [r for r in recs if scheduled < r[0] <= scheduled + RT_NEAREST_S]
        if before and after:  # between two stops it was seen at: interpolate the delay
            (s0, d0, _), (s1, d1, _) = before[-1], after[0]
            return scheduled + d0 + (d1 - d0) * (scheduled - s0) / (s1 - s0), "interpolated"
        if before or after:
            _, d, _ = (before[-1:] or after[:1])[0]
            return scheduled + d, "nearest"
        return None, "unobserved"

    def is_cancelled(self, trip_id: str, scheduled: float) -> bool:
        """Was this trip's visit to a stop at `scheduled` cancelled? Renfe reported the trip CANCELED in the
        CANCEL_LOOKBACK_S before (or half an hour after) that time, and it wasn't seen at this stop or a later one.
        Cancellations are often partial or lifted again (on 2026-10-22..26, 91 of 131 Madrid trips reported
        CANCELED were seen at some stops that day), so a trip seen running from here on ran."""
        seen = self.renfe_cancelled.get(trip_id)
        if not seen:
            return False
        k = bisect.bisect_left(seen, scheduled - CANCEL_LOOKBACK_S)
        if not (k < len(seen) and seen[k] <= scheduled + 1800):
            return False
        return not any(scheduled - 60 <= r[0] <= scheduled + CANCEL_LOOKBACK_S for r in self.renfe.get(trip_id, ()))

    # --- EMT ---

    def emt_polled(self, stop_id: str, t0: float, t1: float) -> bool:
        polls = self.polls.get("emt")
        if polls is None or not len(polls) or _has_gap(polls, t0, t1, EMT_POLL_SPACING_S):
            return False
        blocked = self.emt_failed.get(stop_id, ())
        k = bisect.bisect_left(blocked, t0)
        return not (k < len(blocked) and blocked[k] <= t1)


def _dedupe(times: np.ndarray, within: float) -> np.ndarray:
    out = []
    for t in times:
        if not out or t - out[-1] > within:
            out.append(t)
    return np.asarray(out, dtype=float)


def _cum(route, p: int) -> float:
    """Scheduled time coordinate of position p, positions past the end of a loop continuing on the next lap."""
    if not route.circular:
        return route.cum_s[p]
    n = len(route.stations) - 1
    return route.cum_s[p % n] + (p // n) * route.total_s


def _station_key(stop_id: str) -> str:
    return stop_id[2:].rsplit("|", 1)[0]


def metro_route_for(routes: dict, leg: dict):
    """(trains route, board position, alight position) of a planned Metro ride; positions on a loop's
    second lap run past the end."""
    a, b = _station_key(leg["from_stop"]), _station_key(leg["to_stop"])
    cands = [r for r in routes.values() if r.mode == "metro" and r.line == leg["line"] and a in r.stations and b in r.stations]
    # The leg's direction first: on a loop its platform ("Andén 1" rides section 6-1, model._metro; plans stored
    # before 2026-11-11 say "Loop 6-1"), elsewhere the line's end (`direction`, else the headsign).
    platform = (leg.get("headsign") or "").replace("-", " ").rsplit(" ", 1)[-1]
    cands.sort(key=lambda r: not r.id.endswith(f"-{platform}") if r.circular
               else r.destination != (leg.get("direction") or leg.get("headsign")))
    for r in cands:
        i = r.stations.index(a)
        if r.circular:
            n = len(r.stations) - 1
            j = next(p for p in range(i + 1, i + n + 1) if r.stations[p % n] == b)
            return r, i, j
        if b in r.stations[i + 1:]:
            return r, i, r.stations.index(b, i + 1)
    return None


def replay_metro(leg: dict, t: float, obs: Observed) -> dict:
    found = metro_route_for(obs.routes, leg)
    if not found:
        return {"status": "metro_route_unknown"}
    route, i, j = found
    if route.circular and route.line not in LOOP_DIRECTION_LABELS:
        # A loop's boards are told apart by direction only through trains.LOOP_DIRECTION_LABELS / LOOP_PLATFORM_ROUTES
        # (Lines 6 and 12). Any other loop would fall back to nearest destination, which split Line 6's boards
        # between its two directions about equally before it was labelled, so it isn't replayed.
        return {"status": "metro_loop_direction_unmapped"}
    cands = obs.board_times(route, i)
    k = int(np.searchsorted(cands, t, "left"))
    if not (k > 0 and cands[k - 1] >= t - PRE_EVIDENCE_S):
        return {"status": "metro_no_board_data"}
    if k >= len(cands) or cands[k] - t > MAX_WAIT_S:
        return {"status": "metro_no_train_logged"}
    board = float(cands[k])
    prev = last_match = board
    matched = i
    for p in range(i + 1, j + 1):
        exp = prev + _cum(route, p) - _cum(route, p - 1)
        tol = TRACK_TOL_S + TRACK_TOL_FRAC * (exp - last_match)
        arr = obs.arrivals_at(route, p)
        q = int(np.searchsorted(arr, exp))
        near = [float(arr[m]) for m in (q - 1, q) if 0 <= m < len(arr) and abs(arr[m] - exp) <= tol and arr[m] > prev]
        if near:
            prev = last_match = min(near, key=lambda x: abs(x - exp))
            matched = p
        else:
            prev = exp
    span = _cum(route, j) - _cum(route, i)
    if not obs.line_alive(route.line, t - 300, prev):
        return {"status": "metro_feed_dropout"}
    return {"status": "ok", "board": board, "alight": prev, "wait": board - t, "ride": prev - board,
            "observed": round((_cum(route, matched) - _cum(route, i)) / span, 3) if span else 1.0}


def timetable_candidates(model, leg: dict, midnight_ts: float, ready: float) -> list[tuple[str, str, float, str, float]]:
    """Scheduled trains from the boarding to the alighting stop around `ready`, any line (as the planner lists
    them): (trip_id, board GTFS stop, scheduled departure, alight GTFS stop, scheduled arrival)."""
    from madridsim.routing.model import FreqRoute

    board, alight = leg["from_stop"], leg["to_stop"]
    alight_pos = {ri: pos for ri, pos in model.routes_by_stop.get(alight, ())}
    out = []
    for ri, pos in model.routes_by_stop.get(board, ()):
        route = model.routes[ri]
        j = alight_pos.get(ri, -1)
        if isinstance(route, FreqRoute) or j <= pos:
            continue
        for trip_id, arr, dep in route.trips:
            d = midnight_ts + dep[pos]
            if ready - 3600 <= d <= ready + 3 * 3600:
                out.append((trip_id, board.split(":", 1)[1], d, alight.split(":", 1)[1], midnight_ts + arr[j]))
    return sorted(set(out), key=lambda c: c[2])


def replay_timetable(cands: list[tuple], t: float, obs: Observed, unobserved: str = "exclude") -> dict:
    """First train actually leaving at or after t. A scheduled train never seen in the Renfe feed may have run (on
    time, unlogged) or been cancelled: unobserved="exclude" leaves the case out when it would be the one taken,
    "cancelled" assumes it didn't run (a sensitivity check: the feed has no cancellation flag we log)."""
    best, cancelled = None, []
    for trip_id, b_stop, dep, a_stop, arr in cands:
        actual, how = obs.renfe_actual(trip_id, b_stop, dep)
        if obs.is_cancelled(trip_id, dep):  # known: Renfe reported it cancelled
            cancelled.append(dep)
            continue
        if actual is None and unobserved == "cancelled":
            continue
        at = dep if actual is None else actual
        if at >= t and (best is None or at < best[0]):
            best = (at, how, trip_id, a_stop, arr, dep)
    if best is None:
        return {"status": "cercanias_no_train"}
    at, how, trip_id, a_stop, arr, dep = best
    skipped = sum(1 for d in cancelled if t - 3600 <= d <= dep)  # cancelled trains you might otherwise have taken
    if how == "unobserved":
        return {"status": "cercanias_trip_unobserved"}
    polls = obs.polls.get("renfe_trip_updates")
    if polls is not None and len(polls) and _has_gap(polls, t - 600, at, POLL_GAP_S):
        return {"status": "cercanias_feed_dropout"}
    alight, how_a = obs.renfe_actual(trip_id, a_stop, arr)
    if alight is None:
        alight, how_a = at + (arr - dep), "scheduled_ride"
    return {"status": "ok", "board": at, "alight": max(alight, at), "wait": at - t, "ride": max(alight, at) - at,
            "trip_id": trip_id, "delay_board": at - dep, "delay_alight": alight - arr,
            "observed": 1.0 if how_a != "scheduled_ride" else 0.0, "how": f"{how}/{how_a}", "cancelled_skipped": skipped}


def replay_emt(leg: dict, t: float, obs: Observed) -> dict:
    stop, line = leg["from_stop"].split(":", 1)[1], leg["line"]
    if stop not in obs.emt_stops:
        return {"status": "emt_stop_not_sampled"}
    seen = obs.emt_seen.get(stop, [])
    k = bisect.bisect_left(seen, t)
    if not (k > 0 and seen[k - 1] >= t - PRE_EVIDENCE_S):  # the stop wasn't being polled then
        return {"status": "emt_stop_not_polled_then"}
    arrs = obs.emt.get((stop, line), [])
    k = bisect.bisect_left(arrs, (t, ""))
    if k >= len(arrs) or arrs[k][0] - t > MAX_WAIT_S:
        return {"status": "emt_no_bus_logged"}
    board, bus = arrs[k]
    if not obs.emt_polled(stop, t - 300, board):
        return {"status": "emt_feed_dropout"}
    planned = leg.get("ride_seconds") or (leg["arrive"] - leg["depart"])
    alight_stop = leg["to_stop"].split(":", 1)[1]
    alight, observed = board + planned, 0.0
    if alight_stop in obs.emt_stops:
        later = [a for a, b in obs.emt.get((alight_stop, line), []) if b == bus and board < a <= board + 3 * planned + 900]
        if later:
            alight, observed = later[0], 1.0
    return {"status": "ok", "board": board, "alight": alight, "wait": board - t, "ride": alight - board, "observed": observed}


def replay(legs: list[dict], depart_ts: float, obs: Observed, model=None, midnight_ts: float | None = None,
           unobserved: str = "exclude") -> dict:
    """What would have happened following the itinerary: {"status": "ok", "arrive", "minutes", "legs": [...]},
    or the first reason it can't be replayed."""
    t = float(depart_ts)
    out = []
    for leg in legs:
        if leg["type"] == "walk":
            t += float(leg["arrive"] - leg["depart"])
            continue
        if leg["type"] == "transfer":
            t += float(leg["seconds"])
            continue
        mode = leg["mode"]
        if mode == "metro":
            r = replay_metro(leg, t, obs)
        elif mode == "cercanias":
            r = replay_timetable(timetable_candidates(model, leg, midnight_ts, t), t, obs, unobserved)
        elif mode == "emt":
            r = replay_emt(leg, t, obs)
        else:
            r = {"status": f"unobservable_mode_{mode}"}
        if r["status"] != "ok":
            return {"status": r["status"]}
        planned_ride = leg.get("ride_seconds") or float(leg["arrive"] - leg["depart"])
        out.append({"mode": mode, "line": leg["line"], "from": leg["from"], "to": leg["to"], "planned_depart": leg.get("depart"),
                    "headway": leg.get("headway"), "planned_wait": leg.get("wait"), "planned_ride": round(float(planned_ride), 1),
                    **{k: (round(float(v), 1) if isinstance(v, (float, np.floating)) else v) for k, v in r.items() if k != "status"}})
        t = float(r["alight"])
    return {"status": "ok", "arrive": t, "minutes": (t - depart_ts) / 60, "legs": out}


# ---------- cases ----------

@dataclass
class Case:
    id: int
    stratum: str
    o: tuple[float, float]
    d: tuple[float, float]
    depart: float


def _metres(a, b) -> float:
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


def sample_cases(model, n: int, seed: int, days: list[date], emt_stops: set[str]) -> list[Case]:
    """n cases: station-to-station Metro pairs, Cercanías station pairs, and from a sampled EMT stop to a stop
    5-15 stops down one of its lines; departures uniform over the days' CASE_HOURS."""
    rng = random.Random(seed)
    metro, seen = [], set()
    for s in model.stops.values():
        if s.mode == "metro" and s.station_key not in seen:
            seen.add(s.station_key)
            metro.append((s.lat, s.lon))
    sol = (40.4169, -3.7035)
    cerc = sorted({(s.lat, s.lon) for s in model.stops.values() if s.mode == "cercanias" and _metres((s.lat, s.lon), sol) < 20_000})
    emt_pairs = []
    for r in model.routes:
        if r.mode != "emt":
            continue
        for pos, sid in enumerate(r.stops):
            if sid[2:] in emt_stops and sid in model.stops:
                for k in range(pos + 5, min(pos + 16, len(r.stops))):
                    if r.stops[k] in model.stops:
                        a, b = model.stops[sid], model.stops[r.stops[k]]
                        emt_pairs.append(((a.lat, a.lon), (b.lat, b.lon)))
    emt_pairs.sort()
    metro.sort()
    cases = []
    names, weights = zip(*STRATA)
    while len(cases) < n:
        stratum = rng.choices(names, weights)[0]
        if stratum == "metro" or (stratum == "emt" and not emt_pairs):
            o, d = rng.sample(metro, 2)
            if _metres(o, d) < 1500:
                continue
            stratum = "metro"
        elif stratum == "cercanias":
            o, d = rng.sample(cerc, 2)
            if _metres(o, d) < 3000:
                continue
        else:
            o, d = rng.choice(emt_pairs)
        day = rng.choice(days)
        hour = rng.uniform(*CASE_HOURS)
        dep = datetime.combine(day, datetime.min.time()) + timedelta(seconds=round(hour * 3600))
        cases.append(Case(len(cases), stratum, o, d, dep.timestamp()))
    return cases


MODE_ORDER = ("metro", "cercanias", "emt", "metro_ligero")


def mode_mix(legs: list[dict]) -> str:
    modes = {l["mode"] for l in legs if l["type"] == "ride"}
    return "+".join(sorted(modes, key=lambda m: (MODE_ORDER.index(m) if m in MODE_ORDER else 9, m))) or "walk"


def hour_band(ts: float) -> str:
    _, hour = service_slot(ts)
    return next((label for lo, hi, label in BANDS if lo <= hour < hi), "Off-peak/other")


# ---------- metrics ----------

def reliability_table(pairs: list[tuple[float, int]], bins: int = 10) -> list[dict]:
    """Predicted P(on time) binned, against the observed on-time frequency."""
    rows = []
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [(p, o) for p, o in pairs if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if sel:
            rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(sel), "predicted": round(fmean(p for p, _ in sel), 3),
                         "observed": round(fmean(o for _, o in sel), 3)})
    return rows


def brier(pairs) -> float | None:
    return round(fmean((p - o) ** 2 for p, o in pairs), 4) if pairs else None


def pit_histogram(pits: list[float], bins: int = 10) -> list[float]:
    """Share of actual arrivals in each tenth of their predicted distribution (flat = calibrated)."""
    counts, _ = np.histogram(np.clip(pits, 0, 1 - 1e-9), bins=bins, range=(0, 1))
    return [round(float(c) / max(1, len(pits)), 3) for c in counts]


def summarize(results: list[dict], variant: str) -> dict:
    """Metrics for one prediction variant ("transit" or "model") over replayed cases."""
    if not results:
        return {"cases": 0}
    pairs = [(d["p"], d["on_time"]) for r in results for d in r["pred"][variant]["deadlines"]]
    planned = [(1.0 if r["planned_arrive"] <= d["deadline"] else 0.0, d["on_time"])
               for r in results for d in r["pred"][variant]["deadlines"]]
    err = [r["actual_minutes"] - r["pred"][variant]["p50"] for r in results]
    inside = [r["pred"][variant]["p10"] <= r["actual_minutes"] <= r["pred"][variant]["p90"] for r in results]
    below = [r["actual_minutes"] < r["pred"][variant]["p10"] for r in results]
    above = [r["actual_minutes"] > r["pred"][variant]["p90"] for r in results]
    pits = [r["pred"][variant]["pit"] for r in results]
    return {
        "cases": len(results), "deadline_pairs": len(pairs),
        "brier": brier(pairs), "brier_planned_time": brier(planned),
        "coverage_p10_p90": round(fmean(inside), 3), "below_p10": round(fmean(below), 3), "above_p90": round(fmean(above), 3),
        "p50_bias_min": {"mean": round(fmean(err), 2), "median": round(median(err), 2)},
        "mean_abs_err_p50_min": round(fmean(abs(e) for e in err), 2),
        "pit_histogram": pit_histogram(pits),
        "reliability": reliability_table(pairs),
    }


def breakdowns(results: list[dict], variant: str) -> dict:
    keys = {"mode_mix": lambda r: r["mode_mix"], "day_type": lambda r: r["day_type"], "hour_band": lambda r: r["hour_band"],
            "training_days": lambda r: str(min(r["training_days"], 4)) + ("+" if r["training_days"] >= 4 else "")}
    out = {}
    for name, key in keys.items():
        groups = defaultdict(list)
        for r in results:
            groups[key(r)].append(r)
        out[name] = {g: {k: v for k, v in summarize(rs, variant).items() if k not in ("reliability",)}
                     for g, rs in sorted(groups.items())}
    return out


def leg_diagnostics(results: list[dict]) -> dict:
    """Per mode: actual vs planned waits and rides of the replayed legs."""
    by_mode = defaultdict(list)
    for r in results:
        for l in r["replay"]["legs"]:
            by_mode[l["mode"]].append(l)
    out = {}
    for mode, legs in by_mode.items():
        d = {"legs": len(legs),
             "wait_actual_mean_s": round(fmean(l["wait"] for l in legs), 1),
             "wait_planned_mean_s": round(fmean(l["planned_wait"] or 0 for l in legs), 1),
             "ride_actual_over_planned_median": round(median(l["ride"] / l["planned_ride"] for l in legs if l["planned_ride"]), 3),
             "ride_observed_mean": round(fmean(l.get("observed", 0) for l in legs), 3)}
        if mode == "metro":
            d["wait_over_headway_mean"] = round(fmean(l["wait"] / l["headway"] for l in legs if l.get("headway")), 3)
        if mode == "cercanias":
            d["delay_board_mean_s"] = round(fmean(l["delay_board"] for l in legs), 1)
            d["delay_board_share_ge_60s"] = round(fmean(l["delay_board"] >= 60 for l in legs), 3)
            # a late train scheduled before you were on the platform: the simulation only lists trains
            # scheduled from a minute before you're ready, so it can't catch these
            d["boarded_train_scheduled_before_ready_share"] = round(fmean(l["delay_board"] > l["wait"] + 60 for l in legs), 3)
            d["cancelled_trains_skipped"] = sum(l.get("cancelled_skipped", 0) for l in legs)
        out[mode] = d
    return out


# ---------- running it ----------

def _pred(legs, depart, dists, runs, deadlines, actual_arrive, seed) -> dict:
    from madridsim.routing.montecarlo import simulate

    base = simulate(legs, depart, dists, runs=runs, seed=seed)
    ds = []
    for dl, on in deadlines:
        p = simulate(legs, depart, dists, runs=runs, arrive_by=dl, seed=seed)["on_time"]
        ds.append({"deadline": dl, "p": p, "on_time": on})
    pit = simulate(legs, depart, dists, runs=runs, arrive_by=actual_arrive, seed=seed)["on_time"]
    return {"p10": base["p10"], "p50": base["p50"], "p90": base["p90"], "pit": pit, "deadlines": ds}


PLANNED_LEG_KEYS = ("type", "kind", "mode", "line", "from", "to", "from_stop", "to_stop", "metres", "seconds", "entry_s",
                    "ready", "depart", "arrive", "wait", "headway", "ride_seconds")


def _leg_means(legs, depart, dists, runs, seed) -> list[float]:
    """Each leg's share of the simulated mean journey time (minutes): the mean of the journey cut after it, less
    the mean cut before it (means add up)."""
    from madridsim.routing.montecarlo import simulate

    out, prev = [], 0.0
    for k in range(1, len(legs) + 1):
        m = float(simulate(legs[:k], depart, dists, runs=runs, seed=seed)["mean"])
        out.append(round(m - prev, 2))
        prev = m
    return out


def run_case(case: Case, fit: Fit, obs: Observed, runs: int, sim_seed: int = 7, unobserved: str = "exclude") -> dict:
    from madridsim.routing.measured import adjust
    from madridsim.routing.model import get_model
    from madridsim.routing.planner import plan, service_time

    rec = {"id": case.id, "stratum": case.stratum, "o": case.o, "d": case.d, "depart": case.depart,
           "depart_local": datetime.fromtimestamp(case.depart).strftime("%Y-%m-%d %H:%M"),
           "day_type": day_type(service_slot(case.depart)[0]), "hour_band": hour_band(case.depart),
           "training_days": fit.training_days, "cutoff": fit.cutoff}
    with measured_snapshot(fit.snapshot):
        res = plan(*case.o, *case.d, case.depart, runs=runs, dists=fit.dists, use_live=False)
        midnight, _ = service_time(case.depart)
        model = adjust(get_model(midnight.date()), fit.snapshot)
    its = [it for it in res["itineraries"] if it.get("vehicles")]
    if not its:
        return {**rec, "status": "no_transit_plan"}
    it = its[0]
    legs = it["legs"]
    rec.update(summary=it["summary"], mode_mix=mode_mix(legs), planned_minutes=it["planned"]["minutes"],
               planned_arrive=float(it["planned"]["arrive"]))
    rec["planned_legs"] = [{k: (float(v) if isinstance(v, (np.floating, np.integer)) else v) for k, v in l.items() if k in PLANNED_LEG_KEYS}
                           for l in legs]
    rp = replay(legs, case.depart, obs, model, midnight.timestamp(), unobserved)
    if rp["status"] != "ok":
        return {**rec, "status": rp["status"]}
    rec["replay"] = rp
    rec["actual_minutes"] = round(rp["minutes"], 2)
    rec["status"] = "ok"
    rec["emt_ride_planned"] = any(l["mode"] == "emt" and l["observed"] < 1 for l in rp["legs"])
    rec["rides_observed"] = round(min(l["observed"] for l in rp["legs"]), 3)
    deadlines = [(rec["planned_arrive"] + m * 60, int(rp["arrive"] <= rec["planned_arrive"] + m * 60)) for m in DEADLINE_OFFSETS_MIN]
    rec["pred"] = {"model": _pred(legs, case.depart, fit.dists, runs, deadlines, rp["arrive"], sim_seed),
                   "transit": _pred(legs, case.depart, transit_only(fit.dists), runs, deadlines, rp["arrive"], sim_seed)}
    rec["pred"]["transit"]["leg_mean_min"] = _leg_means(legs, case.depart, transit_only(fit.dists), runs, sim_seed)
    return rec


CODE_MODULES = ("routing.montecarlo", "routing.planner", "routing.model", "routing.measured", "routing.transfers",
                "analysis.headways", "analysis.delays", "analysis.backtest")


def code_fingerprint() -> dict:
    """Which code produced a report (the repo has no commits): file, sha1 and mtime of the modules that matter."""
    import hashlib
    import importlib

    out = {}
    for name in CODE_MODULES:
        path = Path(importlib.import_module(f"madridsim.{name}").__file__)
        out[name] = {"file": str(path), "sha1": hashlib.sha1(path.read_bytes()).hexdigest()[:12],
                     "mtime": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")}
    return out


def data_span(conn) -> tuple[float, float]:
    lo, hi = conn.execute("SELECT MIN(polled_at), MAX(polled_at) FROM polls WHERE source='metro' AND ok=1").fetchone()
    return float(lo), float(hi)


def run_backtest(db_path, start: date | None = None, end: date | None = None, n: int = 300, seed: int = 1,
                 runs: int = 1000, refit_hours: float = 6, progress=print, unobserved_trains: str = "exclude",
                 only_ids: set | None = None, renfe_raw: Path | None = None) -> dict:
    """only_ids: replay just these case ids of the seeded sample (for a quick look at a subset)."""
    from madridsim.analysis.delays import madrid_trip_ids
    from madridsim.routing.model import get_model

    t_start = time.time()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    lo, hi = data_span(conn)
    first_day = service_slot(lo)[0]
    if datetime.fromtimestamp(lo) > datetime.combine(first_day, datetime.min.time()) + timedelta(hours=CASE_HOURS[1]):
        first_day += timedelta(days=1)  # logging began after that day's sampled hours
    last_day = service_slot(hi - REPLAY_HORIZON_S)[0]
    start = max(start or first_day, first_day)
    end = min(end or last_day, last_day)
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    if not days:
        raise ValueError("no logged days in that range")
    progress(f"loading observed data {datetime.fromtimestamp(lo):%Y-%m-%d %H:%M} .. {datetime.fromtimestamp(hi):%Y-%m-%d %H:%M}")
    obs = Observed.load(conn, lo - 3600, hi, renfe_trip_ids=madrid_trip_ids(), renfe_raw=renfe_raw)
    progress(f"Renfe cancellations: {len(obs.renfe_cancelled)} Madrid trips reported CANCELED"
             + ("" if obs.renfe_cancelled else " (none: the database predates trip_relationship; see --renfe-raw)"))
    conn.close()
    model0 = get_model(days[0])
    cases = sample_cases(model0, n, seed, days, obs.emt_stops)
    skipped = Counter()
    kept = []
    for c in cases:
        day, hour = service_slot(c.depart)
        if c.depart < lo + 1800 or c.depart > hi - REPLAY_HORIZON_S:
            skipped["outside_logged_span"] += 1
        elif only_ids is None or c.id in only_ids:
            kept.append(c)
    fits: dict[float, Fit] = {}
    results = []
    for k, c in enumerate(sorted(kept, key=lambda c: c.depart)):
        cut = cutoff_for(c.depart, refit_hours)
        if cut not in fits:
            fits[cut] = fit_as_of(db_path, cut)
            progress(f"fit as of {datetime.fromtimestamp(cut):%Y-%m-%d %H:%M}: {fits[cut].training_days} training days")
        try:
            results.append(run_case(c, fits[cut], obs, runs, unobserved=unobserved_trains))
        except Exception as e:  # noqa: BLE001 - one bad case shouldn't stop the run; it's counted
            results.append({"id": c.id, "stratum": c.stratum, "status": f"error: {type(e).__name__}: {e}"[:200]})
        if (k + 1) % 25 == 0:
            progress(f"  {k + 1}/{len(kept)} cases, {sum(r['status'] == 'ok' for r in results)} replayed")
    ok = [r for r in results if r["status"] == "ok"]
    headline = [r for r in ok if not r["emt_ride_planned"]]
    status = Counter(r["status"] for r in results) + skipped
    report = {
        "config": {"db": str(db_path), "start": start.isoformat(), "end": end.isoformat(), "n": n, "seed": seed, "runs": runs,
                   "refit_hours": refit_hours, "window_days": WINDOW_DAYS, "unobserved_trains": unobserved_trains,
                   "renfe_raw": str(renfe_raw) if renfe_raw else None, "deadline_offsets_min": list(DEADLINE_OFFSETS_MIN),
                   "strata": dict(STRATA), "case_hours": list(CASE_HOURS)},
        "code": code_fingerprint(),
        "data_span": [datetime.fromtimestamp(lo).isoformat(timespec="minutes"), datetime.fromtimestamp(hi).isoformat(timespec="minutes")],
        "status": dict(status.most_common()),
        "cases_by_mode_mix": dict(Counter(r["mode_mix"] for r in headline).most_common()),
        "fits": [{"cutoff": datetime.fromtimestamp(f.cutoff).isoformat(timespec="minutes"), "training_days": f.training_days,
                  "note": f.note} for f in fits.values()],
        "headline": {v: summarize(headline, v) for v in ("transit", "model")},
        "headline_rides_fully_observed": {v: summarize([r for r in headline if r["rides_observed"] >= 0.999], v) for v in ("transit", "model")},
        "emt_ride_planned": {v: summarize([r for r in ok if r["emt_ride_planned"]], v) for v in ("transit", "model")},
        "breakdowns": {v: breakdowns(headline, v) for v in ("transit", "model")},
        "legs": leg_diagnostics(headline),
        "elapsed_s": round(time.time() - t_start),
        "cases": results,
    }
    return report


def _default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def text_report(rep: dict) -> str:
    L = []
    c = rep["config"]
    L.append(f"Backtest {c['start']} .. {c['end']}  n={c['n']} seed={c['seed']} runs={c['runs']} refit={c['refit_hours']}h "
             f"(data {rep['data_span'][0]} .. {rep['data_span'][1]}, {rep['elapsed_s']} s)")
    L.append("Code: " + ", ".join(f"{k.split('.')[-1]} {v['sha1']} ({v['mtime'][5:16]})" for k, v in rep.get("code", {}).items()))
    L.append("Cases by outcome: " + ", ".join(f"{k} {v}" for k, v in rep["status"].items()))
    L.append("Replayed (headline) by mode mix: " + ", ".join(f"{k} {v}" for k, v in rep["cases_by_mode_mix"].items()))
    for v, label in (("transit", "TRANSIT-ONLY prediction (walking spread removed: like-for-like with the replay)"),
                     ("model", "MODEL as served (with walking spread)")):
        h = rep["headline"][v]
        if not h.get("cases"):
            continue
        L.append("")
        L.append(label)
        L.append(f"  Brier {h['brier']}  (planned-time yes/no forecast: {h['brier_planned_time']})  over {h['deadline_pairs']} case x deadline pairs")
        L.append(f"  p10-p90 coverage {h['coverage_p10_p90']:.0%} (target 80%): below p10 {h['below_p10']:.0%}, above p90 {h['above_p90']:.0%}")
        L.append(f"  p50 bias (actual - p50): mean {h['p50_bias_min']['mean']:+.1f} min, median {h['p50_bias_min']['median']:+.1f} min; "
                 f"MAE {h['mean_abs_err_p50_min']} min")
        L.append("  PIT deciles (flat = 0.10 each): " + " ".join(f"{x:.2f}" for x in h["pit_histogram"]))
        L.append("  Reliability  P(on time) bin   n     predicted  observed")
        for row in h["reliability"]:
            L.append(f"               {row['bin']:<12} {row['n']:>5}   {row['predicted']:>7.2f}   {row['observed']:>7.2f}")
        f = rep["headline_rides_fully_observed"][v]
        if f.get("cases"):
            L.append(f"  Rides fully observed only ({f['cases']} cases): Brier {f['brier']}, coverage {f['coverage_p10_p90']:.0%}, "
                     f"p50 bias {f['p50_bias_min']['mean']:+.1f} min")
        L.append("  By group                          cases  Brier  cover  <p10  >p90  bias  PIT lo/hi decile")
        for name, groups in rep["breakdowns"][v].items():
            for g, s in groups.items():
                L.append(f"    {name + '=' + g:<32} {s['cases']:>5}  {s['brier']:.3f}  {s['coverage_p10_p90']:>4.0%}  {s['below_p10']:>4.0%}  "
                         f"{s['above_p90']:>4.0%}  {s['p50_bias_min']['mean']:+5.1f}  {s['pit_histogram'][0]:.2f}/{s['pit_histogram'][-1]:.2f}")
    worst = []
    for name, groups in rep["breakdowns"]["transit"].items():
        for g, st in groups.items():
            if st["cases"] >= 20:
                worst.append((abs(st["coverage_p10_p90"] - 0.8), f"{name}={g}: coverage {st['coverage_p10_p90']:.0%} "
                              f"(<p10 {st['below_p10']:.0%}, >p90 {st['above_p90']:.0%}), bias {st['p50_bias_min']['mean']:+.1f} min, n {st['cases']}"))
    rel = [(abs(r["observed"] - r["predicted"]) * math.sqrt(r["n"]), f"P(on time) {r['bin']}: predicted {r['predicted']:.2f}, "
            f"observed {r['observed']:.2f} (n {r['n']})") for r in rep["headline"]["transit"].get("reliability", [])]
    if worst or rel:
        L.append("")
        L.append("Biggest miscalibrations (transit-only): " + "; ".join(t for _, t in sorted(rel, reverse=True)[:3]))
        L.append("  groups furthest from 80% coverage (n >= 20): " + "; ".join(t for _, t in sorted(worst, reverse=True)[:4]))
    e = rep["emt_ride_planned"]["transit"]
    if e.get("cases"):
        L.append("")
        L.append(f"EMT cases with the bus ride at its planned time (alighting stop not sampled), not in the headline: {e['cases']} cases, "
                 f"Brier {e['brier']}, coverage {e['coverage_p10_p90']:.0%}, p50 bias {e['p50_bias_min']['mean']:+.1f} min")
    L.append("")
    L.append("Replayed legs (headline cases):")
    for mode, d in rep["legs"].items():
        L.append(f"  {mode}: " + ", ".join(f"{k} {v}" for k, v in d.items()))
    L.append("")
    L.append("Fits: " + "; ".join(f"{f['cutoff']} ({f['training_days']} d)" for f in rep["fits"]))
    return "\n".join(L)


def write_report(rep: dict, out_dir) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    c = rep["config"]
    stem = f"backtest_{c['start']}_{c['end']}_n{c['n']}_s{c['seed']}"
    jp, tp = out / f"{stem}.json", out / f"{stem}.txt"
    jp.write_text(json.dumps(rep, indent=1, default=_default))
    tp.write_text(text_report(rep) + "\n")
    return jp, tp
