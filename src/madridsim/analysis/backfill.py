"""Scorecard backfill: a trip's predictions scored on the logged history as soon as it's added.

The scorecard (analysis/scorecard.py) is passive: it checks the plans the API served, about 3 hours after each trip,
so a new trip had nothing to show for a day or more. Backfill answers straight away from the logs. For each past day
the trip runs (its weekdays, Madrid holidays skipped as for tracked trips; up to HISTORY_DAYS back, as far as the
logger has data) it plans the trip as the API would have that day and replays the plan on what ran.

As of that day, no leakage (as analysis/backtest.py): the Monte Carlo calibration and the measured Metro headways are
fitted only on the data logged before 04:00 of that service day (`backtest.fit_as_of`, one fit per day, shared by every
trip on it); the plan uses no live arrivals (use_live=False, as a tracked trip's daily plan) and no service alerts. It
is stored like a served plan (`scorecard.record`, kind 'backfill', served_at = the trip's time that day) with every
option's outcome (`scorecard.replay_itinerary`), so the scorecard, a trip's history and the commute report read it
like any other plan; the scorecard keeps it apart as "from history".

Days left out, by reason: the logs don't cover the trip (`not_logged`: before the logger started or a logging gap;
`too_recent`: not logged long enough after it yet, picked up by a later run), fewer than MIN_TRAINING_DAYS complete
logged days before it (`too_little_history`: nothing to fit the model on), or the trip was planned for real that day
(`served_that_day`: that plan is scored itself). A day replayed but not checkable (no train logged at that platform,
...) is stored unscorable with the replay's reason, like a served plan.

Where it runs. Fitting as of a past day patches process-wide state (the clock `from_db` reads, the measured headways
the planner uses), so in the API it must never run in a request's process: `Runner` sends each day to a one-worker
process pool (spawned, niced) and stores the results in the API process, the only writer of the scorecard file. The
jobs live in the scorecard database (`backfill_jobs`): a trip added to the scorecard ('added'), a tracked trip
('tracked'), or one of the AUTO_TRIPS trips people plan most, at their usual time ('auto'), so the overall scorecard
fills from history too. A finished job runs again after REQUEUE_S, computing only days not done yet.

Pinned routes. A route you'd take (one of the planner's options, ticked in the Route tab) or one you built ("Edit as
my own route") can be pinned to a tracked trip (`pin_route`, at most MAX_PINS): on each of the trip's days it is timed
like /api/evaluate times it (planner.evaluate, as of that day for a replayed day) at the plan's departure, replayed on
the logs with the same `backtest.replay`, and stored as one more itinerary of that day's plan (scorecard.PIN_RANK + its
id). New days get it as they're computed (`compute_day`), the days stored before it was pinned by the trip's next job
run (`compute_pins`), and the days planned from now on by the API (server._serve_tracked) and scored with the plan.

Run by hand (in this process, for a look or a test):
  python -m madridsim.analysis.backfill --from 40.4347,-3.7191 --to 40.4243,-3.6758 --time 08:30 [--days 12345]
      [--logger data/logger.sqlite] [--store]
"""

import json
import logging
import os
import sqlite3
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import fmean

import numpy as np

from madridsim import config
from madridsim.analysis import commute, scorecard
from madridsim.i18n import tr

HISTORY_DAYS = 28  # how far back a trip is replayed
MIN_TRAINING_DAYS = 1  # complete logged days needed before a day to plan it as of then
COMPLETE_DAY = 0.7  # a day counts as logged with this share of its Metro polls
COVERED = 0.8  # ... and a trip with this share of the polls from an hour before it to TRIP_SPAN_S after
TRIP_SPAN_S = 3 * 3600
SERVED_NEAR_S = 45 * 60  # a real plan of the trip leaving this close to its time that day: no backfill
RUNS = 1000
REFIT_HOURS = 24  # one as-of fit per service day (04:00)
FIT_CACHE = 6
DAY_TIMEOUT_S = 15 * 60
REQUEUE_S = 6 * 3600  # a finished job looks for newly logged days this often
AUTO_TRIPS = 6  # trips people plan most, backfilled for the overall scorecard ...
AUTO_MIN_PLANS = 2  # ... when planned at least this often ...
AUTO_SINCE_DAYS = 30  # ... in this many days
AUTO_ROUND_MIN = 15  # their time: the most common departure, to this many minutes
WEEKDAYS, WEEKEND = "12345", "67"
MAX_PINS = 3  # routes pinned to one trip
MAX_RIDES = 6  # rides in a pinned route
ROUTE_OPTIONS = 5  # the planner's routes listed per trip
PIN_MODES = ("metro", "metro_ligero", "cercanias", "emt")
_log = logging.getLogger("madridsim.scorecard")


# ---------- jobs ----------

def job_key(trip_key: str, mode: str, at_time: str, days: str) -> str:
    return f"{trip_key}|{mode}|{at_time}|{days}"


def _job(r) -> dict:
    j = dict(r)
    j["skipped"] = json.loads(j["skipped"]) if j.get("skipped") else {}
    j["days"] = [int(c) for c in j["days"]]
    j["skip_holidays"] = bool(j["skip_holidays"])
    return j


def enqueue(origin: dict, dest: dict, at_time: str, days, mode: str = "depart", source: str = "added",
            label: str | None = None, skip_holidays: bool = True, path=None, now: float | None = None) -> dict:
    """Queue a trip's backfill (or queue it again). origin/dest: {lat, lon, name}. Returns the job."""
    now = time.time() if now is None else float(now)
    o_lat, o_lon, o_name = commute._point(origin, "from")
    d_lat, d_lon, d_name = commute._point(dest, "to")
    at_time, days = commute._norm_time(at_time), commute._norm_days(days)
    if mode not in ("depart", "arrive"):
        raise ValueError("mode must be depart or arrive")
    tk = scorecard.trip_key(o_lat, o_lon, d_lat, d_lon)
    key = job_key(tk, mode, at_time, days)
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                old = conn.execute("SELECT source, state FROM backfill_jobs WHERE job_key=?", (key,)).fetchone()
                if old:
                    # an added trip stays 'added' (it's the user's) whatever else asks for it later
                    keep = "added" if old["source"] == "added" else source
                    conn.execute("UPDATE backfill_jobs SET source=?, from_name=COALESCE(?, from_name), to_name=COALESCE(?, to_name),"
                                 " label=COALESCE(?, label), state=CASE WHEN state='running' THEN state ELSE 'queued' END,"
                                 " queued_at=?, error=NULL WHERE job_key=?",
                                 (keep, o_name, d_name, label, now, key))
                else:
                    conn.execute("INSERT INTO backfill_jobs (job_key, trip_key, source, from_lat, from_lon, to_lat, to_lon,"
                                 " from_name, to_name, label, at_time, mode, days, skip_holidays, state, created_at, queued_at)"
                                 " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?)",
                                 (key, tk, source, o_lat, o_lon, d_lat, d_lon, o_name, d_name, label, at_time, mode, days,
                                  int(skip_holidays), now, now))
            return _job(conn.execute("SELECT * FROM backfill_jobs WHERE job_key=?", (key,)).fetchone())
        finally:
            conn.close()


def jobs(path=None, conn=None) -> list[dict]:
    own = conn is None
    conn = conn or scorecard.connect(path, readonly=True)
    if conn is None:
        return []
    try:
        return [_job(r) for r in conn.execute("SELECT * FROM backfill_jobs ORDER BY created_at")]
    except sqlite3.OperationalError:  # a database from before backfill_jobs, not yet opened for writing
        return []
    finally:
        if own:
            conn.close()


def _set(path, key, **fields):
    if "skipped" in fields:
        fields["skipped"] = json.dumps(fields["skipped"])
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                conn.execute(f"UPDATE backfill_jobs SET {', '.join(f'{k}=?' for k in fields)} WHERE job_key=?",
                             (*fields.values(), key))
        finally:
            conn.close()


def claim_next(path=None) -> dict | None:
    """The next queued job (a trip someone added first, then tracked, then auto), marked running."""
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            r = conn.execute("SELECT * FROM backfill_jobs WHERE state='queued' ORDER BY "
                             "CASE source WHEN 'added' THEN 0 WHEN 'tracked' THEN 1 ELSE 2 END, queued_at LIMIT 1").fetchone()
            if not r:
                return None
            with conn:
                conn.execute("UPDATE backfill_jobs SET state='running', started_at=?, days_done=0, days_todo=NULL WHERE job_key=?",
                             (time.time(), r["job_key"]))
            return _job(r)
        finally:
            conn.close()


def _requeue_interrupted(path=None) -> None:
    """Jobs left 'running' by a stopped process (only one Runner runs them, and it isn't): queued again."""
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                conn.execute("UPDATE backfill_jobs SET state='queued' WHERE state='running'")
        finally:
            conn.close()


def remove_trip(trip_key: str, path=None) -> dict:
    """Take a trip off the scorecard: no longer tracked, its backfill jobs and replayed days deleted (plans really
    served for it stay: they are part of the overall record)."""
    untracked = commute.untrack(trip_key, path)
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                ids = [r[0] for r in conn.execute("SELECT id FROM served_plans WHERE trip_key=? AND kind=?",
                                                  (trip_key, scorecard.BACKFILL_KIND))]
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    marks = ",".join("?" * len(chunk))
                    conn.execute(f"DELETE FROM served_itineraries WHERE plan_id IN ({marks})", chunk)
                    conn.execute(f"DELETE FROM served_plans WHERE id IN ({marks})", chunk)
                n_jobs = conn.execute("DELETE FROM backfill_jobs WHERE trip_key=?", (trip_key,)).rowcount
                try:
                    pin_ids = [r[0] for r in conn.execute("SELECT id FROM pinned_routes WHERE trip_key=?", (trip_key,))]
                except sqlite3.OperationalError:
                    pin_ids = []
                for pid in pin_ids:  # their runs on the trip's daily plans (the replayed days went above)
                    conn.execute("DELETE FROM served_itineraries WHERE rank=?", (scorecard.pin_rank(pid),))
                if pin_ids:
                    conn.execute("DELETE FROM pinned_routes WHERE trip_key=?", (trip_key,))
        finally:
            conn.close()
    return {"trip_key": trip_key, "untracked": untracked, "history_removed": len(ids), "jobs_removed": n_jobs,
            "pins_removed": len(pin_ids)}


# ---------- pinned routes ----------

def clean_rides(rides) -> list[dict]:
    """A pinned route's rides, checked: 1..MAX_RIDES of {mode, line, from_stop, to_stop}. Raises ValueError."""
    if not isinstance(rides, list) or not rides:
        raise ValueError(tr("A route needs at least one ride.", "Una ruta necesita al menos un viaje."))
    if len(rides) > MAX_RIDES:
        raise ValueError(tr(f"A route can have at most {MAX_RIDES} rides.", f"Una ruta puede tener como máximo {MAX_RIDES} viajes."))
    out = []
    for r in rides:
        if not isinstance(r, dict) or r.get("mode") not in PIN_MODES or not all(isinstance(r.get(k), str) and r.get(k)
                                                                              for k in ("line", "from_stop", "to_stop")):
            raise ValueError(tr("Each ride needs a line, a stop to get on at and a stop to get off at.",
                                "Cada viaje necesita una línea, una parada para subir y otra para bajar."))
        out.append({k: str(r[k])[:80] for k in ("mode", "line", "from_stop", "to_stop")})
    return out


def _pin(r) -> dict:
    p = dict(r)
    p["rides"] = json.loads(p["rides"])
    return p


def pins(trip_key: str | None = None, path=None, conn=None) -> list[dict]:
    """The pinned routes (of one trip), oldest first."""
    own = conn is None
    conn = conn or scorecard.connect(path, readonly=True)
    if conn is None:
        return []
    try:
        q, args = ("SELECT * FROM pinned_routes WHERE trip_key=? ORDER BY id", (trip_key,)) if trip_key else \
            ("SELECT * FROM pinned_routes ORDER BY id", ())
        return [_pin(r) for r in conn.execute(q, args)]
    except sqlite3.OperationalError:  # a database from before pinned routes, not yet opened for writing
        return []
    finally:
        if own:
            conn.close()


class PinLimit(ValueError):
    """MAX_PINS routes are pinned to the trip already (the API answers 409)."""


def pin_route(trip_key: str, rides, source: str = "own", summary: str | None = None, label: str | None = None,
              path=None, now: float | None = None) -> dict:
    """Pin a route to a tracked trip and queue the trip's job, which times and replays it on the days stored so far.
    The same route again returns the pin it has. Raises ValueError (PinLimit at MAX_PINS)."""
    now = time.time() if now is None else float(now)
    rides = clean_rides(rides)
    if source not in ("option", "own"):
        raise ValueError("source must be option or own")
    trip = next((t for t in commute.tracked(path) if t["trip_key"] == trip_key), None)
    if trip is None:
        raise ValueError(tr("That trip isn't on your scorecard.", "Ese viaje no está en tu marcador."))
    sig = scorecard.ride_signature(rides)
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            old = conn.execute("SELECT * FROM pinned_routes WHERE trip_key=? AND signature=?", (trip_key, sig)).fetchone()
            if old:
                pin = _pin(old)
            else:
                if conn.execute("SELECT COUNT(*) FROM pinned_routes WHERE trip_key=?", (trip_key,)).fetchone()[0] >= MAX_PINS:
                    raise PinLimit(tr(f"A trip can have at most {MAX_PINS} routes of yours: remove one first.",
                                      f"Un viaje puede tener como máximo {MAX_PINS} rutas tuyas: quita una antes."))
                with conn:
                    cur = conn.execute("INSERT INTO pinned_routes (trip_key, rides, signature, summary, label, source, created_at)"
                                       " VALUES (?,?,?,?,?,?,?)", (trip_key, json.dumps(rides), sig, (summary or None) and str(summary)[:120],
                                                                   (label or None) and str(label)[:80], source, now))
                pin = _pin(conn.execute("SELECT * FROM pinned_routes WHERE id=?", (cur.lastrowid,)).fetchone())
        finally:
            conn.close()
    job = enqueue({"lat": trip["from_lat"], "lon": trip["from_lon"], "name": trip["from_name"]},
                  {"lat": trip["to_lat"], "lon": trip["to_lon"], "name": trip["to_name"]}, trip["at_time"], trip["days"],
                  trip["mode"], source="added", skip_holidays=trip["skip_holidays"], path=path, now=now)
    return {"pin": pin, "job": job}


def unpin(pin_id: int, path=None) -> dict:
    """Take a pinned route off its trip, with its stored runs."""
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                n = conn.execute("DELETE FROM pinned_routes WHERE id=?", (int(pin_id),)).rowcount
                runs = conn.execute("DELETE FROM served_itineraries WHERE rank=?", (scorecard.pin_rank(pin_id),)).rowcount
        finally:
            conn.close()
    return {"pin_id": int(pin_id), "removed": n > 0, "runs_removed": runs}


def trip_plans(conn, trip: dict, since: float | None = None) -> list[dict]:
    """A tracked trip's days: its replayed days (at its time) and its daily plans, one plan per Madrid date (the daily
    plan when both exist), newest first. One-off plans from the Route tab are not part of it."""
    since = since if since is not None else 0
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM served_plans WHERE trip_key=? AND kind IN ({','.join('?' * len(scorecard.TRIP_KINDS))}) AND served_at>=? "
        "ORDER BY depart DESC", (trip["trip_key"], *scorecard.TRIP_KINDS, since))]
    by_day = {}
    for p in rows:
        if p["kind"] == scorecard.BACKFILL_KIND and commute._local(p["served_at"]).strftime("%H:%M") != trip["at_time"]:
            continue  # replayed for another time of the trip (it was tracked at another time before)
        if p["status"] == "unscorable" and p["reason"] == "walk_only":
            continue
        day = commute._local(p["depart"]).date().isoformat()
        if day not in by_day or (p["kind"] == "tracked" and by_day[day]["kind"] != "tracked"):
            by_day[day] = p
    return sorted(by_day.values(), key=lambda p: -p["depart"])


def pins_missing(trip: dict, path=None, conn=None) -> list[tuple[dict, list[dict]]]:
    """The trip's stored days that lack a run of one of its pinned routes: [(plan, [pin, ...])]."""
    own = conn is None
    conn = conn or scorecard.connect(path, readonly=True)
    if conn is None:
        return []
    try:
        ps = pins(trip["trip_key"], conn=conn)
        if not ps:
            return []
        plans = trip_plans(conn, trip, time.time() - scorecard.KEEP_DAYS * 86400)
        have = defaultdict(set)
        ids = [p["id"] for p in plans]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            # a run that failed to be computed (an error, no itinerary) is tried again
            for pid, rank in conn.execute(f"SELECT plan_id, rank FROM served_itineraries WHERE rank>=? AND NOT (legs IS NULL AND "
                                          f"outcome LIKE 'error%') AND plan_id IN ({','.join('?' * len(chunk))})",
                                          (scorecard.PIN_RANK, *chunk)):
                have[pid].add(rank)
        out = []
        for p in plans:
            need = [pin for pin in ps if scorecard.pin_rank(pin["id"]) not in have[p["id"]]]
            if need:
                out.append((p, need))
        return out
    finally:
        if own:
            conn.close()


# ---------- which days ----------

class Logged:
    """When the logger was polling Metro (the replay's backbone): coverage of a span and complete days."""

    def __init__(self, logger_db, since: float, until: float):
        self.times = np.empty(0)
        if Path(logger_db).exists():
            conn = sqlite3.connect(f"file:{logger_db}?mode=ro", uri=True, timeout=10)
            try:
                self.times = np.asarray([r[0] for r in conn.execute(
                    "SELECT polled_at FROM polls WHERE source='metro' AND ok=1 AND polled_at>=? AND polled_at<? ORDER BY polled_at",
                    (since, until))], dtype=float)
            finally:
                conn.close()
        self.interval = max(1, config.METRO_INTERVAL)
        self.last = float(self.times[-1]) if len(self.times) else None
        self._days: dict = {}

    def share(self, t0: float, t1: float) -> float:
        n = int(np.searchsorted(self.times, t1) - np.searchsorted(self.times, t0))
        return n / max(1.0, (t1 - t0) / self.interval)

    def complete(self, day: date) -> bool:
        if day not in self._days:
            start = datetime.combine(day, datetime.min.time(), tzinfo=commute.TZ).timestamp()
            self._days[day] = self.share(start, start + 86400) >= COMPLETE_DAY
        return self._days[day]

    def training_days(self, day: date) -> int:
        from madridsim.analysis.backtest import WINDOW_DAYS

        return sum(self.complete(day - timedelta(days=k)) for k in range(1, WINDOW_DAYS + 1))


def plan_days(job: dict, logger_db, path=None, now: float | None = None, history_days: int = HISTORY_DAYS) -> dict:
    """Which past days to replay for a job: {"todo": [(date, target ts)], "stored": n, "skipped": {reason: n},
    "total": candidate days, "logged_until"}."""
    from madridsim.analysis.backtest import WINDOW_DAYS

    now = time.time() if now is None else float(now)
    trip = {"days": job["days"], "skip_holidays": job["skip_holidays"], "at_time": job["at_time"], "mode": job["mode"]}
    today = commute._local(now).date()
    first = today - timedelta(days=history_days)
    logged = Logged(logger_db, datetime.combine(first - timedelta(days=WINDOW_DAYS + 1), datetime.min.time(),
                                                tzinfo=commute.TZ).timestamp(), now + 1)
    conn = scorecard.connect(path, readonly=True)
    stored, served = set(), []
    if conn is not None:
        try:
            # Only the trip's own daily plan (kind 'tracked') stands in for a day: a one-off plan from the Route tab
            # isn't part of the trip's record (trips_view), so it doesn't stop the day being replayed.
            for kind, served_at, depart in conn.execute("SELECT kind, served_at, depart FROM served_plans WHERE trip_key=? AND depart>=?",
                                                        (job["trip_key"], datetime.combine(first, datetime.min.time(), tzinfo=commute.TZ).timestamp())):
                if kind == scorecard.BACKFILL_KIND:
                    stored.add(round(served_at))
                elif kind == "tracked":
                    served.append(depart)
        finally:
            conn.close()
    todo, skipped, n_stored, total = [], Counter(), 0, 0
    for k in range(history_days, -1, -1):
        day = today - timedelta(days=k)
        if not commute.runs_on(trip, day):
            continue
        target, start = commute.target_at(trip, day), commute.serve_at(trip, day)
        if target > now:
            continue
        total += 1
        if any(abs(round(target) - s) <= 60 for s in stored):
            n_stored += 1
        elif logged.last is None or logged.last < start + TRIP_SPAN_S:
            skipped["too_recent" if logged.last is not None and logged.last >= start else "not_logged"] += 1
        elif logged.share(start - 3600, start + TRIP_SPAN_S) < COVERED:
            skipped["not_logged"] += 1
        elif logged.training_days(day) < MIN_TRAINING_DAYS:
            skipped["too_little_history"] += 1
        elif any(abs(d - start) <= SERVED_NEAR_S for d in served):
            skipped["served_that_day"] += 1
        else:
            todo.append((day.isoformat(), target))
    return {"todo": todo, "stored": n_stored, "skipped": dict(skipped), "total": total, "logged_until": logged.last}


# ---------- one day (in the worker process) ----------

_fits: OrderedDict = OrderedDict()
_trip_ids = None


def _fit(logger_db, cutoff: float):
    from madridsim.analysis.backtest import fit_as_of

    key = (str(logger_db), cutoff)
    if key not in _fits:
        _fits[key] = fit_as_of(logger_db, cutoff)
        while len(_fits) > FIT_CACHE:
            _fits.popitem(last=False)
    _fits.move_to_end(key)
    return _fits[key]


SIM_KEYS = ("p10", "p50", "p90", "mean", "on_time", "arrive_p50", "arrive_p90", "histogram")


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    return x


def _time_pins(o, d, depart: float, arrive_by: float | None, pins_: list[dict], runs: int, dists) -> list[dict]:
    """Each pinned route timed at `depart` as /api/evaluate times it: [{pin_id, itinerary | None, reason}]."""
    from madridsim.routing.planner import RouteSpecError, evaluate

    out = []
    for pin in pins_:
        try:
            it = evaluate(*o, *d, depart, pin["rides"], arrive_by=arrive_by, runs=runs, dists=dists)["itinerary"]
            out.append({"pin_id": pin["id"], "itinerary": {"legs": scorecard.compact_legs(it["legs"]), "summary": it.get("summary"),
                                                           "planned": it.get("planned"), "sim": {k: it["sim"].get(k) for k in SIM_KEYS}}})
        except RouteSpecError:  # the line doesn't run there at that time that day, say
            out.append({"pin_id": pin["id"], "itinerary": None, "reason": "not_running"})
        except Exception as e:  # noqa: BLE001 - one odd day mustn't stop the others
            out.append({"pin_id": pin["id"], "itinerary": None, "reason": f"error: {type(e).__name__}: {e}"[:160]})
    return out


def _replay_pins(timed: list[dict], depart: float, obs) -> None:
    for t in timed:
        if t["itinerary"] is not None:
            t["outcome"] = scorecard.replay_itinerary(t["itinerary"]["legs"], depart, obs)


def _obs(logger_db, start: float, end: float):
    global _trip_ids
    from madridsim.analysis.backtest import Observed
    from madridsim.analysis.delays import madrid_trip_ids

    if _trip_ids is None:
        _trip_ids = madrid_trip_ids()
    conn = sqlite3.connect(f"file:{logger_db}?mode=ro", uri=True, timeout=30)
    try:
        return Observed.load(conn, start, end, renfe_trip_ids=_trip_ids)
    finally:
        conn.close()


def compute_pins(logger_db, trip: dict, depart: float, arrive_by: float | None, pins_: list[dict], replay: bool = True,
                 runs: int = RUNS) -> dict:
    """Time the pinned routes on a day already stored (its plan's departure and deadline) as of that day, and replay
    them on the logs unless `replay` is False (a daily plan not scored yet: they're replayed with it). Worker process."""
    from madridsim.analysis.backtest import cutoff_for, measured_snapshot

    o, d = (trip["from_lat"], trip["from_lon"]), (trip["to_lat"], trip["to_lon"])
    cut = cutoff_for(depart, REFIT_HOURS)
    fit = _fit(logger_db, cut)
    with measured_snapshot(fit.snapshot):
        timed = _time_pins(o, d, depart, arrive_by, pins_, runs, fit.dists)
    arrivals = [t["itinerary"]["sim"]["arrive_p90"] for t in timed if t["itinerary"] is not None]
    if replay and arrivals:
        _replay_pins(timed, depart, _obs(logger_db, depart - scorecard.WINDOW_BEFORE_S, max(arrivals) + scorecard.WINDOW_AFTER_S))
    return _plain({"status": "ok", "pins": timed})


def compute_day(logger_db, trip: dict, day_iso: str, target: float, runs: int = RUNS, pins_: list[dict] = ()) -> dict:
    """Plan `trip` ({from_lat, from_lon, to_lat, to_lon, mode}) for `target` (its departure, or arrival for mode
    'arrive') as of that day, and replay every option on the logs, and the trip's pinned routes (`pins_`) timed at the
    same departure. Patches process-wide state while fitting and planning: call it in a worker process (Runner) or a
    script, never in the API process."""
    from madridsim.analysis.backtest import cutoff_for, measured_snapshot
    from madridsim.routing.planner import plan

    o, d = (trip["from_lat"], trip["from_lon"]), (trip["to_lat"], trip["to_lon"])
    arrive_by = target if trip["mode"] == "arrive" else None
    first_depart = target - commute.ARRIVE_LEAD_S if arrive_by else target
    cut = cutoff_for(first_depart, REFIT_HOURS)
    out = {"date": day_iso, "target": target, "cutoff": cut}
    fit = _fit(logger_db, cut)
    out["training_days"] = fit.training_days
    with measured_snapshot(fit.snapshot):
        depart = target
        if arrive_by:  # as /api/plan: options and their p90 first, then leave as late as that allows plus 3 min
            first = plan(*o, *d, arrive_by - commute.ARRIVE_LEAD_S, arrive_by=arrive_by, runs=300, dists=fit.dists, use_live=False)
            p90 = min((it["sim"]["p90"] for it in first["itineraries"]), default=None)
            depart = arrive_by - (p90 + 3) * 60 if p90 is not None else arrive_by - commute.ARRIVE_LEAD_S
        res = plan(*o, *d, depart, arrive_by=arrive_by, runs=runs, dists=fit.dists, use_live=False)
        its = [it for it in res["itineraries"] if it.get("sim")]
        timed = _time_pins(o, d, res["depart"], arrive_by, list(pins_), runs, fit.dists) if its and pins_ else []
    if not its:
        return {**out, "status": "no_itineraries"}
    ends = [it["sim"]["arrive_p90"] for it in its] + [t["itinerary"]["sim"]["arrive_p90"] for t in timed if t["itinerary"]]
    obs = _obs(logger_db, res["depart"] - scorecard.WINDOW_BEFORE_S, max(ends) + scorecard.WINDOW_AFTER_S)
    outcomes = [(rank, scorecard.replay_itinerary(it["legs"], res["depart"], obs)) for rank, it in enumerate(its)]
    _replay_pins(timed, res["depart"], obs)
    request = {"from_lat": o[0], "from_lon": o[1], "to_lat": d[0], "to_lon": d[1],
               "depart": None if arrive_by else target, "arrive_by": arrive_by, "live": False, "runs": runs,
               "backfill": {"cutoff": cut, "training_days": fit.training_days}}
    itineraries = [{"legs": scorecard.compact_legs(it["legs"]), "summary": it.get("summary"), "planned": it.get("planned"),
                    "sim": {k: it["sim"].get(k) for k in SIM_KEYS}} for it in its]
    return _plain({**out, "status": "ok", "depart": res["depart"], "service_date": res.get("service_date"),
                   "day_type": res.get("day_type"), "request": request, "itineraries": itineraries, "outcomes": outcomes,
                   "pins": timed})


def store(res: dict, path=None, now: float | None = None) -> str:
    """Store one computed day as a 'backfill' plan with its outcomes (API process). Returns scored, unscorable,
    duplicate or the day's failure (no_itineraries, error: ...)."""
    if res.get("status") != "ok":
        return res.get("status") or "error"
    now = time.time() if now is None else float(now)
    pid = scorecard.record(scorecard.BACKFILL_KIND, res["request"], res["itineraries"], res["depart"],
                           served_at=res["target"], service_date=res.get("service_date"), day_type=res.get("day_type"),
                           dists_at=res["cutoff"], path=path)
    if pid is None:
        return "duplicate"
    with scorecard._write_lock:
        conn = scorecard.connect(path)
        try:
            with conn:
                status = scorecard.store_outcomes(conn, pid, [tuple(o) for o in res["outcomes"]], now)
        finally:
            conn.close()
    store_pins(pid, res.get("pins") or [], path)
    return status


def store_pins(plan_id: int, timed: list[dict], path=None) -> int:
    """Store pinned routes' runs on a day's plan (compute_day / compute_pins output). Returns how many."""
    for t in timed:
        scorecard.attach_pinned(plan_id, t["pin_id"], t.get("itinerary"), t.get("outcome"), t.get("reason"), path=path)
    return len(timed)


# ---------- running jobs (in the API) ----------

def _worker_init():
    try:
        os.nice(10)  # the API's requests come first
    except OSError:
        pass


def _process_pool():
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"), initializer=_worker_init)


def _trip_of(job: dict) -> dict:
    return {k: job[k] for k in ("from_lat", "from_lon", "to_lat", "to_lon", "mode")}


class Runner:
    """Runs queued jobs one at a time in a background thread, each day in a worker process (`executor_factory`,
    a one-worker process pool by default; tests pass a thread pool). `on_change` is called after each stored day."""

    def __init__(self, logger_db=None, path=None, executor_factory=None, on_change=None, runs: int = RUNS):
        self._logger_db, self.path, self.runs = logger_db, path, runs
        self._factory = executor_factory or _process_pool
        self.on_change = on_change
        self._lock = threading.Lock()
        self._thread = None
        self._again = False
        self.current: str | None = None

    @property
    def logger_db(self):
        return Path(self._logger_db or config.DB_PATH)

    def kick(self) -> bool:
        """Start working through the queue unless already doing so. True when a thread started."""
        with self._lock:
            if self._thread is not None:
                self._again = True
                return False
            self._thread = threading.Thread(target=self._loop, name="scorecard-backfill", daemon=True)
            self._thread.start()
            return True

    def wait(self, timeout: float | None = None) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)

    def _loop(self) -> None:
        pool = None
        try:
            _requeue_interrupted(self.path)
            while True:
                job = claim_next(self.path)
                if job is None:
                    with self._lock:
                        if self._again:
                            self._again = False
                            continue
                        self._thread = None
                        return
                if pool is None:
                    pool = self._factory()
                try:
                    pool = self._run(job, pool)
                except Exception as exc:  # noqa: BLE001 - recorded on the job; the queue goes on
                    _log.exception("backfill %s failed", job["job_key"])
                    _set(self.path, job["job_key"], state="error", error=f"{type(exc).__name__}: {exc}"[:200], finished_at=time.time())
                finally:
                    self.current = None
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)  # frees the worker's memory (models, fits) until next time
            with self._lock:
                self._thread = None

    def _run(self, job: dict, pool):
        from concurrent.futures.process import BrokenProcessPool

        key = job["job_key"]
        self.current = key
        days = plan_days(job, self.logger_db, self.path)
        skipped = Counter(days["skipped"])
        trip_pins = pins(job["trip_key"], self.path)
        _set(self.path, key, days_total=days["total"], days_todo=len(days["todo"]), days_done=0, skipped=dict(skipped))
        failed = 0
        for k, (day_iso, target) in enumerate(days["todo"]):
            try:
                res = pool.submit(compute_day, str(self.logger_db), _trip_of(job), day_iso, target, self.runs,
                                  trip_pins).result(DAY_TIMEOUT_S)
            except BrokenProcessPool as exc:  # the worker died (out of memory?): a fresh one for the next day
                pool.shutdown(wait=False, cancel_futures=True)
                pool = self._factory()
                res = {"status": f"error: {type(exc).__name__}"}
            except Exception as exc:  # noqa: BLE001 - one bad day mustn't stop the trip
                res = {"status": f"error: {type(exc).__name__}: {exc}"[:160]}
            status = store(res, self.path)
            if status not in ("scored", "unscorable", "duplicate"):
                skipped["no_plan" if status == "no_itineraries" else "error"] += 1
                failed += 1
                if status.startswith("error"):
                    _log.warning("backfill %s %s: %s", key, day_iso, status)
            _set(self.path, key, days_done=k + 1, skipped=dict(skipped))
            if self.on_change:
                self.on_change()
        pool = self._fill_pins(job, pool, len(days["todo"]))
        _set(self.path, key, state="done", finished_at=time.time(), logged_until=days["logged_until"],
             error=None if not failed or failed < len(days["todo"]) else "no day could be planned")
        return pool

    def _fill_pins(self, job: dict, pool, done: int):
        """Time and replay the trip's pinned routes on its days stored before they were pinned (the job's progress
        counts them as days too)."""
        from concurrent.futures.process import BrokenProcessPool

        trip = next((t for t in commute.tracked(self.path) if t["trip_key"] == job["trip_key"]), None)
        if trip is None or trip["at_time"] != job["at_time"] or trip["mode"] != job["mode"]:
            return pool
        todo = pins_missing(trip, self.path)
        if not todo:
            return pool
        _set(self.path, job["job_key"], days_todo=done + len(todo))
        for k, (p, need) in enumerate(todo):
            try:
                res = pool.submit(compute_pins, str(self.logger_db), _trip_of(job), p["depart"], p["arrive_by"], need,
                                  p["status"] != "pending", self.runs).result(DAY_TIMEOUT_S)
                store_pins(p["id"], res["pins"], self.path)
            except BrokenProcessPool:
                pool.shutdown(wait=False, cancel_futures=True)
                pool = self._factory()
                store_pins(p["id"], [{"pin_id": pin["id"], "itinerary": None, "reason": "error: worker"} for pin in need], self.path)
            except Exception as exc:  # noqa: BLE001 - recorded on the run; the others go on
                reason = f"error: {type(exc).__name__}: {exc}"[:160]
                _log.warning("backfill %s pins on %s: %s", job["job_key"], p["depart"], reason)
                store_pins(p["id"], [{"pin_id": pin["id"], "itinerary": None, "reason": reason} for pin in need], self.path)
            _set(self.path, job["job_key"], days_done=done + k + 1)
            if self.on_change:
                self.on_change()
        return pool


def refresh(path=None, now: float | None = None, auto: bool = True) -> list[str]:
    """Queue what should be backfilled: every tracked trip (once per time and days), the trips people plan most
    (auto), and finished jobs again after REQUEUE_S (new days logged). Returns the job keys queued."""
    now = time.time() if now is None else float(now)
    queued = []
    have = {j["job_key"]: j for j in jobs(path)}
    for t in commute.tracked(path):
        key = job_key(t["trip_key"], t["mode"], t["at_time"], "".join(map(str, t["days"])))
        if key not in have:
            enqueue({"lat": t["from_lat"], "lon": t["from_lon"], "name": t["from_name"]},
                    {"lat": t["to_lat"], "lon": t["to_lon"], "name": t["to_name"]}, t["at_time"], t["days"], t["mode"],
                    source="tracked", label=t["label"], skip_holidays=t["skip_holidays"], path=path, now=now)
            queued.append(key)
    if auto:
        for a in auto_trips(path, now):
            key = job_key(a["trip_key"], a["mode"], a["at_time"], a["days"])
            if key not in have and key not in queued:
                enqueue(a["from"], a["to"], a["at_time"], a["days"], a["mode"], source="auto", path=path, now=now)
                queued.append(key)
    for key, j in have.items():
        if j["state"] in ("done", "error") and (j["finished_at"] or 0) < now - REQUEUE_S:
            _set(path, key, state="queued", queued_at=now)
            queued.append(key)
    return queued


def _round_clock(ts: float, minutes: int = AUTO_ROUND_MIN) -> str:
    d = commute._local(ts)
    m = int(round((d.hour * 60 + d.minute) / minutes) * minutes) % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def auto_trips(path=None, now: float | None = None, n: int = AUTO_TRIPS) -> list[dict]:
    """The trips planned most in the last AUTO_SINCE_DAYS days (at least AUTO_MIN_PLANS times at about the same
    time, weekdays and weekends apart), each at its most common time: {trip_key, from, to, at_time, mode, days, plans}."""
    now = time.time() if now is None else float(now)
    conn = scorecard.connect(path, readonly=True)
    if conn is None:
        return []
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT p.trip_key, p.from_lat, p.from_lon, p.to_lat, p.to_lon, p.depart, p.arrive_by, i.origin, i.dest "
            "FROM served_plans p LEFT JOIN served_itineraries i ON i.plan_id = p.id AND i.rank = 0 "
            "WHERE p.kind IN ('plan', 'tracked') AND p.served_at >= ? AND NOT (p.status = 'unscorable' AND p.reason = 'walk_only')",
            (now - AUTO_SINCE_DAYS * 86400,))]
    finally:
        conn.close()
    groups = defaultdict(list)
    for r in rows:
        if not r["origin"]:  # walk only: nothing to replay
            continue
        mode = "arrive" if r["arrive_by"] else "depart"
        at = r["arrive_by"] or r["depart"]
        days = WEEKEND if commute._local(at).isoweekday() >= 6 else WEEKDAYS
        groups[(r["trip_key"], mode, _round_clock(at), days)].append(r)
    best = sorted(((k, v) for k, v in groups.items() if len(v) >= AUTO_MIN_PLANS), key=lambda kv: -len(kv[1]))[:n]
    out = []
    for (tk, mode, at_time, days), v in best:
        last = max(v, key=lambda r: r["depart"])
        out.append({"trip_key": tk, "mode": mode, "at_time": at_time, "days": days, "plans": len(v),
                    "from": {"lat": last["from_lat"], "lon": last["from_lon"], "name": last["origin"]},
                    "to": {"lat": last["to_lat"], "lon": last["to_lon"], "name": last["dest"]}})
    return out


# ---------- "my usual time" ----------

def usual_time(trip_key: str, path=None, now: float | None = None) -> dict | None:
    """The trip's usual time: its tracked time, else the most common time it was planned for (to 5 minutes) in the
    scorecard's history. {at_time, mode, source: tracked | history, plans} or None."""
    now = time.time() if now is None else float(now)
    for t in commute.tracked(path):
        if t["trip_key"] == trip_key:
            return {"at_time": t["at_time"], "mode": t["mode"], "source": "tracked", "plans": None}
    conn = scorecard.connect(path, readonly=True)
    if conn is None:
        return None
    try:
        rows = conn.execute("SELECT depart, arrive_by FROM served_plans WHERE trip_key=? AND kind IN ('plan', 'tracked', 'evaluate') "
                            "AND served_at >= ?", (trip_key, now - scorecard.KEEP_DAYS * 86400)).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    c = Counter(("arrive" if a else "depart", _round_clock(a or d, 5)) for d, a in rows)
    (mode, at), n = c.most_common(1)[0]
    return {"at_time": at, "mode": mode, "source": "history", "plans": n}


def add_trip(origin: dict, dest: dict, at: str | None, days=(1, 2, 3, 4, 5), mode: str = "depart", label: str | None = None,
             usual_fallback: str | None = None, path=None, now: float | None = None) -> dict:
    """Add a trip to the scorecard: tracked from now on (planned at its time every running day, commute.track) and
    queued for backfill from history. at: 'HH:MM' or 'usual' (its usual time, else usual_fallback). Raises
    ValueError (commute.TrackLimit when MAX_TRACKED trips are tracked already)."""
    now = time.time() if now is None else float(now)
    o, d = commute._point(origin, "from"), commute._point(dest, "to")
    tk = scorecard.trip_key(o[0], o[1], d[0], d[1])
    usual = None
    if not at or str(at).strip().lower() == "usual":
        usual = usual_time(tk, path, now)
        if usual:
            at, mode = usual["at_time"], usual["mode"]
        elif usual_fallback:
            at, usual = usual_fallback, {"at_time": usual_fallback, "mode": mode, "source": "default", "plans": None}
        else:
            raise ValueError(tr("We don't know your usual time for this trip yet: pick a time.",
                                "Aún no sabemos tu hora habitual para este viaje: elige una hora."))
    row = commute.track(origin, dest, at, days, mode=mode, label=label, path=path, now=now)
    job = enqueue(origin, dest, row["at_time"], row["days"], row["mode"], source="added", label=label,
                  skip_holidays=row["skip_holidays"], path=path, now=now)
    return {"tracked": row, "job": job, "usual": usual}


# ---------- what the Scorecard panel shows per trip ----------

def _day_row(p: dict, it: dict | None) -> dict:
    d = commute._local(p["depart"])
    out = {"plan_id": p["id"], "date": d.date().isoformat(), "depart": p["depart"], "source": scorecard.source_of(p),
           "status": p["status"], "reason": p["reason"]}
    if it:
        out.update(summary=it["summary"], p10=it["p10"], p50=it["p50"], p90=it["p90"], actual_minutes=it["actual_minutes"],
                   partly_observed=bool(it["emt_ride_planned"]))
        if p["status"] == "scored" and not it["emt_ride_planned"]:
            s = scorecard._scored_row(p, it)
            out.update(said=s["said"], happened=bool(s["happened"]), promise=s["promise"])
    return out


def _side(rows: list[tuple[dict, dict]]) -> dict:
    scored = [(p, it) for p, it in rows if p["status"] == "scored" and it and not it["emt_ride_planned"]]
    m = scorecard._metrics([scorecard._scored_row(p, it) for p, it in scored])
    if scored:
        m["mean_actual_min"] = round(fmean(it["actual_minutes"] for _, it in scored), 1)
        m["mean_p50_min"] = round(fmean(it["p50"] for _, it in scored), 1)
        m["mean_p90_min"] = round(fmean(it["p90"] for _, it in scored), 1)
        m["late"] = sum(1 for p, it in scored if not scorecard._scored_row(p, it)["happened"])
    m["unscorable"] = sum(1 for p, _ in rows if p["status"] == "unscorable")
    m["pending"] = sum(1 for p, _ in rows if p["status"] == "pending")
    return m


SAME_MIN = 0.5  # your route and our pick arriving within this of each other: the same that day


def _check(p: dict, it: dict | None) -> dict | None:
    """How one route did on one day, when it could be checked: did our promise for it come true (9 in 10 within its
    p90 minutes, or arriving by the deadline), how long it took and what we said."""
    if not it or it.get("outcome") != "ok" or it.get("emt_ride_planned") or it.get("actual_minutes") is None or it.get("p90") is None:
        return None
    s = scorecard._scored_row(p, it)
    return {"kept": bool(s["happened"]), "minutes": round(it["actual_minutes"], 1), "arrive": it["actual_arrive"],
            "p50": round(it["p50"], 1), "p90": round(it["p90"], 1), "said": s["said"], "promise": s["promise"]}


def _why_not(p: dict, it: dict | None) -> str:
    """Why a route's day isn't checked: waiting (not replayed yet) or the reason."""
    if it is None:
        return "pending" if p["status"] == "pending" else "not_timed"
    if it.get("outcome") is None:
        return "pending"
    if it.get("outcome") == "ok":
        return "bus_not_followed" if it.get("emt_ride_planned") else "unknown"
    return it["outcome"]


def record_of(checks: list[dict], days: int | None = None) -> dict:
    """A promise record: on how many checked days the promise came true, its colour (scorecard.grade), how long it
    took on average against what we said."""
    n, kept = len(checks), sum(c["kept"] for c in checks)
    out = {"n": n, "kept": kept, "late": n - kept, "rate": round(kept / n, 3) if n else None, "grade": scorecard.grade(kept, n)}
    if days is not None:
        out["days"] = days
    if checks:
        out.update(mean_minutes=round(fmean(c["minutes"] for c in checks), 1), mean_p50=round(fmean(c["p50"] for c in checks), 1),
                   mean_p90=round(fmean(c["p90"] for c in checks), 1),
                   longer_than_said=round(fmean(c["minutes"] - c["p50"] for c in checks), 1))
    return out


def _versus(mine: dict[str, dict], pick: dict[str, dict]) -> dict:
    """Your route against our pick on the days both were checked: faster / slower / about the same."""
    both = [d for d in mine if d in pick]
    diffs = [(mine[d]["arrive"] - pick[d]["arrive"]) / 60 for d in both]
    return {"days": len(both), "faster": sum(1 for x in diffs if x < -SAME_MIN), "slower": sum(1 for x in diffs if x > SAME_MIN),
            "same": sum(1 for x in diffs if abs(x) <= SAME_MIN), "mean_diff_min": round(fmean(diffs), 1) if diffs else None,
            "kept_mine": sum(mine[d]["kept"] for d in both), "kept_pick": sum(pick[d]["kept"] for d in both)}


def _chips(legs: list[dict]) -> list[dict]:
    """A route's rides as the panel draws them: line badges in their colours."""
    return [{k: l.get(k) for k in ("mode", "line", "color", "text_color")} for l in legs if l["type"] == "ride"]


def _trip_view(conn, t: dict, now: float, max_days: int) -> tuple[dict, list[tuple[dict, dict]]]:
    """One trip's record: its days, our pick's record, the routes the planner offered and your pinned routes, each
    over the same days. Also returns the (plan, first option) pairs for the overall details."""
    plans = trip_plans(conn, t, now - scorecard.KEEP_DAYS * 86400)
    its = defaultdict(dict)
    ids = [p["id"] for p in plans]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in conn.execute(f"SELECT {scorecard.ITINERARY_COLUMNS}, i.legs AS legs_blob FROM served_itineraries i WHERE "
                              f"i.plan_id IN ({','.join('?' * len(chunk))})", chunk):
            its[r["plan_id"]][r["rank"]] = dict(r)
    pinned = pins(t["trip_key"], conn=conn)
    pin_sigs = {pin["signature"]: pin["id"] for pin in pinned}
    pick_checks, routes, days_out, why = {}, {}, [], Counter()
    pin_checks = {pin["id"]: {} for pin in pinned}
    pin_why = {pin["id"]: Counter() for pin in pinned}
    pin_chips = {pin["id"]: [{"mode": r["mode"], "line": r["line"]} for r in pin["rides"]] for pin in pinned}
    for p in plans:
        day = commute._local(p["depart"]).date().isoformat()
        first = its[p["id"]].get(0)
        c = _check(p, first)
        if c:
            pick_checks[day] = c
        else:
            why[_why_not(p, first)] += 1
        row = {"date": day, "plan_id": p["id"], "depart": p["depart"], "source": scorecard.source_of(p),
               "summary": first["summary"] if first else None, "pick": c, "pins": {}}
        for rank, it in its[p["id"]].items():
            if rank >= scorecard.PIN_RANK:
                pid = rank - scorecard.PIN_RANK
                if pid not in pin_checks:
                    continue
                if it.get("legs_blob"):
                    pin_chips[pid] = _chips(scorecard._unpack(it["legs_blob"]))
                pc = _check(p, it)
                if pc:
                    pin_checks[pid][day] = pc
                    row["pins"][pid] = {"kept": pc["kept"], "minutes": pc["minutes"]}
                else:
                    pin_why[pid][_why_not(p, it)] += 1
                continue
            if not it.get("legs_blob"):
                continue
            legs = scorecard._unpack(it["legs_blob"])
            sig = scorecard.ride_signature(legs)
            r = routes.setdefault(sig, {"signature": sig, "summary": it["summary"], "rides": scorecard.rides_of(legs), "chips": _chips(legs),
                                        "stops": [[l["from"], l["to"]] for l in legs if l["type"] == "ride"],
                                        "offered": 0, "picked": 0, "checks": [], "pin_id": pin_sigs.get(sig)})
            r["offered"] += 1
            r["picked"] += rank == 0
            oc = _check(p, it)
            if oc:
                r["checks"].append(oc)
        days_out.append(row)
    # The planner's routes (a pinned one among them says so, by pin_id; your pins have their own list)
    shown = sorted(routes.values(), key=lambda r: (-r["picked"], -r["offered"], r["summary"] or ""))[:ROUTE_OPTIONS]
    out_routes = [{k: v for k, v in r.items() if k != "checks"} | {"record": record_of(r["checks"]), "usual_pick": i == 0 and r["picked"] > 0}
                  for i, r in enumerate(shown)]
    out_pins = []
    for pin in pinned:
        mine = pin_checks[pin["id"]]
        out_pins.append({"id": pin["id"], "source": pin["source"], "summary": pin["summary"], "label": pin["label"], "rides": pin["rides"],
                         "chips": pin_chips[pin["id"]],
                         "created_at": pin["created_at"], "record": record_of(list(mine.values())),
                         "not_checked": dict(pin_why[pin["id"]]), "vs_pick": _versus(mine, pick_checks),
                         "same_as_pick_days": sum(1 for p in plans if (its[p["id"]].get(0) or {}).get("legs_blob") and
                                                  scorecard.ride_signature(scorecard._unpack(its[p["id"]][0]["legs_blob"])) == pin["signature"])})
    label = t["label"] or (f"{t['from_name']} → {t['to_name']}" if t["from_name"] and t["to_name"] else None)
    next_serve = commute.next_serve(t, now)
    trip = {
        "trip_key": t["trip_key"], "label": label, "from": {"lat": t["from_lat"], "lon": t["from_lon"], "name": t["from_name"]},
        "to": {"lat": t["to_lat"], "lon": t["to_lon"], "name": t["to_name"]}, "at_time": t["at_time"], "mode": t["mode"],
        "days": t["days"], "created_at": t["created_at"], "next_serve_at": next_serve,
        "next_at": None if next_serve is None else next_serve + (commute.ARRIVE_LEAD_S if t["mode"] == "arrive" else 0),
        "record": record_of(list(pick_checks.values()), days=len(plans)), "not_checked": dict(why),
        "routes": out_routes, "pins": out_pins, "max_pins": MAX_PINS,
        "day_list": days_out[:max_days],
    }
    pairs = [(p, its[p["id"]].get(0)) for p in plans]
    return trip, pairs


def _details(pairs: list[tuple[dict, dict]]) -> dict:
    """The technical numbers over every checked day of your trips (our pick each day), for the panel's Details."""
    from madridsim.analysis.backtest import reliability_table

    rows, by_mix, src, why = [], defaultdict(list), Counter(), Counter()
    for p, it in pairs:
        c = _check(p, it)
        if not c:
            why[_why_not(p, it)] += 1
            continue
        s = scorecard._scored_row(p, it)
        rows.append(s)
        by_mix[it["mode_mix"]].append(c)
        src[scorecard.source_of(p)] += 1
    out = {"n": len(rows), "not_checked": dict(why.most_common()), "by_source": dict(src)}
    if rows:
        m = scorecard._metrics(rows)
        out.update(inside=m["coverage"]["inside"], below=m["coverage"]["below_p10"], above=m["coverage"]["above_p90"],
                   bias_min=m["p50_bias_min"]["mean"], typical_miss_min=m["mae_p50_min"], said=m["said"], happened=m["happened"],
                   calibration=reliability_table([pr for r in rows for pr in r["pairs"]], bins=10),
                   by_mode_mix={k: record_of(v) for k, v in sorted(by_mix.items(), key=lambda kv: -len(kv[1]))})
    return out


def trips_view(path=None, now: float | None = None, max_days: int = 30) -> dict:
    """The trips on the scorecard (the tracked ones) and nothing else: one-off plans from the Route tab are left out.
    Overall: on how many of your trips' checked days our promise came true (and its colour, scorecard.grade). Each trip:
    its backfill progress, our pick's record over its days (replayed and planned daily), the routes the planner offered
    and your pinned routes with their records over the same days and against our pick, and its recent days. Details:
    the technical numbers over the same days."""
    now = time.time() if now is None else float(now)
    conn = scorecard.connect(path, readonly=True)
    out_trips, queue, all_pairs = [], {"queued": 0, "running": None}, []
    try:
        tracked = commute.tracked(conn=conn) if conn else []
        all_jobs = jobs(conn=conn) if conn else []
        queue["queued"] = sum(1 for j in all_jobs if j["state"] == "queued")
        running = next((j for j in all_jobs if j["state"] == "running"), None)
        queue["running"] = running["job_key"] if running else None
        by_key = {j["job_key"]: j for j in all_jobs}
        for t in tracked:
            key = job_key(t["trip_key"], t["mode"], t["at_time"], "".join(map(str, t["days"])))
            job = by_key.get(key)
            trip, pairs = _trip_view(conn, t, now, max_days)
            trip["backfill"] = None if job is None else {k: job.get(k) for k in (
                "state", "source", "days_total", "days_todo", "days_done", "skipped", "started_at", "finished_at", "error")}
            hist = [(p, it) for p, it in pairs if scorecard.source_of(p) == "history"]
            served = [(p, it) for p, it in pairs if scorecard.source_of(p) == "served"]
            trip["history"], trip["served"] = _side(hist), _side(served)
            trip["recent"] = [_day_row(p, it) for p, it in pairs if p["status"] != "pending"
                              and (p["status"] == "scored" or scorecard.source_of(p) == "served")][:max_days]
            out_trips.append(trip)
            all_pairs += pairs
    finally:
        if conn:
            conn.close()
    n = sum(x["record"]["n"] for x in out_trips)
    kept = sum(x["record"]["kept"] for x in out_trips)
    overall = {"n": n, "kept": kept, "rate": round(kept / n, 3) if n else None, "grade": scorecard.grade(kept, n),
               "trips": len(out_trips), "trips_checked": sum(1 for x in out_trips if x["record"]["n"]), "aim": scorecard.PROMISE_NO_DEADLINE}
    return {"now": now, "overall": overall, "trips": out_trips, "details": _details(all_pairs), "queue": queue,
            "max_tracked": commute.MAX_TRACKED, "max_pins": MAX_PINS, "grade_min_days": scorecard.GRADE_MIN_DAYS,
            "history_days": HISTORY_DAYS, "min_training_days": MIN_TRAINING_DAYS, "score_delay_h": scorecard.SCORE_DELAY_S / 3600}


# ---------- by hand ----------

def _parse_point(s: str) -> dict:
    lat, lon = (float(x) for x in s.split(","))
    return {"lat": lat, "lon": lon}


def main(argv=None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Replay a trip's predictions on the logged history (scorecard backfill).")
    ap.add_argument("--from", dest="origin", required=True, help="lat,lon")
    ap.add_argument("--to", dest="dest", required=True, help="lat,lon")
    ap.add_argument("--time", required=True, help="HH:MM, Madrid time")
    ap.add_argument("--days", default=WEEKDAYS, help="ISO weekdays, e.g. 12345")
    ap.add_argument("--arrive", action="store_true", help="--time is the arrival deadline")
    ap.add_argument("--logger", default=str(config.DB_PATH))
    ap.add_argument("--history-days", type=int, default=HISTORY_DAYS)
    ap.add_argument("--now", help="pretend it is this Madrid time, YYYY-MM-DD HH:MM")
    ap.add_argument("--runs", type=int, default=RUNS)
    ap.add_argument("--store", action="store_true", help="store the replayed days in the scorecard (MADRIDSIM_SCORECARD)")
    a = ap.parse_args(argv)
    o, d = _parse_point(a.origin), _parse_point(a.dest)
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M").replace(tzinfo=commute.TZ).timestamp() if a.now else time.time()
    mode = "arrive" if a.arrive else "depart"
    tk = scorecard.trip_key(o["lat"], o["lon"], d["lat"], d["lon"])
    job = {"trip_key": tk, "days": [int(c) for c in commute._norm_days(a.days)], "skip_holidays": True,
           "at_time": commute._norm_time(a.time), "mode": mode}
    days = plan_days(job, a.logger, None if a.store else Path("/nonexistent/scorecard.sqlite"), now, a.history_days)
    print(f"{tk} {mode} {job['at_time']} days {a.days}: {days['total']} candidate days, {len(days['todo'])} to replay, "
          f"{days['stored']} stored already, skipped {days['skipped'] or '-'}")
    trip = {"from_lat": o["lat"], "from_lon": o["lon"], "to_lat": d["lat"], "to_lon": d["lon"], "mode": mode}
    rows = []
    for day_iso, target in days["todo"]:
        t0 = time.time()
        res = compute_day(a.logger, trip, day_iso, target, a.runs)
        if res["status"] != "ok":
            print(f"  {day_iso}: {res['status']}")
            continue
        it, (_, rp) = res["itineraries"][0], res["outcomes"][0]
        sim = it["sim"]
        line = (f"  {day_iso} {datetime.fromtimestamp(res['depart'], commute.TZ):%H:%M} {it['summary']:<24} "
                f"said p10/p50/p90 {sim['p10']:.1f}/{sim['p50']:.1f}/{sim['p90']:.1f} min"
                + (f", P(on time) {sim['on_time']:.0%}" if sim.get("on_time") is not None else "")
                + f" (fit {res['training_days']} d)  ")
        if rp["outcome"] == "ok":
            p = {"arrive_by": res["request"]["arrive_by"], "depart": res["depart"]}
            row = {"actual_minutes": rp["actual_minutes"], "actual_arrive": rp["actual_arrive"], "hist": json.dumps(sim["histogram"]),
                   "on_time": sim.get("on_time"), "p10": sim["p10"], "p50": sim["p50"], "p90": sim["p90"],
                   "planned_arrive": (it.get("planned") or {}).get("arrive")}
            s = scorecard._scored_row(p, row)
            rows.append(s)
            line += f"took {rp['actual_minutes']:.1f} min -> {'kept' if s['happened'] else 'MISSED'}" + \
                    (" (bus ride at planned time)" if rp.get("emt_ride_planned") else "")
        else:
            line += f"not checkable: {rp['outcome']}"
        print(line + f"  [{time.time() - t0:.0f} s]")
        if a.store:
            print(f"    stored: {store(res)}")
    if rows:
        m = scorecard._metrics(rows)
        print(f"We said {m['said']:.0%} on average; it happened {m['happened']:.0%} (n {m['n']} days). "
              f"p10-p90 coverage {m['coverage']['inside']:.0%}, p50 bias {m['p50_bias_min']['mean']:+.1f} min, Brier {m['brier']} "
              f"over {m['pairs']} deadline pairs")
    else:
        print("No day could be checked.")


if __name__ == "__main__":
    main()
