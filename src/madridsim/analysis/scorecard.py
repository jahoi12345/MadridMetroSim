"""Prediction scorecard: every plan the API serves, checked later against what the logger recorded.

"We said 90% on time; it was on time 87% of the time." The API stores each served plan (`record`): the request,
when it was served, the code and calibration that produced it, and each itinerary's legs (without geometry),
predicted p10/p50/p90, P(on time) and arrival-time histogram, with its rank (0 = shown first). Once the trip is
over and logged (SCORE_DELAY_S after the latest predicted p90 arrival) `score_pending` replays every itinerary on
the logged data with the backtest's replay (`backtest.replay`: the first Metro train logged after you reach the
platform followed station to station, Cercanías with Renfe's reported delays, EMT at the sampled stops) and stores
the arrival that would have happened, or why it can't be known (the replay's reason, "walk_only", "no_logs").
`report` turns the scored plans into the scorecard: the headline promise against what happened, a reliability
diagram, p10-p90 coverage, p50 bias and Brier score, by mode mix, and the recent plans one by one.

Storage: its own SQLite file (default data/scorecard.sqlite, MADRIDSIM_SCORECARD overrides), WAL, written only by
the API process. The logger database is owned by the logger process and the API only opens it read-only; a
second small file keeps the API from contending for the logger's write lock or depending on its migrations,
and SQLite (unlike an append-only log) gives atomic outcome updates, indexed lookups for dedupe and for the
pending queue, and cheap pruning. Plans are kept KEEP_DAYS days and at most MAX_PLANS; identical requests within
DEDUPE_S are stored once. `trip_key` (origin and destination rounded to ~100 m) is indexed so a later "commute
report" can read one trip's history.

What the scorecard measures: the prediction as served (walking spread included) against an outcome in which
walks and changes take their planned time (walking isn't observable), so the observed spread is a little
narrower than a true door-to-door one. Itineraries whose bus ride ran at its planned time (alighting stop not
sampled) are scored but kept out of the metrics, as in the backtest.
"""

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import zlib
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import fmean, median

from madridsim import config

SCORE_DELAY_S = 3 * 3600  # a plan is scored this long after its latest predicted p90 arrival
LOG_MARGIN_S = 3600  # ... when the logger has data up to an hour past that arrival
GIVE_UP_S = 2 * 86400  # still no logs this long after it could have been scored: "no_logs"
DEDUPE_S = 60  # an identical request within this is stored once
KEEP_DAYS = 90
MAX_PLANS = 10000  # ~5 KB each (5 itineraries): ~50-100 MB at the cap
SCORE_BATCH = 400  # plans per scoring run
CHUNK_SPAN_S = 6 * 3600  # one Observed load covers plans departing within this
WINDOW_BEFORE_S = 3600  # logged data loaded before a departure (the replay wants 30 min of evidence)
WINDOW_AFTER_S = 2 * 3600  # ... and after the latest p90 arrival
PROMISE_NO_DEADLINE = 0.9  # without a deadline the plan's promise is "9 in 10 by p90"
BACKFILL_KIND = "backfill"  # served_plans.kind of a plan replayed from history (analysis/backfill.py), never served
TRIP_KINDS = (BACKFILL_KIND, "tracked")  # the plans of a trip on the scorecard: its replayed and its daily-planned days
# A route pinned to a tracked trip (pinned_routes: "I'd take this one" or your own) is timed and replayed next to the
# planner's options on each of the trip's days, stored as one more itinerary of that day's plan at rank PIN_RANK + its id
# (the planner's options keep ranks 0..4, so every reader of rank 0, or of the options, is unchanged).
PIN_RANK = 1000
GRADE_MIN_DAYS = 5  # a trip's promise record is graded once it has this many checked days ...
GRADE_GOOD, GRADE_MIXED = 0.8, 0.6  # ... green from 8 in 10 kept, amber from 6 in 10, red below
RECENT = 40
ITINERARY_COLUMNS = ", ".join(f"i.{c}" for c in (
    "plan_id", "rank", "summary", "mode_mix", "origin", "dest", "live", "planned_depart", "planned_arrive", "p10", "p50",
    "p90", "mean", "on_time", "hist", "outcome", "actual_arrive", "actual_minutes", "observed", "emt_ride_planned", "replay"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS served_plans (
    id INTEGER PRIMARY KEY,
    served_at REAL NOT NULL,
    kind TEXT NOT NULL,               -- 'plan' (/api/plan), 'evaluate' (/api/evaluate), 'tracked' (a tracked trip's daily
                                      -- plan) or 'backfill' (replayed from history, never served: analysis/backfill.py)
    request_key TEXT NOT NULL,        -- hash of the normalised request, for dedupe
    trip_key TEXT NOT NULL,           -- origin>destination rounded to ~100 m (commute history)
    from_lat REAL, from_lon REAL, to_lat REAL, to_lon REAL,
    depart REAL NOT NULL,             -- departure the itineraries were simulated from (leave-by for arrive-by)
    depart_param REAL,                -- the request: depart (NULL = now), arrive_by, live (NULL = default)
    arrive_by REAL,
    live_param INTEGER,
    request TEXT,                     -- the request as JSON (rides of an evaluate)
    service_date TEXT, day_type TEXT,
    code_hash TEXT,                   -- routing/analysis code that produced it (see code_versions)
    dists_at REAL,                    -- when the Monte Carlo calibration it used was built
    n_itineraries INTEGER NOT NULL,
    score_after REAL NOT NULL,        -- latest p90 arrival + SCORE_DELAY_S
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | scored | unscorable (from the first-ranked itinerary)
    reason TEXT,                      -- why unscorable
    scored_at REAL
);
CREATE INDEX IF NOT EXISTS served_plans_request ON served_plans(request_key, served_at);
CREATE INDEX IF NOT EXISTS served_plans_pending ON served_plans(status, score_after);
CREATE INDEX IF NOT EXISTS served_plans_served ON served_plans(served_at);
CREATE INDEX IF NOT EXISTS served_plans_trip ON served_plans(trip_key, served_at);

CREATE TABLE IF NOT EXISTS served_itineraries (
    plan_id INTEGER NOT NULL,
    rank INTEGER NOT NULL,            -- 0 = shown first
    summary TEXT, mode_mix TEXT,
    origin TEXT, dest TEXT,           -- first boarding and last alighting stop names
    live INTEGER,                     -- a leg used live arrivals
    planned_depart REAL, planned_arrive REAL,
    p10 REAL, p50 REAL, p90 REAL, mean REAL,  -- minutes from the plan's depart
    on_time REAL,                     -- P(arrive by arrive_by), NULL without one
    hist TEXT,                        -- JSON {counts, edges}: simulated minutes, for P(on time) at any deadline
    legs BLOB,                        -- zlib(JSON) of the legs without their geometry
    outcome TEXT,                     -- NULL until scored: 'ok' or why it can't be replayed
    actual_arrive REAL, actual_minutes REAL,
    observed REAL,                    -- least share of a ride's scheduled time tracked on logged stations
    emt_ride_planned INTEGER,         -- a bus ride ran at its planned time (not in the metrics)
    replay TEXT,                      -- JSON per-ride outcome
    PRIMARY KEY (plan_id, rank)
);

CREATE TABLE IF NOT EXISTS code_versions (
    code_hash TEXT PRIMARY KEY,
    first_seen REAL NOT NULL,
    fingerprint TEXT NOT NULL         -- JSON: module -> sha1, mtime (backtest.code_fingerprint)
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- Trips planned every day at their usual time so the commute report has a day-by-day history (analysis/commute.py)
CREATE TABLE IF NOT EXISTS tracked_trips (
    id INTEGER PRIMARY KEY,
    trip_key TEXT NOT NULL UNIQUE,    -- as served_plans.trip_key
    from_lat REAL NOT NULL, from_lon REAL NOT NULL, to_lat REAL NOT NULL, to_lon REAL NOT NULL,
    from_name TEXT, to_name TEXT, label TEXT,
    at_time TEXT NOT NULL,            -- 'HH:MM' Madrid time: the departure, or the arrival for mode 'arrive'
    mode TEXT NOT NULL DEFAULT 'depart',  -- depart | arrive
    days TEXT NOT NULL,               -- ISO weekdays it runs, e.g. '12345'
    skip_holidays INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL, updated_at REAL NOT NULL,
    last_served_date TEXT,            -- the Madrid date last planned (once a day at most)
    last_served_at REAL,
    last_status TEXT                  -- served | deduped | no_itineraries | error: ...
);

-- Trips replayed on the logged history (analysis/backfill.py): one job per trip, time and weekdays
CREATE TABLE IF NOT EXISTS backfill_jobs (
    job_key TEXT PRIMARY KEY,         -- trip_key|mode|HH:MM|days
    trip_key TEXT NOT NULL,
    source TEXT NOT NULL,             -- added (to the scorecard) | tracked | auto (a trip planned often)
    from_lat REAL NOT NULL, from_lon REAL NOT NULL, to_lat REAL NOT NULL, to_lon REAL NOT NULL,
    from_name TEXT, to_name TEXT, label TEXT,
    at_time TEXT NOT NULL, mode TEXT NOT NULL, days TEXT NOT NULL, skip_holidays INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL,              -- queued | running | done | error
    days_total INTEGER,               -- days it runs in the window, up to now
    days_todo INTEGER, days_done INTEGER,  -- this run: days to replay, replayed so far
    skipped TEXT,                     -- JSON {reason: days}
    created_at REAL NOT NULL, queued_at REAL, started_at REAL, finished_at REAL,
    logged_until REAL,                -- the logs' end when it last ran
    error TEXT
);
CREATE INDEX IF NOT EXISTS backfill_jobs_trip ON backfill_jobs(trip_key);

-- Routes pinned to a tracked trip (analysis/backfill.py): timed and replayed on each of its days next to the planner's
-- options, as served_itineraries rank PIN_RANK + id of that day's plan. AUTOINCREMENT: an id (so a rank) is never reused.
CREATE TABLE IF NOT EXISTS pinned_routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_key TEXT NOT NULL,           -- as tracked_trips.trip_key
    rides TEXT NOT NULL,              -- JSON [{mode, line, from_stop, to_stop}], as /api/evaluate takes them
    signature TEXT NOT NULL,          -- ride_signature(rides)
    summary TEXT, label TEXT,
    source TEXT NOT NULL,             -- option (a planner's option you'd take) | own (a route you built)
    created_at REAL NOT NULL,
    UNIQUE (trip_key, signature)
);
"""


def default_path() -> Path:
    return Path(os.environ.get("MADRIDSIM_SCORECARD") or config.DATA_DIR / "scorecard.sqlite")


_initialised: set[str] = set()


def connect(path=None, readonly: bool = False, timeout: float = 5.0) -> sqlite3.Connection | None:
    """The scorecard database (created with its schema unless read-only; None when read-only and missing)."""
    path = Path(path or default_path())
    if readonly:
        if not path.exists():
            return None
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=timeout)
    else:
        fresh = str(path) not in _initialised or not path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=timeout)
        conn.execute("PRAGMA synchronous=NORMAL")
        if fresh:  # once per process: WAL is a property of the file, the schema is CREATE IF NOT EXISTS
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            _initialised.add(str(path))
    conn.row_factory = sqlite3.Row
    return conn


_write_lock = threading.Lock()


@lru_cache(maxsize=1)
def code_version() -> tuple[str, str]:
    """(short hash, fingerprint JSON) of the routing and analysis modules (backtest.code_fingerprint)."""
    from madridsim.analysis.backtest import code_fingerprint

    fp = code_fingerprint()
    joined = "|".join(f"{k}:{v['sha1']}" for k, v in sorted(fp.items()))
    return hashlib.sha1(joined.encode()).hexdigest()[:12], json.dumps(fp, sort_keys=True)


# ---------- storing served plans ----------

def _r(x, nd=6):
    return None if x is None else round(float(x), nd)


def request_key(kind: str, request: dict) -> str:
    norm = {k: (_r(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in sorted(request.items())}
    return hashlib.sha1(json.dumps([kind, norm], sort_keys=True, default=str).encode()).hexdigest()[:20]


def trip_key(o_lat, o_lon, d_lat, d_lon) -> str:
    return f"{o_lat:.3f},{o_lon:.3f}>{d_lat:.3f},{d_lon:.3f}"


def compact_legs(legs: list[dict]) -> list[dict]:
    """The legs as served, without geometry (enough to replay and to re-simulate them)."""
    return [{k: v for k, v in leg.items() if k not in ("path", "_live")} for leg in legs]


def ride_signature(legs_or_rides: list[dict]) -> str:
    """Which way a route goes: its rides (mode, line, boarding and alighting stop) in order. The same route the planner
    offers on different days, or the one you pinned, has the same signature."""
    return ">".join(f"{r['mode']}|{r['line']}|{r['from_stop']}|{r['to_stop']}" for r in legs_or_rides
                    if r.get("type", "ride") == "ride")


def rides_of(legs: list[dict]) -> list[dict]:
    """An itinerary's rides as /api/evaluate takes them."""
    return [{k: l[k] for k in ("mode", "line", "from_stop", "to_stop")} for l in legs if l["type"] == "ride"]


def pin_rank(pin_id: int) -> int:
    return PIN_RANK + int(pin_id)


def grade(kept: int, n: int) -> str:
    """The colour of a promise record: grey until GRADE_MIN_DAYS checked days, then green (at least 8 in 10 kept),
    amber (6 or 7 in 10) or red (fewer than 6 in 10)."""
    if n < GRADE_MIN_DAYS:
        return "grey"
    rate = kept / n
    return "green" if rate >= GRADE_GOOD - 1e-9 else "amber" if rate >= GRADE_MIXED - 1e-9 else "red"


def _pack(obj) -> bytes:
    return zlib.compress(json.dumps(obj, separators=(",", ":"), default=float).encode(), 6)


def _unpack(blob):
    return json.loads(zlib.decompress(blob)) if blob else None


def _mode_mix(legs):
    from madridsim.analysis.backtest import mode_mix

    return mode_mix(legs)


def record(kind: str, request: dict, itineraries: list[dict], depart: float, served_at: float | None = None,
           service_date: str | None = None, day_type: str | None = None, dists_at: float | None = None,
           path=None, conn: sqlite3.Connection | None = None, timeout: float = 5.0) -> int | None:
    """Store one served plan; returns its id, or None when an identical request was stored within DEDUPE_S or
    there's nothing to score. `request` holds from_lat/from_lon/to_lat/to_lon plus depart (the parameter, None
    for now), arrive_by, live and, for an evaluate, rides."""
    if not itineraries:
        return None
    served_at = time.time() if served_at is None else float(served_at)
    key = request_key(kind, request)
    code_hash, fingerprint = code_version()
    p90_arrivals = [it["sim"]["arrive_p90"] for it in itineraries if it.get("sim")]
    if not p90_arrivals:
        return None
    rows = []
    for rank, it in enumerate(itineraries):
        legs, sim = it["legs"], it["sim"]
        rides = [l for l in legs if l["type"] == "ride"]
        rows.append((rank, it.get("summary"), _mode_mix(legs), rides[0]["from"] if rides else None,
                     rides[-1]["to"] if rides else None, int(any(l.get("live") for l in legs)),
                     (it.get("planned") or {}).get("depart"), (it.get("planned") or {}).get("arrive"),
                     sim["p10"], sim["p50"], sim["p90"], sim.get("mean"), sim.get("on_time"),
                     json.dumps(sim.get("histogram")) if sim.get("histogram") else None, _pack(compact_legs(legs))))
    own = conn is None
    with _write_lock:
        conn = conn or connect(path, timeout=timeout)
        try:
            if conn.execute("SELECT 1 FROM served_plans WHERE request_key=? AND served_at>? AND served_at<=?",
                            (key, served_at - DEDUPE_S, served_at + DEDUPE_S)).fetchone():
                return None
            with conn:
                conn.execute("INSERT OR IGNORE INTO code_versions VALUES (?, ?, ?)", (code_hash, served_at, fingerprint))
                cur = conn.execute(
                    "INSERT INTO served_plans (served_at, kind, request_key, trip_key, from_lat, from_lon, to_lat, to_lon,"
                    " depart, depart_param, arrive_by, live_param, request, service_date, day_type, code_hash, dists_at,"
                    " n_itineraries, score_after) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (served_at, kind, key, trip_key(request["from_lat"], request["from_lon"], request["to_lat"], request["to_lon"]),
                     request["from_lat"], request["from_lon"], request["to_lat"], request["to_lon"], float(depart),
                     request.get("depart"), request.get("arrive_by"),
                     None if request.get("live") is None else int(bool(request["live"])),
                     json.dumps(request, default=str), service_date, day_type, code_hash, dists_at, len(rows),
                     max(p90_arrivals) + SCORE_DELAY_S))
                plan_id = cur.lastrowid
                conn.executemany(
                    "INSERT INTO served_itineraries (plan_id, rank, summary, mode_mix, origin, dest, live, planned_depart,"
                    " planned_arrive, p10, p50, p90, mean, on_time, hist, legs) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(plan_id, *r) for r in rows])
            if plan_id % 500 == 0:
                prune(conn, served_at)
            return plan_id
        finally:
            if own:
                conn.close()


def attach_pinned(plan_id: int, pin_id: int, itinerary: dict | None, outcome: dict | None = None, reason: str | None = None,
                  path=None, conn: sqlite3.Connection | None = None, timeout: float = 5.0) -> None:
    """Store a pinned route's run on one day's plan, as its itinerary rank PIN_RANK + pin_id: `itinerary` timed by
    /api/evaluate's planner.evaluate at the plan's departure (None when it couldn't be timed that day: `reason`), and
    its replayed `outcome` (replay_itinerary's result) when known, else it's replayed with the plan by score_pending."""
    rank = pin_rank(pin_id)
    own = conn is None
    with _write_lock:
        conn = conn or connect(path, timeout=timeout)
        try:
            with conn:
                if itinerary is None or not itinerary.get("sim"):
                    conn.execute("INSERT OR REPLACE INTO served_itineraries (plan_id, rank, outcome) VALUES (?, ?, ?)",
                                 (plan_id, rank, reason or "not_timed"))
                    return
                legs, sim = itinerary["legs"], itinerary["sim"]
                rides = [l for l in legs if l["type"] == "ride"]
                res = outcome or {}
                conn.execute(
                    "INSERT OR REPLACE INTO served_itineraries (plan_id, rank, summary, mode_mix, origin, dest, live, planned_depart,"
                    " planned_arrive, p10, p50, p90, mean, on_time, hist, legs, outcome, actual_arrive, actual_minutes, observed,"
                    " emt_ride_planned, replay) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (plan_id, rank, itinerary.get("summary"), _mode_mix(legs), rides[0]["from"] if rides else None,
                     rides[-1]["to"] if rides else None, 0, (itinerary.get("planned") or {}).get("depart"),
                     (itinerary.get("planned") or {}).get("arrive"), sim["p10"], sim["p50"], sim["p90"], sim.get("mean"),
                     sim.get("on_time"), json.dumps(sim.get("histogram")) if sim.get("histogram") else None,
                     _pack(compact_legs(legs)), res.get("outcome"), res.get("actual_arrive"), res.get("actual_minutes"),
                     res.get("observed"), res.get("emt_ride_planned"), json.dumps(res["replay"]) if res.get("replay") else None))
                if outcome is None and sim.get("arrive_p90"):  # replayed with the plan: not before this route is over too
                    conn.execute("UPDATE served_plans SET score_after=MAX(score_after, ?) WHERE id=? AND status='pending'",
                                 (sim["arrive_p90"] + SCORE_DELAY_S, plan_id))
        finally:
            if own:
                conn.close()


def prune(conn: sqlite3.Connection, now: float | None = None) -> int:
    """Drop plans older than KEEP_DAYS, then the oldest beyond MAX_PLANS. Returns how many went."""
    now = time.time() if now is None else now
    old = [r[0] for r in conn.execute("SELECT id FROM served_plans WHERE served_at < ?", (now - KEEP_DAYS * 86400,))]
    n = conn.execute("SELECT COUNT(*) FROM served_plans").fetchone()[0] - len(old)
    if n > MAX_PLANS:
        old += [r[0] for r in conn.execute("SELECT id FROM served_plans WHERE served_at >= ? ORDER BY served_at LIMIT ?",
                                           (now - KEEP_DAYS * 86400, n - MAX_PLANS))]
    if old:
        with conn:
            for i in range(0, len(old), 500):
                ids = old[i:i + 500]
                marks = ",".join("?" * len(ids))
                conn.execute(f"DELETE FROM served_itineraries WHERE plan_id IN ({marks})", ids)
                conn.execute(f"DELETE FROM served_plans WHERE id IN ({marks})", ids)
    return len(old)


# ---------- scoring ----------

def replay_itinerary(legs: list[dict], depart: float, obs, model_for=None) -> dict:
    """What would have happened following these legs (backtest.replay), as stored outcome fields."""
    from madridsim.analysis.backtest import replay

    if not any(l["type"] == "ride" for l in legs):
        return {"outcome": "walk_only"}
    model = midnight_ts = None
    try:
        if any(l["type"] == "ride" and l.get("mode") == "cercanias" for l in legs):
            model, midnight_ts = (model_for or _model_for)(depart)  # can fail too (a day's model not buildable)
        rp = replay(legs, depart, obs, model, midnight_ts)
    except Exception as e:  # noqa: BLE001 - one odd itinerary must not stop a run; it's recorded
        return {"outcome": f"error: {type(e).__name__}: {e}"[:160]}
    if rp["status"] != "ok":
        return {"outcome": rp["status"]}
    rides = rp["legs"]
    return {"outcome": "ok", "actual_arrive": float(rp["arrive"]), "actual_minutes": round(float(rp["minutes"]), 2),
            "observed": round(min(l.get("observed", 0.0) for l in rides), 3),
            "emt_ride_planned": int(any(l["mode"] == "emt" and l.get("observed", 0) < 1 for l in rides)),
            "replay": [{k: l.get(k) for k in ("mode", "line", "from", "to", "board", "alight", "wait", "ride",
                                              "planned_wait", "planned_ride", "observed")} for l in rides]}


def _model_for(depart: float):
    from madridsim.routing.model import get_model
    from madridsim.routing.planner import service_time

    midnight, _ = service_time(depart)
    return get_model(midnight.date()), midnight.timestamp()


def _chunks(plans: list) -> list[list]:
    """Plans grouped so one logged-data window covers each group (departures within CHUNK_SPAN_S)."""
    out = []
    for p in sorted(plans, key=lambda p: p["depart"]):
        if out and p["depart"] - out[-1][0]["depart"] <= CHUNK_SPAN_S:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def _set_meta(conn, key, value):
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))


def _get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def store_outcomes(sc: sqlite3.Connection, plan_id: int, outs: list[tuple[int, dict]], now: float) -> str:
    """Write a plan's replayed outcomes ((rank, replay_itinerary result) per itinerary) and its status, from the
    first-ranked one. The caller holds _write_lock and a transaction. Returns the status."""
    for rank, res in outs:
        sc.execute("UPDATE served_itineraries SET outcome=?, actual_arrive=?, actual_minutes=?, observed=?,"
                   " emt_ride_planned=?, replay=? WHERE plan_id=? AND rank=?",
                   (res["outcome"], res.get("actual_arrive"), res.get("actual_minutes"), res.get("observed"),
                    res.get("emt_ride_planned"), json.dumps(res["replay"]) if res.get("replay") else None,
                    plan_id, rank))
    first = dict(outs)[0]["outcome"] if any(r == 0 for r, _ in outs) else "no_itineraries"
    status, reason = ("scored", None) if first == "ok" else ("unscorable", first)
    sc.execute("UPDATE served_plans SET status=?, reason=?, scored_at=? WHERE id=?", (status, reason, now, plan_id))
    return status


def score_pending(logger_db, path=None, now: float | None = None, limit: int = SCORE_BATCH, progress=None,
                  routes=None, model_for=None) -> dict:
    """Replay every stored plan whose trip is over and logged, and store the outcomes. Returns counts."""
    from madridsim.analysis.backtest import Observed
    from madridsim.analysis.delays import madrid_trip_ids

    t_start = time.time()
    now = time.time() if now is None else float(now)
    counts = Counter()
    with _write_lock:
        sc = connect(path)
        counts["pruned"] = prune(sc, now)
    try:
        plans = [dict(r) for r in sc.execute(
            "SELECT id, depart, score_after FROM served_plans WHERE status='pending' AND score_after<=? "
            "ORDER BY score_after LIMIT ?", (now, limit))]
        log = None
        if plans and Path(logger_db).exists():
            log = sqlite3.connect(f"file:{logger_db}?mode=ro", uri=True, timeout=10)
            log.row_factory = sqlite3.Row
        try:
            last_poll = log.execute("SELECT MAX(polled_at) FROM polls WHERE source='metro' AND ok=1").fetchone()[0] if log else None
            ready = []
            for p in plans:
                need = p["score_after"] - SCORE_DELAY_S + LOG_MARGIN_S
                if last_poll is not None and last_poll >= need:
                    ready.append(p)
                elif now - p["score_after"] > GIVE_UP_S:
                    with _write_lock, sc:
                        sc.execute("UPDATE served_plans SET status='unscorable', reason='no_logs', scored_at=? WHERE id=?", (now, p["id"]))
                    counts["unscorable"] += 1
                else:
                    counts["waiting_for_logs"] += 1
            its_by_plan = defaultdict(list)
            for p in ready:
                its_by_plan[p["id"]] = [dict(r) for r in sc.execute(
                    "SELECT rank, legs, p90 FROM served_itineraries WHERE plan_id=? ORDER BY rank", (p["id"],))]
            trip_ids = madrid_trip_ids() if ready else None
            for chunk in _chunks(ready):
                start = min(p["depart"] for p in chunk) - WINDOW_BEFORE_S
                end = max(p["score_after"] - SCORE_DELAY_S for p in chunk) + WINDOW_AFTER_S
                obs = Observed.load(log, start, end, routes=routes, renfe_trip_ids=trip_ids)
                updates = []
                for p in chunk:
                    outs = []
                    for it in its_by_plan[p["id"]]:
                        if not it["legs"]:  # a pinned route that couldn't be timed that day: its reason stays
                            continue
                        res = replay_itinerary(_unpack(it["legs"]), p["depart"], obs, model_for)
                        outs.append((it["rank"], res))
                    updates.append((p, outs))
                with _write_lock, sc:
                    for p, outs in updates:
                        counts[store_outcomes(sc, p["id"], outs, now)] += 1
                if progress:
                    progress(f"scored {len(chunk)} plans departing from {time.strftime('%Y-%m-%d %H:%M', time.localtime(chunk[0]['depart']))}")
                time.sleep(0)  # let request threads in between windows
        finally:
            if log:
                log.close()
        result = {"at": now, "elapsed_s": round(time.time() - t_start, 2), **counts}
        with _write_lock:
            _set_meta(sc, "last_run", result)
        return result
    finally:
        sc.close()


# ---------- the scorecard ----------

def p_by(hist: dict | None, minutes: float) -> float | None:
    """P(simulated trip <= minutes) from the stored histogram (linear within a bin)."""
    if not hist:
        return None
    counts, edges = hist["counts"], hist["edges"]
    total = sum(counts)
    if not total:
        return None
    if minutes <= edges[0]:
        return 0.0
    if minutes >= edges[-1]:
        return 1.0
    acc = 0.0
    for c, lo, hi in zip(counts, edges, edges[1:]):
        if minutes >= hi:
            acc += c
        else:
            acc += c * (minutes - lo) / (hi - lo) if hi > lo else 0
            break
    return min(1.0, max(0.0, acc / total))


def _scored_row(p: dict, it: dict) -> dict:
    """One scored itinerary: its promise, the deadline ladder's (P, happened) pairs, and its errors."""
    from madridsim.analysis.backtest import DEADLINE_OFFSETS_MIN

    actual_min, actual_at = it["actual_minutes"], it["actual_arrive"]
    hist = json.loads(it["hist"]) if it["hist"] else None
    if p["arrive_by"] and it["on_time"] is not None:
        said, happened, promise = it["on_time"], int(actual_at <= p["arrive_by"]), "deadline"
    else:
        said, happened, promise = PROMISE_NO_DEADLINE, int(actual_min <= it["p90"]), "p90"
    pairs = []
    if p["arrive_by"] and it["on_time"] is not None:
        pairs.append((it["on_time"], int(actual_at <= p["arrive_by"])))
    if hist and it["planned_arrive"]:
        for m in DEADLINE_OFFSETS_MIN:
            deadline = it["planned_arrive"] + m * 60
            pb = p_by(hist, (deadline - p["depart"]) / 60)
            if pb is not None:
                pairs.append((pb, int(actual_at <= deadline)))
    return {"said": said, "happened": happened, "promise": promise, "pairs": pairs,
            "inside": it["p10"] <= actual_min <= it["p90"], "below": actual_min < it["p10"], "above": actual_min > it["p90"],
            "err": actual_min - it["p50"]}


def _metrics(rows: list[dict]) -> dict:
    from madridsim.analysis.backtest import brier

    if not rows:
        return {"n": 0}
    pairs = [pr for r in rows for pr in r["pairs"]]
    errs = [r["err"] for r in rows]
    return {
        "n": len(rows),
        "said": round(fmean(r["said"] for r in rows), 3), "happened": round(fmean(r["happened"] for r in rows), 3),
        "brier_promise": brier([(r["said"], r["happened"]) for r in rows]),
        "coverage": {"inside": round(fmean(r["inside"] for r in rows), 3), "below_p10": round(fmean(r["below"] for r in rows), 3),
                     "above_p90": round(fmean(r["above"] for r in rows), 3), "target": 0.8},
        "p50_bias_min": {"mean": round(fmean(errs), 2), "median": round(median(errs), 2)},
        "mae_p50_min": round(fmean(abs(e) for e in errs), 2),
        "pairs": len(pairs), "brier": brier(pairs),
    }


def source_of(p: dict) -> str:
    """'history': replayed from the logs when a trip was added (analysis/backfill.py); 'served': a plan the API served."""
    return "history" if p["kind"] == BACKFILL_KIND else "served"


def _recent_item(p: dict, it: dict | None) -> dict:
    out = {"id": p["id"], "served_at": p["served_at"], "kind": p["kind"], "source": source_of(p), "depart": p["depart"],
           "arrive_by": p["arrive_by"], "status": p["status"], "reason": p["reason"], "n_itineraries": p["n_itineraries"],
           "code_hash": p["code_hash"]}
    if it:
        out.update(summary=it["summary"], mode_mix=it["mode_mix"], origin=it["origin"], dest=it["dest"], live=bool(it["live"]),
                   predicted={"p10": it["p10"], "p50": it["p50"], "p90": it["p90"], "on_time": it["on_time"],
                              "planned_arrive": it["planned_arrive"]},
                   actual_minutes=it["actual_minutes"], actual_arrive=it["actual_arrive"], observed=it["observed"],
                   partly_observed=bool(it["emt_ride_planned"]),
                   replay=json.loads(it["replay"]) if it["replay"] else None)
        if p["status"] == "scored":
            s = _scored_row(p, it)
            out.update(said=s["said"], happened=bool(s["happened"]), promise=s["promise"],
                       within_band=bool(s["inside"]), late_by_min=round(s["err"], 1))
    return out


def report(path=None, days: float = 30, now: float | None = None, conn: sqlite3.Connection | None = None) -> dict:
    """The scorecard of plans served in the last `days` days: what /api/scorecard returns."""
    from madridsim.analysis.backtest import reliability_table

    now = time.time() if now is None else float(now)
    since = now - days * 86400
    own = conn is None
    conn = conn or connect(path, readonly=True)
    out = {"now": now, "days": days, "since": since, "score_delay_h": SCORE_DELAY_S / 3600,
           "counts": {"served": 0, "pending": 0, "scored": 0, "partly_observed": 0, "unscorable": 0, "walk_only": 0,
                      "history": 0, "history_unscorable": 0, "served_scored": 0},
           "unscorable_reasons": {}, "history_unscorable_reasons": {}, "next_score_at": None, "last_run": None,
           "headline": None, "overall": {"n": 0}, "by_source": {"history": {"n": 0}, "served": {"n": 0}},
           "calibration": [], "by_mode_mix": {}, "by_promise": {}, "by_code": [], "recent": [],
           "notes": ["Predictions are scored as served (walking spread included) against a replay of the logged "
                     "vehicles in which walks and changes take their planned time.",
                     "Without a deadline a plan's promise is \"9 in 10 arrive by\" its p90 time; with one, its "
                     "chance of arriving on time.",
                     "Trips from history are planned as of each past day with only the data logged before it (no "
                     "live arrivals), then replayed on what ran that day."]}
    if conn is None:
        return out
    try:
        plans = [dict(r) for r in conn.execute("SELECT * FROM served_plans WHERE served_at >= ? ORDER BY depart DESC, served_at DESC", (since,))]
        first = {r["plan_id"]: dict(r) for r in conn.execute(
            f"SELECT {ITINERARY_COLUMNS} FROM served_itineraries i JOIN served_plans p ON p.id = i.plan_id WHERE p.served_at >= ? AND i.rank = 0",
            (since,))}
        out["last_run"] = _get_meta(conn, "last_run")
    finally:
        if own:
            conn.close()
    # A walk-only plan (e.g. asked for at 5 am, before the Metro opens) has nothing to check: it's counted apart
    # and never listed. Replays from history that couldn't be checked are counted apart too, not listed: they
    # were never shown to anyone.
    walk = [p for p in plans if p["status"] == "unscorable" and p["reason"] == "walk_only"]
    plans = [p for p in plans if not (p["status"] == "unscorable" and p["reason"] == "walk_only")]
    served = [p for p in plans if source_of(p) == "served"]
    history = [p for p in plans if source_of(p) == "history"]
    status = Counter(p["status"] for p in served)
    out["counts"].update(served=len(served), pending=status["pending"], unscorable=status["unscorable"], walk_only=len(walk),
                         history_unscorable=sum(1 for p in history if p["status"] == "unscorable"))
    out["unscorable_reasons"] = dict(Counter(p["reason"] for p in served if p["status"] == "unscorable").most_common())
    out["history_unscorable_reasons"] = dict(Counter(p["reason"] for p in history if p["status"] == "unscorable").most_common())
    pend = [p["score_after"] for p in served if p["status"] == "pending"]
    out["next_score_at"] = min(pend) if pend else None
    rows, by_mix, by_promise, by_code, by_source = [], defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for p in plans:
        it = first.get(p["id"])
        if p["status"] != "scored" or not it:
            continue
        if it["emt_ride_planned"]:
            out["counts"]["partly_observed"] += 1
            continue
        s = _scored_row(p, it)
        rows.append(s)
        by_mix[it["mode_mix"]].append(s)
        by_promise[s["promise"]].append(s)
        by_code[p["code_hash"]].append((p["served_at"], s))
        by_source[source_of(p)].append(s)
    out["counts"].update(scored=len(rows), history=len(by_source["history"]), served_scored=len(by_source["served"]))
    if rows:
        out["overall"] = _metrics(rows)
        out["headline"] = {"n": len(rows), "said": out["overall"]["said"], "happened": out["overall"]["happened"],
                           "history": len(by_source["history"]), "served": len(by_source["served"])}
        out["by_source"] = {k: _metrics(by_source[k]) for k in ("history", "served")}
        out["calibration"] = reliability_table([pr for r in rows for pr in r["pairs"]], bins=10)
        out["by_mode_mix"] = {k: _metrics(v) for k, v in sorted(by_mix.items(), key=lambda kv: -len(kv[1]))}
        out["by_promise"] = {k: _metrics(v) for k, v in by_promise.items()}
        out["by_code"] = [{"code_hash": h, "first_served": min(t for t, _ in v), **_metrics([s for _, s in v])}
                          for h, v in sorted(by_code.items(), key=lambda kv: min(t for t, _ in kv[1]), reverse=True)]
    done = [p for p in plans if p["status"] == "scored" or (p["status"] == "unscorable" and source_of(p) == "served")][:RECENT]
    out["recent"] = [_recent_item(p, first.get(p["id"])) for p in done]
    return out


def _fmt_pct(x):
    return "-" if x is None else f"{x:.0%}"


def text_report(rep: dict) -> str:
    c = rep["counts"]
    L = [f"Scorecard, last {rep['days']:g} days: {c['served']} plans served, {c['scored']} scored "
         f"({c.get('history', 0)} replayed from history), {c['pending']} waiting, {c['unscorable']} not scorable, "
         f"{c['partly_observed']} partly observed (bus ride not tracked), {c.get('walk_only', 0)} walk-only (not listed)"]
    if rep["unscorable_reasons"]:
        L.append("  not scorable: " + ", ".join(f"{k} {v}" for k, v in rep["unscorable_reasons"].items()))
    o = rep["overall"]
    if o.get("n"):
        L.append(f"We said {_fmt_pct(o['said'])} on average; it happened {_fmt_pct(o['happened'])} (n {o['n']}, promise Brier {o['brier_promise']})")
        cv = o["coverage"]
        L.append(f"p10-p90 coverage {_fmt_pct(cv['inside'])} (target 80%): below p10 {_fmt_pct(cv['below_p10'])}, above p90 {_fmt_pct(cv['above_p90'])}")
        L.append(f"p50 bias (actual - p50): mean {o['p50_bias_min']['mean']:+.1f} min, median {o['p50_bias_min']['median']:+.1f}; MAE {o['mae_p50_min']} min")
        L.append(f"Deadline ladder: Brier {o['brier']} over {o['pairs']} pairs")
        for row in rep["calibration"]:
            L.append(f"  P {row['bin']:<8} n {row['n']:>4}  predicted {row['predicted']:.2f}  observed {row['observed']:.2f}")
        for k, m in rep["by_mode_mix"].items():
            L.append(f"  {k:<22} n {m['n']:>3}  said {_fmt_pct(m['said'])} happened {_fmt_pct(m['happened'])}  "
                     f"cover {_fmt_pct(m['coverage']['inside'])}  bias {m['p50_bias_min']['mean']:+.1f}")
    return "\n".join(L)
