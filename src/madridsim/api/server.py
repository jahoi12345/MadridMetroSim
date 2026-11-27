"""FastAPI backend for the frontend: network geometry, live boards, logger health, train gaps."""

import gzip
import logging
import os
import threading
import time
from collections import OrderedDict, defaultdict
from contextvars import ContextVar
from datetime import datetime
from functools import lru_cache

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from madridsim import config, i18n
from madridsim.api import reliability
from madridsim.analysis.coverage import coverage as coverage_of
from madridsim.analysis.coverage import coverage_from_db, service_slot
from madridsim.analysis.headways import clean_gaps, stored_arrivals, summarize
from madridsim.analysis import regularity
from madridsim.analysis import scorecard
from madridsim.gtfs.bus_lines import load_bus_lines
from madridsim.gtfs.network import LIVE_LINE_TO_GTFS, gtfs_line, load_exits, load_network, normalize, scheduled_headway
from madridsim.logger import store
from madridsim.logger.metro import board_status, parse_boards
from madridsim.routing import alerts as service_alerts
from madridsim.routing.live import load_live
from madridsim.routing.montecarlo import Distributions
from madridsim.routing.prefs import Prefs
from madridsim.routing.planner import RouteSpecError, evaluate, line_stops, plan, service_time, wants_live
from madridsim.routing.planner import lines as planner_lines
from madridsim.trains import estimate_trains, line_paths, routes_json, station_points

app = FastAPI(title="MadridMetroSim")
_server_log = logging.getLogger("madridsim.server")


def _setup_logging() -> None:
    """Under uvicorn the root logger has no handler, so the madridsim.* INFO lines (scorecard runs, failed
    rebuilds) went nowhere: give the "madridsim" logger one, formatted like uvicorn's own lines. Nothing is
    added when the root logger or "madridsim" already has a handler (a configured app, pytest), so no line
    is written twice."""
    pkg = logging.getLogger("madridsim")
    if pkg.handlers or logging.getLogger().handlers:
        return
    try:
        from uvicorn.logging import DefaultFormatter

        fmt = DefaultFormatter("%(levelprefix)s %(name)s: %(message)s", use_colors=False)
    except ImportError:  # pragma: no cover - uvicorn is how the server runs
        fmt = logging.Formatter("%(levelname)s:     %(name)s: %(message)s")
    handler = logging.StreamHandler()
    handler.setFormatter(fmt)
    pkg.addHandler(handler)
    if pkg.level == logging.NOTSET or pkg.level > logging.INFO:
        pkg.setLevel(logging.INFO)


@app.on_event("startup")
def _startup_logging() -> None:
    _setup_logging()


class _Cache:
    """Answers kept `ttl` seconds, at most `maxsize` of them (the least recently used goes first). Thread-safe:
    endpoints run in a thread pool. `get` returns (stored at, value) or None."""

    def __init__(self, ttl: float, maxsize: int):
        self.ttl, self.maxsize = ttl, maxsize
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._d.get(key)
            if hit is None:
                return None
            if time.time() - hit[0] >= self.ttl:
                del self._d[key]
                return None
            self._d.move_to_end(key)
            return hit

    def put(self, key, value) -> None:
        with self._lock:
            self._d[key] = (time.time(), value)
            self._d.move_to_end(key)
            while len(self._d) > self.maxsize:
                self._d.popitem(last=False)

    def drop(self, pred) -> None:
        with self._lock:
            for k in [k for k in self._d if pred(k)]:
                del self._d[k]

    def clear(self) -> None:
        with self._lock:
            self._d.clear()

    def __len__(self) -> int:
        return len(self._d)

    def __contains__(self, key) -> bool:
        return self.get(key) is not None


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """Browsers must revalidate the page and its scripts, so a code update is never hidden by a cached copy."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response

LIVE_SOURCES = ["metro", "renfe_trip_updates", "renfe_vehicle_positions", "emt"]
# The logger's other feeds (alerts, traffic, weather, events): listed apart as "other_sources", so the top bar's
# live badge keeps judging only the transit feeds above. Each interval is how often that source normally polls
# (traffic_pm follows the file's own ~5 min cadence; events refetch a day after a success).
OTHER_SOURCES = ["emt_alerts", "traffic_pm", "traffic_incidents", "weather", "weather_archive",
                 "events_laliga", "events_ucl", "events_arena", "events_ifema", "bicimad", "bicimad_info"]
INTERVALS = {"metro": config.METRO_INTERVAL, "renfe_trip_updates": config.RENFE_INTERVAL,
             "renfe_vehicle_positions": config.RENFE_INTERVAL, "emt": config.EMT_INTERVAL,
             "emt_alerts": config.EMT_ALERTS_INTERVAL, "traffic_pm": 300,
             "traffic_incidents": config.TRAFFIC_INCIDENTS_INTERVAL, "weather": 3600, "weather_archive": 3600,
             "events_laliga": 86400, "events_ucl": 86400, "events_arena": 86400, "events_ifema": 86400,
             "bicimad": config.BICIMAD_INTERVAL, "bicimad_info": config.BICIMAD_INFO_INTERVAL}
_direct_cache: dict = {"at": 0.0, "boards": []}
_disk_cache: dict = {"at": 0.0, "value": None}


def _db():
    if not config.DB_PATH.exists():
        return None
    return store.connect(readonly=True)


def day_type(ts: float) -> tuple[str, int]:
    """GTFS service day type and seconds-of-service-day; before 04:00 counts as the previous day."""
    dt = datetime.fromtimestamp(ts)
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    if dt.hour < 4:
        dt = datetime.fromtimestamp(ts - 86400)
        secs += 86400
    if dt.date().isoformat() in config.HOLIDAYS:  # public holidays run the Sunday timetable
        return "sunday", secs
    return ("weekday", "weekday", "weekday", "weekday", "friday", "saturday", "sunday")[dt.weekday()], secs


@app.get("/api/network")
def network():
    """Stations (with one point per line, on that line's track) and line geometry. Lines are drawn from
    the same station-to-station segments the train estimates use, so trains sit exactly on them."""
    net = load_network()
    points = station_points()
    paths = line_paths()
    order = lambda l: (l.startswith("ML"), len(l), l)  # noqa: E731
    stations = []
    for s in net.stations.values():
        pts = [{"line": l, "lat": lat, "lon": lon} for l, (lat, lon) in sorted(points.get(s.key, {}).items(), key=lambda kv: order(kv[0]))]
        lat = sum(p["lat"] for p in pts) / len(pts) if pts else s.lat
        lon = sum(p["lon"] for p in pts) / len(pts) if pts else s.lon
        stations.append({"key": s.key, "name": s.name, "lat": lat, "lon": lon, "points": pts,
                         "lines": sorted(s.lines, key=order),
                         "levels": sorted({p.level for p in s.platforms if p.level is not None})})
    return {
        "sources": net.sources,
        "stations": stations,
        "lines": [
            {"name": l.name, "long_name": l.long_name, "color": l.color, "text_color": l.text_color,
             "paths": paths.get(l.name) or l.paths, "has_schedule": l.name in net.scheduled_headways}
            for l in net.lines.values()
        ],
    }


@app.get("/api/exits")
def exits():
    """Every station entrance/exit from the CRTM layers, plus any rejected for bad coordinates."""
    items, rejected = load_exits()
    return {"exits": items, "rejected": rejected}


def _board_json(b: dict, polled_at: float, now: float | None = None) -> dict:
    """Raw display values plus their interpretation at `now` (default: request time; see logger.metro.board_status)."""
    return {
        "line": gtfs_line(b["line"]), "station_key": normalize(b["station_name"]), "station_name": b["station_name"],
        "platform": b["platform"], "destination": b["destination"],
        "next_min": b["next_min"], "following_min": b["following_min"],
        "issued_at": b["issued_at"], "polled_at": polled_at,
        **board_status(b["issued_at"], b["next_min"], b["following_min"], time.time() if now is None else now),
    }


def _latest_boards() -> tuple[str, float, list[dict]]:
    """(source, polled_at, boards): from the logger if it's fresh, else fetched directly (cached one interval)."""
    conn = _db()
    if conn:
        try:
            # Freshness from the polls table: after closing the feed is empty and no board rows update.
            newest = conn.execute("SELECT MAX(polled_at) FROM polls WHERE source='metro' AND ok=1").fetchone()[0]
            if newest and time.time() - newest < 3 * config.METRO_INTERVAL:
                rows = [dict(r) for r in conn.execute("SELECT * FROM metro_latest WHERE polled_at >= ?", (newest - 5,))]
                return "logger", newest, rows
        finally:
            conn.close()
    if time.time() - _direct_cache["at"] > config.METRO_INTERVAL:
        try:
            resp = httpx.get(config.METRO_TELEINDICADORES_URL, timeout=20, headers={"User-Agent": config.USER_AGENT})
            resp.raise_for_status()
            _direct_cache.update(at=time.time(), boards=parse_boards(resp.content))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"Metro feed unavailable: {exc!r}")
    return "direct", _direct_cache["at"], _direct_cache["boards"]


@app.get("/api/live")
def live():
    source, polled_at, boards = _latest_boards()
    return {"source": source, "polled_at": polled_at,
            "boards": [_board_json(b, b.get("polled_at", polled_at)) for b in boards]}


BOARD_HISTORY_S = 3 * 3600  # a display unchanged for longer than this counts as gone


@app.get("/api/boards")
def boards_at(at: float, station: str | None = None):
    """What the platform displays showed at time `at` (for replay), like /api/live. Only board changes are
    stored, so each display's state is its latest row at or before `at`. `logged` is false when the
    logger wasn't running then (no successful poll in the 3 intervals before `at`)."""
    conn = _db()
    if not conn:
        return {"at": at, "logged": False, "boards": []}
    try:
        newest = conn.execute("SELECT MAX(polled_at) FROM polls WHERE source='metro' AND ok=1 AND polled_at <= ?",
                              (at,)).fetchone()[0]
        if not newest or at - newest > 3 * config.METRO_INTERVAL:
            return {"at": at, "logged": False, "boards": []}
        rows = conn.execute(
            """SELECT b.* FROM metro_boards b JOIN (
                 SELECT line, station_code, platform, MAX(polled_at) AS m FROM metro_boards
                 WHERE polled_at <= ? AND polled_at > ? GROUP BY line, station_code, platform) k
               ON b.line = k.line AND b.station_code = k.station_code AND b.platform = k.platform AND b.polled_at = k.m""",
            (at, at - BOARD_HISTORY_S)).fetchall()
    finally:
        conn.close()
    boards = [_board_json(dict(r), r["polled_at"], now=at) for r in rows]
    if station:
        boards = [b for b in boards if b["station_key"] == station]
    return {"at": at, "logged": True, "boards": boards}


# ---------- trains ----------

@app.get("/api/routes")
def routes():
    """Route topology for drawing and placing trains: stations, cumulative times, segment geometry."""
    return {"routes": routes_json()}


@lru_cache(maxsize=1024)
def _raw_boards(raw_path: str) -> list[dict]:
    path = config.DATA_DIR / raw_path
    return parse_boards(gzip.decompress(path.read_bytes())) if path.exists() else []


def _poll_rows(conn, start: float, end: float, limit: int):
    return conn.execute(
        "SELECT polled_at, raw_path FROM polls WHERE source='metro' AND ok=1 AND raw_path IS NOT NULL"
        " AND polled_at BETWEEN ? AND ? ORDER BY polled_at LIMIT ?", (start, end, limit)).fetchall()


@app.get("/api/trains")
def trains_now(at: float | None = None):
    """Estimated train positions now (live), or at the last logged poll at or before `at`."""
    if at is None:
        source, _, boards = _latest_boards()
        now = time.time()
        return {"at": now, "live": True, "source": source, "trains": estimate_trains(boards, now)}
    conn = _db()
    if not conn:
        raise HTTPException(404, "no logged data")
    try:
        row = conn.execute(
            "SELECT polled_at, raw_path FROM polls WHERE source='metro' AND ok=1 AND raw_path IS NOT NULL"
            " AND polled_at <= ? ORDER BY polled_at DESC LIMIT 1", (at,)).fetchone()
    finally:
        conn.close()
    if not row or at - row[0] > 120:
        return {"at": at, "live": False, "trains": [], "gap": True}
    return {"at": row[0], "live": False, "trains": estimate_trains(_raw_boards(row[1]), row[0])}


@app.get("/api/trains/range")
def trains_range(start: float, end: float, limit: int = 240):
    """One snapshot per logged poll in [start, end], for smooth playback."""
    conn = _db()
    if not conn:
        return {"snapshots": []}
    try:
        rows = _poll_rows(conn, start, end, min(limit, 600))
    finally:
        conn.close()
    return {"snapshots": [{"at": t, "trains": estimate_trains(_raw_boards(path), t)} for t, path in rows]}


@app.get("/api/timeline")
def timeline(day: str | None = None):
    """Service days with logged data, and the logged intervals (gaps > 2 min split them) for one day.
    A service day runs 04:00 to 04:00 the next calendar day."""
    conn = _db()
    if not conn:
        return {"days": [], "intervals": []}
    try:
        times = [r[0] for r in conn.execute(
            "SELECT polled_at FROM polls WHERE source='metro' AND ok=1 AND raw_path IS NOT NULL ORDER BY polled_at")]
    finally:
        conn.close()
    days = sorted({service_slot(t)[0].isoformat() for t in times})
    if not days:
        return {"days": [], "intervals": []}
    day = day if day in days else days[-1]
    start = datetime.fromisoformat(f"{day}T04:00:00").timestamp()
    end = start + 86400
    intervals: list[list[float]] = []
    for t in (t for t in times if start <= t < end):
        if intervals and t - intervals[-1][1] <= 120:
            intervals[-1][1] = t
        else:
            intervals.append([t, t])
    return {"days": days, "day": day, "start": start, "end": end, "intervals": intervals}


def _disk_usage() -> dict:
    if time.time() - _disk_cache["at"] < 300 and _disk_cache["value"]:
        return _disk_cache["value"]
    raw = 0
    files = 0
    for root, _, names in os.walk(config.RAW_DIR):
        for n in names:
            raw += os.path.getsize(os.path.join(root, n))
            files += 1
    db = sum(p.stat().st_size for p in config.DATA_DIR.glob("logger.sqlite*"))
    _disk_cache.update(at=time.time(), value={"db_bytes": db, "raw_bytes": raw, "raw_files": files})
    return _disk_cache["value"]


@app.get("/api/status")
def status():
    now = time.time()
    net = load_network()
    out = {"now": now, "sources": [], "tables": {}, "disk": _disk_usage(), "network": net.sources,
           "emt_configured": bool(config.EMT_EMAIL and config.EMT_PASSWORD and config.EMT_STOPS)}
    conn = _db()
    if not conn:
        out["sources"] = [{"source": s, "state": "never"} for s in LIVE_SOURCES]
        out["other_sources"] = [{"source": s, "state": "never"} for s in OTHER_SOURCES]
        return out
    out["sources"] = [_source_status(conn, s, now) for s in LIVE_SOURCES]
    out["other_sources"] = [_source_status(conn, s, now) for s in OTHER_SOURCES]
    for t in ("metro_boards", "renfe_trip_updates", "renfe_vehicle_positions", "emt_arrivals"):
        out["tables"][t] = conn.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {t}").fetchone()[0]
    first = conn.execute("SELECT MIN(polled_at) FROM polls").fetchone()[0]
    out["logging_since"] = first
    conn.close()
    return out


def _source_status(conn, s: str, now: float) -> dict:
    """One feed's state: never polled, stopped (no poll for 4 intervals + a minute), failing (last poll failed) or ok."""
    last = conn.execute("SELECT * FROM polls WHERE source=? ORDER BY polled_at DESC LIMIT 1", (s,)).fetchone()
    last_ok = conn.execute("SELECT polled_at, n_rows, latency_ms FROM polls WHERE source=? AND ok=1 ORDER BY polled_at DESC LIMIT 1", (s,)).fetchone()
    last_err = conn.execute("SELECT polled_at, error FROM polls WHERE source=? AND ok=0 ORDER BY polled_at DESC LIMIT 1", (s,)).fetchone()
    hour = conn.execute("SELECT COUNT(*), COALESCE(SUM(ok),0) FROM polls WHERE source=? AND polled_at>=?", (s, now - 3600)).fetchone()
    day = conn.execute("SELECT COUNT(*), COALESCE(SUM(ok),0) FROM polls WHERE source=? AND polled_at>=?", (s, now - 86400)).fetchone()
    if not last:
        state = "never"
    elif now - last["polled_at"] > 4 * INTERVALS[s] + 60:
        state = "stopped"
    elif not last["ok"]:
        state = "failing"
    else:
        state = "ok"
    return {
        "source": s, "state": state, "interval": INTERVALS[s],
        "last_poll": last["polled_at"] if last else None,
        "last_ok": dict(last_ok) if last_ok else None,
        "last_error": dict(last_err) if last_err else None,
        "polls_1h": hour[0], "ok_1h": hour[1], "polls_24h": day[0], "ok_24h": day[1],
    }


@app.get("/api/coverage")
def coverage():
    """Which (day type, hour) slots have been logged on enough separate days."""
    conn = _db()
    if not conn:
        return coverage_of([])
    try:
        return coverage_from_db(conn)
    finally:
        conn.close()


@app.get("/api/health")
def health(hours: int = 48):
    """Per-source poll success by clock hour (uptime strips) and the Metro feed's last hour of polls (live line)."""
    hours = max(1, min(hours, 24 * 7))
    now = time.time()
    first_hour = int(now // 3600) - hours + 1  # the current, partial hour is the last bucket
    start = first_hour * 3600
    out = {"now": now, "hours": hours, "start": start, "sources": {}, "metro_recent": []}
    conn = _db()
    try:
        names = LIVE_SOURCES + OTHER_SOURCES
        for s in names:
            out["sources"][s] = [{"start": (first_hour + i) * 3600, "polls": 0, "ok": 0} for i in range(hours)]
        if not conn:
            return out
        # One grouped scan over the (source, polled_at) index; empty hours stay at 0 polls.
        rows = conn.execute(
            "SELECT source, CAST(polled_at / 3600 AS INTEGER) AS h, COUNT(*), COALESCE(SUM(ok), 0) FROM polls"
            f" WHERE source IN ({','.join('?' * len(names))}) AND polled_at >= ? GROUP BY source, h", (*names, start))
        for s, h, n, ok in rows:
            i = h - first_hour
            if 0 <= i < hours:
                out["sources"][s][i].update(polls=n, ok=ok)
        out["metro_recent"] = [dict(r) for r in conn.execute(
            "SELECT polled_at AS at, ok, n_rows, latency_ms FROM polls WHERE source='metro' AND polled_at >= ?"
            " ORDER BY polled_at", (now - 3600,))]
        return out
    finally:
        if conn:
            conn.close()


_headway_cache = _Cache(ttl=60, maxsize=256)  # (hours, line): hours is any float, so the keys are unbounded


@app.get("/api/headways")
def headways(hours: float = 24, line: str | None = None):
    """Observed Metro train gaps. Without `line`: one summary per line. With `line`: detail for that line.
    Cached for 60 s: summaries over long windows read every stored departure."""
    key = (hours, line)
    hit = _headway_cache.get(key)
    if hit:
        return hit[1]
    result = _headways(hours, line)
    _headway_cache.put(key, result)
    return result


def _headways(hours: float, line: str | None):
    conn = _db()
    if not conn:
        return {"lines": [], "records": 0}
    live_line = {v: k for k, v in LIVE_LINE_TO_GTFS.items()}.get(line, line) if line else None
    all_arrivals = stored_arrivals(conn, time.time() - hours * 3600, live_line)
    merged = sum(1 for r in all_arrivals if r.get("merged"))
    records = clean_gaps(all_arrivals)
    conn.close()
    net = load_network()
    for r in records:
        r["line"] = gtfs_line(r["line"])
        day, secs = day_type(r["arrived_at"])
        sched = scheduled_headway(net, r["line"], day, secs)
        r["scheduled_s"] = sched
        r["ratio"] = r["headway_s"] / sched if sched else None

    if not line:
        by_line = defaultdict(list)
        for r in records:
            by_line[r["line"]].append(r)
        lines = []
        for name, rs in by_line.items():
            ratios = [r["ratio"] for r in rs if r["ratio"]]
            lines.append({"line": name, **summarize([r["headway_s"] for r in rs]),
                          "ratio_median": summarize(ratios)["median"] if ratios else None})
        lines.sort(key=lambda x: (x["line"].startswith("ML"), len(x["line"]), x["line"]))
        return {"hours": hours, "records": len(records), "merged_excluded": merged, "method": "arrivals", "lines": lines}

    by_station = defaultdict(list)
    for r in records:
        by_station[(normalize(r["station_name"]), r["station_name"], r["destination"])].append(r)
    stations = [{"station_key": k, "station_name": n, "destination": d, **summarize([r["headway_s"] for r in rs])}
                for (k, n, d), rs in by_station.items() if len(rs) >= 3]
    stations.sort(key=lambda s: -s["cv"])
    bins = defaultdict(int)
    for r in records:
        bins[min(int(r["headway_s"] // 30), 59)] += 1
    by_hour = defaultdict(list)
    for r in records:
        by_hour[datetime.fromtimestamp(r["arrived_at"]).hour].append(r)
    hourly = [{"hour": h, **summarize([r["headway_s"] for r in rs]),
               "scheduled_s": next((r["scheduled_s"] for r in rs if r["scheduled_s"]), None)}
              for h, rs in sorted(by_hour.items())]
    return {
        "hours": hours, "line": line, "records": len(records), "merged_excluded": merged, "method": "arrivals",
        "summary": summarize([r["headway_s"] for r in records]) if records else None,
        "histogram": [{"bin_start_s": b * 30, "count": c} for b, c in sorted(bins.items())],
        "hourly": hourly,
        "stations": stations,
    }


# ---------- buses (EMT, logged where EMT credentials are configured) ----------

BUS_FRESH_S = 300  # a bus not reported for this long is dropped from the map (each stop is polled every ~3 min)
NO_ESTIMATE_S = 3600  # EMT reports very large values when it has no estimate


@lru_cache(maxsize=1)
def _emt_stops() -> dict[str, dict]:
    path = config.GTFS_DIR / "emt" / "stops.txt"
    if not path.exists():
        return {}
    import csv

    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["stop_id"]: {"name": r["stop_name"], "lat": float(r["stop_lat"]), "lon": float(r["stop_lon"])}
                for r in csv.DictReader(f)}


@app.get("/api/buses")
def buses():
    """Live EMT buses: each bus's latest GPS position (reported with arrival predictions at the polled stops)
    and each polled stop's latest predictions. Only buses heading to a polled stop are known."""
    now = time.time()
    conn = _db()
    if not conn:
        return {"now": now, "buses": [], "stops": [], "polled_stops": 0}
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT polled_at, stop_id, line, destination, bus_id, estimate_s, distance_m, lat, lon"
            " FROM emt_arrivals WHERE polled_at >= ? ORDER BY polled_at", (now - BUS_FRESH_S,))]
    except Exception:  # noqa: BLE001 - table without position columns yet (logger not upgraded)
        rows = []
    finally:
        conn.close()
    meta = _emt_stops()
    latest_poll: dict[str, float] = {}
    for r in rows:
        latest_poll[r["stop_id"]] = max(latest_poll.get(r["stop_id"], 0), r["polled_at"])
    by_bus: dict[str, dict] = {}
    stops: dict[str, dict] = {}
    for r in rows:
        eta = r["estimate_s"]
        if eta is None or eta > NO_ESTIMATE_S:
            continue
        if r["polled_at"] == latest_poll[r["stop_id"]]:
            m = meta.get(r["stop_id"], {})
            st = stops.setdefault(r["stop_id"], {"id": r["stop_id"], "name": m.get("name", r["stop_id"]),
                                                 "lat": m.get("lat"), "lon": m.get("lon"),
                                                 "polled_at": r["polled_at"], "arrivals": []})
            st["arrivals"].append({"line": r["line"], "destination": r["destination"], "eta_s": eta, "bus": r["bus_id"]})
        if r["bus_id"] and r["lat"] is not None:
            cur = by_bus.get(r["bus_id"])
            # Latest report wins; at the same poll, the stop it's closest to describes it best.
            if cur is None or (r["polled_at"], -eta) > (cur["seen_at"], -cur["eta_s"]):
                by_bus[r["bus_id"]] = {"bus": r["bus_id"], "line": r["line"], "destination": r["destination"],
                                       "lat": r["lat"], "lon": r["lon"], "seen_at": r["polled_at"],
                                       "stop_id": r["stop_id"], "stop_name": meta.get(r["stop_id"], {}).get("name"),
                                       "eta_s": eta, "distance_m": r["distance_m"]}
    for st in stops.values():
        st["arrivals"].sort(key=lambda a: a["eta_s"])
    return {"now": now, "buses": list(by_bus.values()), "stops": [s for s in stops.values() if s["lat"] is not None],
            "polled_stops": len(latest_poll)}


@app.get("/api/bus-lines")
def bus_lines():
    """The EMT bus network as map lines: every line's route in each direction (GTFS shapes, thinned)."""
    return JSONResponse({"lines": load_bus_lines()}, headers={"Cache-Control": "public, max-age=3600"})


# ---------- reliability by mode (Metro is /api/headways above) ----------

_reliability_cache = _Cache(ttl=60, maxsize=256)


def _cached(key: tuple, build):
    """Answers for a minute: a long window reads every logged row."""
    hit = _reliability_cache.get(key)
    if hit:
        return hit[1]
    result = build()
    _reliability_cache.put(key, result)
    return result


@app.get("/api/reliability/buses")
def reliability_buses(hours: float = 24, line: str | None = None):
    """Observed gaps between EMT buses, at the stops the logger polls. Without `line`: one row per line.
    With `line`: that line's detail. Same shapes as /api/headways, plus the timetable ratio in the summary."""
    def build():
        conn = _db()
        try:
            names = {stop: s["name"] for stop, s in _emt_stops().items()}
            return reliability.buses_payload(conn, hours, line, names, time.time())
        finally:
            if conn:
                conn.close()
    return _cached(("buses", hours, line), build)


@app.get("/api/reliability/cercanias")
def reliability_cercanias(hours: float = 24, line: str | None = None):
    """How late Madrid Cercanías trains ran at their stops, against the published timetable (Renfe's feed, as
    read by analysis/delays.py). Without `line`: one row per line. With `line`: that line's detail."""
    def build():
        conn = _db()
        try:
            return reliability.cercanias_payload(conn, hours, line, time.time())
        finally:
            if conn:
                conn.close()
    return _cached(("cercanias", hours, line), build)


_regularity_cache: dict = {}
REGULARITY_TTL_S = 600  # every line of a mode is built at once from days of logs (seconds of work); it changes slowly

_refreshing: dict = {}  # key -> Event set when the build running for it ends
_refresh_failed: dict = {}  # key -> (when the last build failed, seconds to wait before the next try)
_refresh_lock = threading.Lock()
RETRY_FIRST_S, RETRY_MAX_S = 60, 600  # a failed build is retried after 60 s, then 120, 240, ... up to 10 min


def _claim(key):
    """(event, True) when the caller is to build `key` now; (event of the running build, False) when one is
    already running; (None, False) while a failed build's backoff lasts."""
    with _refresh_lock:
        ev = _refreshing.get(key)
        if ev is not None:
            return ev, False
        failed = _refresh_failed.get(key)
        if failed and time.time() - failed[0] < failed[1]:
            return None, False
        ev = _refreshing[key] = threading.Event()
        return ev, True


def _run_claimed(key, ev, work) -> None:
    try:
        work()
    except Exception:
        with _refresh_lock:
            prev = _refresh_failed.get(key)
            wait = min(RETRY_MAX_S, prev[1] * 2) if prev else RETRY_FIRST_S
            _refresh_failed[key] = (time.time(), wait)
        _server_log.exception("rebuilding %s failed; next try in %d s", key, wait)
        raise
    else:
        with _refresh_lock:
            _refresh_failed.pop(key, None)
    finally:
        with _refresh_lock:
            _refreshing.pop(key, None)
        ev.set()


def _refresh_in_background(key, work) -> None:
    """Run `work` in a thread unless a build for `key` is already running (or failed under a minute or so ago:
    RETRY_FIRST_S, doubling). Slow rebuilds (the Monte Carlo calibration, the regularity grids: tens of seconds
    on the server) go here so a request never waits for one once a first value exists; requests keep the
    previous value meanwhile."""
    ev, mine = _claim(key)
    if not mine:
        return

    def run():
        try:
            _run_claimed(key, ev, work)
        except Exception:  # noqa: BLE001 - logged by _run_claimed
            pass

    threading.Thread(target=run, name=f"refresh-{key}", daemon=True).start()


def _build_now(key, work) -> None:
    """A first build a request must wait for: run `work` here, or, when the same build is already running (the
    startup warm-up, another request), wait for that one instead of building it twice. Raises what `work`
    raised; during a failed build's backoff it does nothing (the caller finds no value)."""
    ev, mine = _claim(key)
    if mine:
        _run_claimed(key, ev, work)
    elif ev is not None:
        ev.wait()


def _build_regularity(key) -> None:
    mode, days = key
    now = time.time()
    conn = _db()
    try:
        built = regularity.mode_grids(conn, mode, days, now) if conn else {"since": None, "lines": {}}
    finally:
        if conn:
            conn.close()
    _regularity_cache[key] = (now, built)


@app.get("/api/regularity")
def regularity_grid(mode: str, line: str, days: int = 14):
    """Best and worst times to travel on one line: a (day type x service hour) grid over the last `days` service days,
    built by analysis/regularity.py (gaps for Metro and buses, lateness for Cercanías). Every line of the mode is
    built together and cached for 10 minutes."""
    if mode not in regularity.MIN_CELL_N:
        raise HTTPException(400, f"mode must be one of {', '.join(regularity.MIN_CELL_N)}")
    days = max(1, min(days, 60))
    key = (mode, days)
    if key not in _regularity_cache:
        # first request for this mode: nothing to show yet, so it waits once (with any request already building it)
        _build_now(("regularity", key), lambda: _build_regularity(key))
        if key not in _regularity_cache:
            raise HTTPException(503, "line regularity could not be built; try again in a minute")
    elif time.time() - _regularity_cache[key][0] >= REGULARITY_TTL_S:
        _refresh_in_background(("regularity", key), lambda: _build_regularity(key))
    hit = _regularity_cache[key]
    built = hit[1]
    kind = "lateness" if mode == "cercanias" else "gaps"
    empty = regularity.grid([], kind, regularity.MIN_CELL_N[mode])
    return {"mode": mode, "line": line, "days": days, "since": built["since"], "now": hit[0],
            **built["lines"].get(line, empty)}


# ---------- journey planning ----------

_dists_cache: dict = {"at": 0.0, "value": None}


def _build_distributions() -> None:
    conn = _db()
    try:
        value = Distributions.from_db(conn) if conn else Distributions.default()
    finally:
        if conn:
            conn.close()
    _dists_cache["value"], _dists_cache["at"] = value, time.time()


def _distributions():
    """Monte Carlo parameters calibrated from the logs (refreshed every 10 min). Calibrating takes tens of seconds,
    so only the very first plan waits for it; after that a stale value is served while a thread rebuilds it."""
    if _dists_cache["value"] is None:
        _build_now("distributions", _build_distributions)  # waits for the startup warm-up if it is running
        if _dists_cache["value"] is None:
            raise HTTPException(503, "the Monte Carlo calibration failed; try again in a minute")
    elif time.time() - _dists_cache["at"] > 600:
        _refresh_in_background("distributions", _build_distributions)
    return _dists_cache["value"]


@app.on_event("startup")
def _warm_distributions() -> None:
    # Calibrate as soon as the server starts, so the first plan after a restart usually doesn't wait for it.
    _refresh_in_background("distributions", _build_distributions)


def _live_data(now: float):
    """The logger's current Metro boards and EMT estimates (staleness is judged by routing.live), or None."""
    conn = _db()
    if not conn:
        return None
    try:
        return load_live(conn, now)
    finally:
        conn.close()


_alerts_cache: dict = {}


def _alert_book(start_ts: float):
    """Service alerts and roadworks a plan starting at start_ts may meet (routing/alerts.py), cached a minute
    per 5-minute start."""
    key = int(start_ts // 300)
    hit = _alerts_cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    conn = _db()
    try:
        book = service_alerts.load(conn, start_ts)
    finally:
        if conn:
            conn.close()
    if len(_alerts_cache) > 64:
        _alerts_cache.clear()
    _alerts_cache[key] = (time.time(), book)
    return book


_conditions_cache: dict = {}


def _conditions(start_ts: float):
    """Events, weather and live disruptions for a plan starting at start_ts (routing/conditions.py), cached a
    minute per 5-minute start."""
    from madridsim.routing import conditions

    key = int(start_ts // 300)
    hit = _conditions_cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    conn = _db()
    try:
        c = conditions.load(conn, start_ts, time.time())
    except Exception:  # noqa: BLE001 - a plan never fails for want of its conditions
        _server_log.exception("conditions for %s", start_ts)
        c = conditions.Conditions()
    finally:
        if conn:
            conn.close()
    if len(_conditions_cache) > 64:
        _conditions_cache.clear()
    _conditions_cache[key] = (time.time(), c)
    return c


@app.get("/api/alerts")
def service_alerts_now(at: float | None = None):
    """EMT service alerts in effect at `at` (default now), for the map: {now, emt: [alert, ...]}."""
    now = time.time()
    book = _alert_book(at or now)
    ts = at or now
    emt = [service_alerts.public(a) for a in book.emt if service_alerts.overlaps(a, ts, ts + 1)]
    return {"now": now, "emt": emt}


@app.get("/api/plan")
def plan_journey(from_lat: float, from_lon: float, to_lat: float, to_lon: float,
                 depart: float | None = None, arrive_by: float | None = None, runs: int = 1000,
                 live: bool | None = None, leave_curve: bool = True, walk_speed: str | None = None,
                 fewer_changes: bool = False, less_walking: bool = False, avoid: str | None = None,
                 step_free: bool = False, bicimad: bool = False, lang: str | None = None):
    """Door-to-door itineraries, ranked by reliability (Monte Carlo), with planned times and geometry.
    The first boarding uses live Metro / EMT arrival times (its leg says live: true) when `live` is true, or
    by default when leaving now (no arrive_by, depart within a few minutes of now); `live=false` turns it off.
    Travel preferences (routing/prefs.py; all optional, the defaults plan as before): walk_speed in m/s or
    slow / normal / fast, fewer_changes, less_walking, avoid (comma-separated: bus, cercanias), step_free,
    bicimad (also offer BiciMAD bike legs: routing/bicimad.py).
    lang=es writes the plan's sentences (notes, warnings, alert and step-free texts) in Spanish (madridsim/i18n.py)."""
    with i18n.using(lang):
        result = _plan_journey(from_lat, from_lon, to_lat, to_lon, depart, arrive_by, runs, live, leave_curve, walk_speed,
                               fewer_changes, less_walking, avoid, step_free, bicimad)
        if result.get("assumptions"):
            result["assumptions"] = i18n.notes(result["assumptions"])
    return result


def _plan_journey(from_lat, from_lon, to_lat, to_lon, depart, arrive_by, runs, live, leave_curve, walk_speed,
                  fewer_changes, less_walking, avoid, step_free, bicimad=False):
    runs = max(100, min(runs, 5000))
    prefs = _prefs(walk_speed, fewer_changes, less_walking, avoid, step_free, bicimad)
    now = time.time()
    depart_param = depart  # for the scorecard: the request as sent (depart is replaced below for arrive-by)
    snapshot = _live_data(now) if wants_live(depart or now, now, arrive_by, live) else None
    book = _alert_book(depart or (arrive_by - 2 * 3600 if arrive_by else now))
    cond = _conditions(depart or (arrive_by - 2 * 3600 if arrive_by else now))
    if arrive_by and not depart:
        # Two passes: find options and their 90th-percentile duration, then leave as late as that
        # allows (plus a few minutes' margin) and report each option's chance of arriving in time.
        first = plan(from_lat, from_lon, to_lat, to_lon, arrive_by - 90 * 60, arrive_by=arrive_by, runs=300,
                     dists=_distributions(), live=snapshot, use_live=live, alerts=book, prefs=prefs, conditions=cond)
        if first["itineraries"]:
            p90 = min(it["sim"]["p90"] for it in first["itineraries"])
            depart = arrive_by - (p90 + 3) * 60
        else:
            depart = arrive_by - 90 * 60
    result = plan(from_lat, from_lon, to_lat, to_lon, depart or now, arrive_by=arrive_by,
                  runs=runs, dists=_distributions(), live=snapshot, use_live=live, alerts=book, prefs=prefs,
                  conditions=cond)
    result["leave_by"] = depart if arrive_by else None
    if not any(l["type"] == "ride" for it in result["itineraries"] for l in it["legs"]):
        # Nothing to ride (after the last train, a suburb with no night bus): the last departure that still
        # worked, the next one, and how far you can get tonight (routing/no_service.py).
        from madridsim.routing import no_service
        from madridsim.routing.planner import Probe
        result["no_service"] = no_service.fallback(Probe(from_lat, from_lon, to_lat, to_lon, prefs), result["depart"])
    if arrive_by and leave_curve:
        # When should I leave? The top options' chance of arriving by the deadline for each minute you might
        # leave (each of them gains `leave_curve`), and the latest leave time per target (routing/leave.py).
        from madridsim.routing.leave import leave_curves
        # at the request's walking speed: the same Distributions copy the plan simulated with
        result["leave_curve"] = leave_curves(result, prefs.dists(_distributions()) if prefs else _distributions(), runs=runs)
    _remember_served("plan", {"from_lat": from_lat, "from_lon": from_lon, "to_lat": to_lat, "to_lon": to_lon,
                              "depart": depart_param, "arrive_by": arrive_by, "live": live, "runs": runs,
                              **({"prefs": prefs.public()} if prefs else {})},
                     result["itineraries"], result["depart"], result)
    return result


def _prefs(walk_speed=None, fewer_changes=False, less_walking=False, avoid=None, step_free=False,
           bicimad=False) -> Prefs | None:
    """The request's travel preferences, or None when they are all the defaults."""
    try:
        p = Prefs.from_params(walk_speed, fewer_changes, less_walking, avoid, step_free, bicimad)
    except ValueError:
        raise HTTPException(400, f"walk_speed: a speed in m/s or slow / normal / fast, not {walk_speed!r}")
    return None if p.is_default() else p


def _service_day(ts: float | None):
    return service_time(ts or time.time())[0].date()


@app.get("/api/routing/lines")
def routing_lines(at: float | None = None):
    """Lines running on the service day of `at` (default now), for the route builder."""
    return {"lines": planner_lines(_service_day(at))}


@app.get("/api/routing/line")
def routing_line(mode: str, line: str, at: float | None = None):
    return {"stops": line_stops(_service_day(at), mode, line)}


@app.post("/api/evaluate")
def evaluate_route(body: dict, walk_speed: str | None = None, step_free: bool = False, lang: str | None = None):
    """Time a user-specified journey: {from: {lat, lon}, to: {lat, lon}, depart?, arrive_by?, rides: [...]}.
    Preferences as query parameters (as /api/plan) or in the body's "prefs": walk_speed times the walks, step_free
    labels each walk and change (and warns about those not known to be step-free). lang=es: sentences in Spanish."""
    with i18n.using(lang):
        result = _evaluate_route(body, walk_speed, step_free)
        if result.get("assumptions"):
            result["assumptions"] = i18n.notes(result["assumptions"])
    return result


def _evaluate_route(body: dict, walk_speed: str | None, step_free: bool):
    bp = body.get("prefs") or {}
    if not isinstance(bp, dict):
        raise HTTPException(400, "prefs: an object such as {\"walk_speed\": \"slow\", \"step_free\": true}")
    prefs = _prefs(bp.get("walk_speed", walk_speed), step_free=bool(bp.get("step_free", step_free)))
    try:
        depart = body.get("depart") or (body["arrive_by"] - 60 * 60 if body.get("arrive_by") else time.time())
        if body.get("arrive_by") and body.get("leave_by"):
            depart = body["leave_by"]
        result = evaluate(body["from"]["lat"], body["from"]["lon"], body["to"]["lat"], body["to"]["lon"], depart,
                          body.get("rides") or [], arrive_by=body.get("arrive_by"), dists=_distributions(),
                          alerts=_alert_book(depart), prefs=prefs, conditions=_conditions(depart))
    except (RouteSpecError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    _remember_served("evaluate", {"from_lat": body["from"]["lat"], "from_lon": body["from"]["lon"], "to_lat": body["to"]["lat"],
                                  "to_lon": body["to"]["lon"], "depart": body.get("depart"), "arrive_by": body.get("arrive_by"),
                                  "leave_by": body.get("leave_by"), "rides": body.get("rides"),
                                  **({"prefs": prefs.public()} if prefs else {})},
                     [result["itinerary"]], depart)
    return result


# ---------- prediction scorecard (analysis/scorecard.py) ----------

SCORECARD_EVERY_S = 900  # scoring runs this often in a background thread
SCORECARD_FIRST_S = 120  # ... the first one this long after startup (after the calibration has warmed up)
_log = logging.getLogger("madridsim.scorecard")
_served_as: ContextVar = ContextVar("served_as", default=None)  # {"kind": ...} while the commute loop plans a trip


def _remember_served(kind: str, request: dict, itineraries: list, depart: float, result: dict | None = None) -> None:
    """Store a served plan for the scorecard (data/scorecard.sqlite, written only by this process). A few
    milliseconds; it never fails the request. A tracked commute planned by the background loop (_serve_tracked)
    is stored as kind 'tracked', and learns whether it was stored."""
    box = _served_as.get()
    try:
        plan_id = scorecard.record(box["kind"] if box else kind, request, itineraries, depart,
                                   service_date=(result or {}).get("service_date"), day_type=(result or {}).get("day_type"),
                                   dists_at=_dists_cache["at"] or None, timeout=1.0)
        if box is not None:
            box["plan_id"], box["stored"] = plan_id, True
    except Exception as exc:  # noqa: BLE001
        _log.warning("plan not stored for the scorecard: %r", exc)


def _score_served() -> None:
    try:
        if config.DB_PATH.exists():
            r = scorecard.score_pending(config.DB_PATH)
            if r.get("scored") or r.get("unscorable"):
                _log.info("scorecard run: %s", r)
            _reliability_cache.drop(lambda k: k[0] == "scorecard")  # under the cache's lock: requests insert meanwhile
    except Exception:  # noqa: BLE001 - logged; the next run tries again
        _log.exception("scorecard run failed")
    try:  # trips to replay on the logged history: tracked ones, the most planned ones, newly logged days
        if config.DB_PATH.exists():
            backfill.refresh()
            if any(j["state"] == "queued" for j in backfill.jobs()):
                _backfill.kick()
    except Exception:  # noqa: BLE001
        _log.exception("scorecard backfill refresh failed")


def _scorecard_loop() -> None:
    time.sleep(SCORECARD_FIRST_S)
    while True:
        _refresh_in_background("scorecard", _score_served)
        time.sleep(SCORECARD_EVERY_S)


@app.on_event("startup")
def _start_scoring() -> None:
    # Scoring replays stored plans on the logged data (seconds of work per run). It runs in this process, the
    # only writer of the scorecard file, so the logger process stays a pure poller.
    threading.Thread(target=_scorecard_loop, name="scorecard-loop", daemon=True).start()


@app.get("/api/scorecard")
def scorecard_view(days: float = 30, lang: str | None = None):
    """How the served predictions came out: plans served in the last `days` days, replayed on the logs about
    3 hours after their trip (calibration, p10-p90 coverage, p50 bias, Brier, by mode mix, recent plans)."""
    days = max(0.25, min(days, scorecard.KEEP_DAYS))
    out = _cached(("scorecard", days), lambda: scorecard.report(days=days))
    with i18n.using(lang):  # cached in English; its notes are translated on the way out
        return {**out, "notes": i18n.notes(out.get("notes") or []), "scoring": "scorecard" in _refreshing,
                "backfill": _backfill_queue()}


# ---------- scorecard trips: added by you, replayed on the logged history at once (analysis/backfill.py) ----------

from madridsim.analysis import backfill  # noqa: E402 - kept with the endpoints it serves

# Each day is planned as of then in a one-worker process pool (fitting as of a past day patches process-wide
# state), and stored here; every stored day refreshes the cached scorecard.
_backfill = backfill.Runner(on_change=lambda: _reliability_cache.drop(lambda k: k[0] == "scorecard"))


def _backfill_queue() -> dict:
    js = backfill.jobs()
    return {"queued": sum(j["state"] == "queued" for j in js), "running": sum(j["state"] == "running" for j in js)}


@app.get("/api/scorecard/trips")
def scorecard_trips():
    """The trips on your scorecard (the tracked ones) with their replay on the logged history (progress, and how
    the predictions came out) and how the plans served for them came out."""
    return backfill.trips_view()


@app.post("/api/scorecard/trips")
def scorecard_add_trip(body: dict, lang: str | None = None):
    """Add a trip: {from: {lat, lon, name}, to: {...}, time: "08:30" | "usual", days: [1..7] (default Mon-Fri),
    mode: "depart" | "arrive", label, usual_fallback: "08:15"}. It's tracked (planned at that time every running
    day from now on) and replayed at once on the logged history of the same weekdays and time (in the background:
    poll GET /api/scorecard/trips). 400 on bad input or no usual time known, 409 when MAX_TRACKED are tracked."""
    try:
        with i18n.using(lang):
            out = backfill.add_trip(body.get("from") or {}, body.get("to") or {}, body.get("time"), body.get("days") or [1, 2, 3, 4, 5],
                                    mode=body.get("mode") or "depart", label=body.get("label"),
                                    usual_fallback=body.get("usual_fallback"))
    except ValueError as exc:
        raise HTTPException(409 if isinstance(exc, commute.TrackLimit) else 400, str(exc))
    _backfill.kick()
    return out


@app.delete("/api/scorecard/trips")
def scorecard_remove_trip(trip_key: str):
    """Take a trip off the scorecard: no longer tracked, its replayed history deleted (served plans stay)."""
    out = backfill.remove_trip(trip_key)
    _reliability_cache.drop(lambda k: k[0] == "scorecard")
    return out


@app.post("/api/scorecard/pins")
def scorecard_pin_route(body: dict, lang: str | None = None):
    """Pin a route to a trip on your scorecard, to compare it with our pick day by day: {rides: [{mode, line,
    from_stop, to_stop}, ...], source: "option" (one of our options you'd take) | "own" (a route you built), summary,
    and the trip: trip_key, or from/to (+ time, days, mode, label as POST /api/scorecard/trips, used to add it when
    it isn't on the scorecard yet)}. The route is checked (timed once, as /api/evaluate) and then timed and replayed
    on the trip's stored days in the background, and on every day from now on. Returns {pin, trip, added, job}.
    400 on a bad route or trip, 409 when the trip has MAX_PINS routes (or MAX_TRACKED trips are tracked)."""
    with i18n.using(lang):
        try:
            rides = backfill.clean_rides(body.get("rides"))
            tk = body.get("trip_key")
            if not tk:
                o, d = commute._point(body.get("from") or {}, "from"), commute._point(body.get("to") or {}, "to")
                tk = scorecard.trip_key(o[0], o[1], d[0], d[1])
            trip = next((t for t in commute.tracked() if t["trip_key"] == tk), None)
            added = False
            if trip is None:
                if not body.get("from") or not body.get("to"):
                    raise ValueError(i18n.tr("That trip isn't on your scorecard.", "Ese viaje no está en tu marcador."))
                trip = backfill.add_trip(body["from"], body["to"], body.get("time") or "usual", body.get("days") or [1, 2, 3, 4, 5],
                                         mode=body.get("mode") or "depart", label=body.get("label"),
                                         usual_fallback=body.get("usual_fallback"))["tracked"]
                added = True
            nxt = commute.next_serve(trip, time.time())
            at = (nxt + (commute.ARRIVE_LEAD_S if trip["mode"] == "arrive" else 0)) if nxt else time.time()
            arrive_by = at if trip["mode"] == "arrive" else None
            try:  # is it a route at all (stops on those lines, in that direction)? timed once at the trip's next time
                it = evaluate(trip["from_lat"], trip["from_lon"], trip["to_lat"], trip["to_lon"],
                              at - (commute.ARRIVE_LEAD_S if arrive_by else 0), rides, arrive_by=arrive_by, runs=100,
                              dists=_distributions())["itinerary"]
            except RouteSpecError as exc:
                if added:
                    backfill.remove_trip(tk)
                raise ValueError(str(exc))
            out = backfill.pin_route(tk, rides, source=body.get("source") or "own",
                                     summary=body.get("summary") or it.get("summary"), label=body.get("pin_label"))
        except ValueError as exc:
            raise HTTPException(409 if isinstance(exc, (commute.TrackLimit, backfill.PinLimit)) else 400, str(exc))
    _backfill.kick()
    _reliability_cache.drop(lambda k: k[0] == "scorecard")
    return {**out, "trip": trip, "added": added}


@app.delete("/api/scorecard/pins")
def scorecard_unpin_route(pin_id: int):
    """Take a pinned route off its trip, with its record."""
    return backfill.unpin(pin_id)


def _time_pins_for(trip: dict, plan_id: int, depart: float, arrive_by: float | None) -> None:
    """A tracked trip's pinned routes, timed (as /api/evaluate) at the departure of the day's plan just stored and
    added to it, so they're replayed with it about 3 hours after the trip."""
    for pin in backfill.pins(trip["trip_key"]):
        try:
            it = evaluate(trip["from_lat"], trip["from_lon"], trip["to_lat"], trip["to_lon"], depart, pin["rides"],
                          arrive_by=arrive_by, dists=_distributions())["itinerary"]
            scorecard.attach_pinned(plan_id, pin["id"], {"legs": it["legs"], "summary": it.get("summary"),
                                                         "planned": it.get("planned"), "sim": it["sim"]})
        except RouteSpecError:
            scorecard.attach_pinned(plan_id, pin["id"], None, reason="not_running")
        except Exception as exc:  # noqa: BLE001 - one route mustn't stop the day's plan
            _log.warning("pinned route %s not timed: %r", pin["id"], exc)
            scorecard.attach_pinned(plan_id, pin["id"], None, reason=f"error: {type(exc).__name__}"[:160])


# ---------- your commute report (analysis/commute.py) ----------

from madridsim.analysis import commute  # noqa: E402 - kept with the endpoints it serves

COMMUTE_EVERY_S = 60  # the loop looks for tracked trips due this often
COMMUTE_FIRST_S = 90  # ... first after startup (the calibration warms up meanwhile)


def _serve_tracked(trip: dict, depart: float | None = None, arrive_by: float | None = None) -> str:
    """Plan a tracked trip as /api/plan would for that request (live=false), stored as kind 'tracked'."""
    box = {"kind": "tracked", "plan_id": None, "stored": False}
    token = _served_as.set(box)
    try:
        result = plan_journey(trip["from_lat"], trip["from_lon"], trip["to_lat"], trip["to_lon"], depart=depart,
                              arrive_by=arrive_by, live=False, leave_curve=False)
    finally:
        _served_as.reset(token)
    if not result.get("itineraries"):
        return "no_itineraries"
    if not box["stored"]:
        return "error: not stored"
    if box["plan_id"]:
        _time_pins_for(trip, box["plan_id"], result["depart"], arrive_by)
    return "served" if box["plan_id"] else "deduped"


def _serve_tracked_due() -> None:
    try:
        for r in commute.serve_due(_serve_tracked):
            _log.info("tracked trip planned: %s", r)
    except Exception:  # noqa: BLE001 - logged; the next minute tries again
        _log.exception("tracked trips run failed")


def _commute_loop() -> None:
    time.sleep(COMMUTE_FIRST_S)
    while True:
        _refresh_in_background("commute", _serve_tracked_due)
        time.sleep(COMMUTE_EVERY_S)


@app.on_event("startup")
def _start_commute() -> None:
    threading.Thread(target=_commute_loop, name="commute-loop", daemon=True).start()


def _commute_report(trips: list, days: float):
    try:
        return commute.report(trips, days=days)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/commute")
def commute_report(body: dict, lang: str | None = None):
    """How your saved trips came out day by day. Saved places live in the browser, so it sends them:
    {trips: [{from: {lat, lon, name}, to: {...}, label}], days: 30}. Every tracked trip comes back too."""
    trips = body.get("trips") or []
    if not isinstance(trips, list):
        raise HTTPException(400, "trips must be a list")
    with i18n.using(lang):
        return _commute_report(trips, body.get("days") or 30)


@app.get("/api/commute")
def commute_report_get(trips: str = "", days: float = 30, lang: str | None = None):
    """The same for trips given as lat,lon>lat,lon;lat,lon>lat,lon."""
    try:
        parsed = commute.parse_trips(trips)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    with i18n.using(lang):
        return _commute_report(parsed, days)


@app.post("/api/commute/track")
def commute_track(body: dict, lang: str | None = None):
    """Plan a trip every day at its usual time so it's scored even when you don't open the app:
    {from: {lat, lon, name}, to: {...}, time: "08:15", days: [1..7], mode: "depart" | "arrive", label}."""
    try:
        with i18n.using(lang):
            row = commute.track(body.get("from") or {}, body.get("to") or {}, body.get("time"), body.get("days") or [1, 2, 3, 4, 5],
                                mode=body.get("mode") or "depart", label=body.get("label"),
                                skip_holidays=body.get("skip_holidays", True) is not False)
    except ValueError as exc:
        raise HTTPException(409 if isinstance(exc, commute.TrackLimit) else 400, str(exc))
    return {"tracked": row, "next_serve_at": commute.next_serve(row, time.time()), "max_tracked": commute.MAX_TRACKED}


@app.delete("/api/commute/track")
def commute_untrack(trip_key: str):
    """Stop planning a trip every day (its history stays)."""
    return {"trip_key": trip_key, "removed": commute.untrack(trip_key)}


# ---------- travel-time map ----------

from fastapi import Query as _Query  # noqa: E402 - kept with the endpoint it serves
from fastapi import Request as _Request  # noqa: E402
from fastapi.responses import Response as _Response  # noqa: E402

_reach_cache: dict = {}
_reach_lock = threading.Lock()  # one map at a time: each uses a core for ~0.5 s


@app.get("/api/reach")
def reach_map(request: _Request, lat: float | None = None, lon: float | None = None, station: str | None = None,
              depart: float | None = None, confidence: float = 0.9, max_minutes: float = _Query(45, alias="max")):
    """The travel-time map (routing/reach.py) from a point or a station (its key), leaving at `depart` (default
    now): per grid cell the median and the `confidence` quantile of the door-to-door time in whole minutes, as two
    base64 rasters. Cached per minute of departure; gzipped."""
    import json

    from madridsim.routing import reach

    name = None
    if station:
        st = load_network().stations.get(station)
        if st is None:
            raise HTTPException(404, f"Unknown station {station!r}")
        lat, lon, name = st.lat, st.lon, st.name
    elif lat is None or lon is None:
        raise HTTPException(400, "Give lat and lon, or a station")
    confidence = min(0.99, max(0.5, confidence))
    max_minutes = min(reach.MAX_MINUTES, max(5.0, max_minutes))
    depart = float(int((depart or time.time()) // 60) * 60)
    dists = _distributions()
    key = (round(lat, 5), round(lon, 5), depart, round(confidence, 2), max_minutes, _dists_cache["at"])
    body = _reach_cache.get(key)
    if body is None:
        with _reach_lock:
            body = _reach_cache.get(key)
            if body is None:
                try:
                    out = reach.reach(lat, lon, depart, dists, max_minutes=max_minutes, confidence=confidence)
                except RuntimeError as err:
                    raise HTTPException(503, str(err)) from err
                out["origin"]["name"] = name
                out["origin"]["station"] = station
                body = gzip.compress(json.dumps(out, separators=(",", ":")).encode(), 6)
                if len(_reach_cache) >= 32:
                    _reach_cache.pop(next(iter(_reach_cache)))
                _reach_cache[key] = body
    if "gzip" in request.headers.get("accept-encoding", ""):
        return _Response(body, media_type="application/json", headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return _Response(gzip.decompress(body), media_type="application/json")


@app.on_event("startup")
def _warm_reach() -> None:
    # The map's street walks from every exit: read from disk, or (first run on a machine) computed in the background.
    def work():
        from madridsim.routing import reach
        from madridsim.routing.model import get_model

        reach.egress_table(get_model(_service_day(None)))
    _refresh_in_background("reach-table", work)


_geocode_cache = _Cache(ttl=86400, maxsize=2000)  # query -> addresses; failed lookups aren't kept


@app.get("/api/places")
def places(q: str):
    """Search stations by name (local), then addresses via OpenStreetMap Nominatim (limited to Madrid)."""
    q = q.strip()
    if len(q) < 2:
        return {"results": []}
    key = normalize(q)
    net = load_network()
    results = [{"name": s.name, "detail": "Station", "lat": s.lat, "lon": s.lon, "kind": "station"}
               for s in net.stations.values() if key in s.key][:5]
    hit = _geocode_cache.get(q)
    if hit:
        return {"results": results + hit[1]}
    try:
        resp = httpx.get("https://nominatim.openstreetmap.org/search", timeout=10, headers={"User-Agent": config.USER_AGENT},
                         params={"q": q, "format": "jsonv2", "limit": 6, "viewbox": "-3.95,40.65,-3.45,40.2", "bounded": 1})
        resp.raise_for_status()
        found = [{"name": r.get("name") or r["display_name"].split(",")[0],
                  "detail": ", ".join(r["display_name"].split(", ")[1:3]),
                  "lat": float(r["lat"]), "lon": float(r["lon"]), "kind": "address"} for r in resp.json()]
    except Exception:  # noqa: BLE001 - search still works for stations; not cached, so the next search tries again
        return {"results": results}
    _geocode_cache.put(q, found)
    return {"results": results + found}


@app.get("/")
def index():
    return FileResponse(config.FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=config.FRONTEND_DIR), name="static")

app.include_router(__import__("madridsim.api.carriage_checks", fromlist=["router"]).router)  # checks on the platform
app.include_router(__import__("madridsim.api.share", fromlist=["router"]).router)  # shared live ETA links
app.include_router(__import__("madridsim.api.bicimad", fromlist=["router"]).router)  # BiciMAD stations, live counts
