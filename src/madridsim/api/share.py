"""Share a trip's live ETA: a link that shows the trip on a map, where the traveller probably is now and when they
should arrive.

    POST /api/share                    {itinerary, start?, destination?, source?} -> {token, url, expires_at, ...}
    POST /api/share/{token}/progress   from the iOS app's trip mode: {leg, phase, eta, missed, times, ended?}
    GET  /api/share/{token}            the trip, the best timeline for it now, and the position at `now`
    The viewer page: /static/share.html?t=<token> (web/share.html, built with the web app).

Where the traveller is comes from, best first:
- "app": the phone's own progress (TripSession posts each step, its live re-timed times and "missed it") when it
  is at most PROGRESS_FRESH_S old;
- "live": the plan's times (or the phone's last ones), with the next ride not yet left re-timed to the train the
  live Metro displays / EMT estimates show coming (routing/live.py), as a leave-now plan's first boarding is;
- "plan": the plan's times.
The position is then the point along the leg under way at `now`, by time (walks and rides drawn as planned).

Tokens are 144 random bits (secrets.token_urlsafe(18)). A share expires TTL_AFTER_ARRIVAL_S after the trip's
expected arrival (later progress pushes it on), and never later than MAX_LIFETIME_S after it was made. Stored in
data/shares.sqlite (MADRIDSIM_SHARES overrides): only the trip itself (legs, times, line names, paths), the
destination's name if sent, and the latest progress. No IP address, device or account. The start of the first
walk is cut back by HIDE_START_M so the link doesn't show exactly where the trip began.

The app is only reachable on the tailnet for now, so the link only opens for people on it (`TAILNET_NOTE`).
"""

from __future__ import annotations

import json
import math
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from madridsim import config

router = APIRouter()

TTL_AFTER_ARRIVAL_S = 2 * 3600
MAX_LIFETIME_S = 36 * 3600
MAX_AHEAD_S = 24 * 3600  # a trip starting further ahead than this can't be shared yet
PROGRESS_FRESH_S = 15 * 60
PROGRESS_MIN_GAP_S = 5  # posts closer together than this are acknowledged and dropped
MAX_ACTIVE = 2000
MAX_BODY_BYTES = 600_000
MAX_LEGS = 40
MAX_PATH_POINTS = 1500
HIDE_START_M = 200
LIVE_SHIFT_MIN_S = 30
TIMELINE_CACHE_S = 15
PHASES = ("leave", "walk", "wait", "ride", "change", "bike", "arrived")

TAILNET_NOTE = ("Only people on your Tailscale network (tailnet) can open this link for now.",
                "Por ahora solo pueden abrir este enlace las personas de tu red de Tailscale (tailnet).")

LEG_KEYS = ("type", "kind", "mode", "line", "color", "text_color", "headsign", "direction", "circular", "from", "to",
            "from_stop", "to_stop", "stops", "depart", "arrive", "ready", "seconds", "metres", "via", "headway",
            "wait", "live", "ride_seconds", "bike_metres", "from_station", "to_station", "bikes", "docks", "ride_s")

SCHEMA = """
CREATE TABLE IF NOT EXISTS shares (
    token TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    start_ts REAL NOT NULL,       -- when the trip starts (its legs' times are shifted to it)
    arrive_ts REAL NOT NULL,      -- its expected arrival then
    destination TEXT,             -- the destination's name, as the traveller's app shows it (optional)
    summary TEXT,
    itinerary TEXT NOT NULL,      -- JSON {legs, summary}, trimmed (clean_itinerary)
    source TEXT,                  -- web | app
    progress TEXT,                -- JSON: the latest progress post
    progress_at REAL,
    progress_count INTEGER NOT NULL DEFAULT 0,
    missed_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS shares_expiry ON shares(expires_at);
"""

_lock = threading.Lock()
_timeline_cache: dict[str, tuple[float, dict]] = {}


def default_path() -> Path:
    return Path(os.environ.get("MADRIDSIM_SHARES") or config.DATA_DIR / "shares.sqlite")


def connect(path=None) -> sqlite3.Connection:
    path = Path(path or default_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _db(path=None):
    """A connection that commits (or rolls back) and closes."""
    conn = connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# ---------- what is kept ----------

def _metres(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _path(p) -> list[list[float]]:
    pts = []
    for q in p or []:
        if isinstance(q, (list, tuple)) and len(q) >= 2 and _num(q[0]) is not None and _num(q[1]) is not None:
            if -90 <= q[0] <= 90 and -180 <= q[1] <= 180:
                pts.append([round(float(q[0]), 5), round(float(q[1]), 5)])
    if len(pts) > MAX_PATH_POINTS:  # keep the ends, thin the middle
        step = math.ceil(len(pts) / MAX_PATH_POINTS)
        pts = pts[:1] + pts[1:-1:step] + pts[-1:]
    return pts


def hide_start(path: list[list[float]], metres: float = HIDE_START_M) -> list[list[float]]:
    """The path without its first `metres` (a walk out of someone's door). Keeps at least the last point."""
    if len(path) < 2 or metres <= 0:
        return path
    done = 0.0
    for i in range(1, len(path)):
        step = _metres(path[i - 1], path[i])
        if done + step >= metres:
            f = (metres - done) / step if step > 0 else 1.0
            a, b = path[i - 1], path[i]
            cut = [round(a[0] + (b[0] - a[0]) * f, 5), round(a[1] + (b[1] - a[1]) * f, 5)]
            return [cut] + path[i:]
        done += step
    return path[-1:]


def clean_itinerary(it: dict, hide: bool = True) -> dict:
    """The itinerary as stored: each leg's known fields with plain values, paths rounded to ~1 m and thinned, the
    start of the first walk cut back (hide). Raises ValueError for one that isn't a trip."""
    if not isinstance(it, dict) or not isinstance(it.get("legs"), list) or not it["legs"]:
        raise ValueError("itinerary: a plan option with legs")
    if len(it["legs"]) > MAX_LEGS:
        raise ValueError(f"itinerary: at most {MAX_LEGS} legs")
    legs = []
    for leg in it["legs"]:
        if not isinstance(leg, dict) or leg.get("type") not in ("walk", "ride", "transfer"):
            raise ValueError("itinerary: each leg needs a type (walk, ride or transfer)")
        out = {}
        for k in LEG_KEYS:
            v = leg.get(k)
            if isinstance(v, str):
                out[k] = v[:200]
            elif isinstance(v, bool):
                out[k] = v
            elif _num(v) is not None:
                out[k] = v
        if _num(out.get("depart")) is None or _num(out.get("arrive")) is None:
            raise ValueError("itinerary: each leg needs depart and arrive times")
        out["path"] = _path(leg.get("path"))
        legs.append(out)
    if hide and legs[0]["type"] == "walk" and legs[0].get("from") == "Start":
        legs[0]["path"] = hide_start(legs[0]["path"])
    for a, b in zip(legs, legs[1:]):
        if b["depart"] < a["depart"] - 1:
            raise ValueError("itinerary: legs out of order")
    return {"legs": legs, "summary": str(it.get("summary") or "")[:200]}


def _planned(it: dict) -> tuple[float, float]:
    return it["legs"][0]["depart"], it["legs"][-1]["arrive"]


def _shifted(it: dict, offset: float) -> dict:
    if not offset:
        return it
    legs = []
    for leg in it["legs"]:
        leg = dict(leg)
        for k in ("depart", "arrive", "ready"):
            if _num(leg.get(k)) is not None:
                leg[k] += offset
        legs.append(leg)
    return {**it, "legs": legs}


# ---------- store ----------

def create(body: dict, now: float | None = None, path=None) -> dict:
    """Store a new share; returns its row as a dict (token, expires_at, ...). ValueError for a bad body."""
    now = now or time.time()
    if not isinstance(body, dict):
        raise ValueError("a JSON object")
    it = clean_itinerary(body.get("itinerary"), hide=body.get("hide_start", True) is not False)
    dep, arr = _planned(it)
    start = _num(body.get("start"))
    start = dep if start is None else float(start)
    if start > now + MAX_AHEAD_S:
        raise ValueError("only trips starting within the next day can be shared")
    arrive = arr + (start - dep)
    if arrive < now - TTL_AFTER_ARRIVAL_S:
        raise ValueError("that trip is already over")
    expires = min(max(arrive, now) + TTL_AFTER_ARRIVAL_S, now + MAX_LIFETIME_S)
    dest = body.get("destination")
    dest = dest.strip()[:120] if isinstance(dest, str) and dest.strip() else None
    source = body.get("source") if body.get("source") in ("web", "app") else None
    token = secrets.token_urlsafe(18)
    with _lock, _db(path) as conn:
        conn.execute("DELETE FROM shares WHERE expires_at < ?", (now,))
        if conn.execute("SELECT COUNT(*) FROM shares").fetchone()[0] >= MAX_ACTIVE:
            raise OverflowError("too many shared trips right now; try again later")
        conn.execute("INSERT INTO shares (token, created_at, expires_at, start_ts, arrive_ts, destination, summary,"
                     " itinerary, source) VALUES (?,?,?,?,?,?,?,?,?)",
                     (token, now, expires, start, arrive, dest, it["summary"], json.dumps(it, separators=(",", ":")),
                      source))
    return {"token": token, "created_at": now, "expires_at": expires, "start": start, "arrive": arrive}


def load(token: str, now: float | None = None, path=None) -> dict | None:
    """The share (itinerary decoded, times shifted to its start), or None when unknown or expired."""
    now = now or time.time()
    if not isinstance(token, str) or not (10 <= len(token) <= 64):
        return None
    with _db(path) as conn:
        r = conn.execute("SELECT * FROM shares WHERE token = ?", (token,)).fetchone()
    if r is None or r["expires_at"] < now:
        return None
    d = dict(r)
    it = json.loads(d.pop("itinerary"))
    d["itinerary"] = _shifted(it, d["start_ts"] - _planned(it)[0])
    d["progress"] = json.loads(d["progress"]) if d.get("progress") else None
    return d


def record_progress(token: str, body: dict, now: float | None = None, path=None) -> dict:
    """Keep the phone's latest progress. KeyError: no such share; ValueError: a bad body."""
    now = now or time.time()
    share = load(token, now, path)
    if share is None:
        raise KeyError(token)
    if not isinstance(body, dict):
        raise ValueError("a JSON object")
    n = len(share["itinerary"]["legs"])
    leg = body.get("leg")
    if not isinstance(leg, int) or isinstance(leg, bool) or not (-1 <= leg <= n):
        raise ValueError(f"leg: an index into the trip's {n} legs")
    phase = body.get("phase")
    if phase not in PHASES:
        raise ValueError(f"phase: one of {', '.join(PHASES)}")
    eta = _num(body.get("eta"))
    if eta is None or abs(eta - now) > MAX_AHEAD_S:
        raise ValueError("eta: the expected arrival, unix seconds")
    times = body.get("times")
    if times is not None:
        ok = isinstance(times, list) and len(times) == n and all(
            isinstance(t, (list, tuple)) and len(t) == 2 and _num(t[0]) is not None and _num(t[1]) is not None for t in times)
        if not ok:
            raise ValueError(f"times: [[depart, arrive], ...] for each of the {n} legs")
        times = [[float(a), float(b)] for a, b in times]
    missed = bool(body.get("missed"))
    prog = {"leg": leg, "phase": phase, "eta": float(eta), "missed": missed, "times": times,
            "ended": bool(body.get("ended")), "at": now}
    prev_at = share.get("progress_at") or 0
    if now - prev_at < PROGRESS_MIN_GAP_S and not missed and not prog["ended"]:
        return {"ok": True, "stored": False, "expires_at": share["expires_at"]}
    expires = min(max(share["expires_at"], eta + TTL_AFTER_ARRIVAL_S), share["created_at"] + MAX_LIFETIME_S)
    if prog["ended"]:  # the traveller ended the trip: keep the link a little, as after arriving
        expires = min(expires, max(now, eta) + TTL_AFTER_ARRIVAL_S)
    with _lock, _db(path) as conn:
        conn.execute("UPDATE shares SET progress = ?, progress_at = ?, progress_count = progress_count + 1,"
                     " missed_count = missed_count + ?, expires_at = ? WHERE token = ?",
                     (json.dumps(prog, separators=(",", ":")), now, int(missed), expires, token))
    _timeline_cache.pop(token, None)
    return {"ok": True, "stored": True, "expires_at": expires}


# ---------- where the traveller is ----------

def _live_retime(legs: list[dict], times: list[list[float]], now: float) -> tuple[list[list[float]], list[int]]:
    """Re-time the next ride not yet left (and everything after it) to the vehicle the live data shows coming.
    Returns (times, indices of the legs re-timed live). Any failure leaves the times as they were."""
    nxt = next((i for i, l in enumerate(legs) if l["type"] == "ride" and times[i][0] > now - 30), None)
    if nxt is None:
        return times, []
    leg = legs[nxt]
    if leg.get("mode") not in ("metro", "emt") or not leg.get("from_stop"):
        return times, []
    ready = max(now, times[nxt - 1][1] if nxt > 0 else times[nxt][0])
    if ready - now > 40 * 60:
        return times, []  # too far ahead for the displays to say anything
    dep = _live_departure(leg, ready, now)
    if dep is None:
        return times, []
    shift = dep - times[nxt][0]
    if abs(shift) < LIVE_SHIFT_MIN_S:
        return times, [nxt]
    out = [list(t) for t in times]
    for i in range(nxt, len(out)):
        out[i] = [out[i][0] + shift, out[i][1] + shift]
    return out, [nxt]


_live_cache: dict = {"key": None, "waits": None}


def _live_departure(leg: dict, ready: float, now: float) -> float | None:
    """When the first vehicle of the leg's line the live data shows at its boarding stop leaves after `ready`."""
    try:
        from madridsim.logger import store
        from madridsim.routing.live import live_waits, load_live
        from madridsim.routing.model import get_model
        from madridsim.routing.planner import service_time

        midnight, _ = service_time(now)
        key = (midnight.date(), int(now // 30))
        if _live_cache["key"] != key:
            if not config.DB_PATH.exists():
                return None
            conn = store.connect(readonly=True)
            try:
                data = load_live(conn, now)
            finally:
                conn.close()
            model = get_model(midnight.date())
            _live_cache.update(key=key, model=model, waits=live_waits(model, data, midnight.timestamp()),
                               midnight=midnight.timestamp())
        model, waits, base = _live_cache["model"], _live_cache["waits"], _live_cache["midnight"]
        stop, to = leg["from_stop"], leg.get("to_stop")
        for ri, pos in model.routes_by_stop.get(stop, ()):
            r = model.routes[ri]
            if r.mode != leg.get("mode") or r.line != leg.get("line") or (to and to not in r.stops[pos + 1:]):
                continue
            lw = waits.get((ri, stop))
            if lw is None:
                continue
            dep = lw.departure_after(ready - base)
            if dep is not None:
                return dep + base
    except Exception:  # noqa: BLE001 - the plan's times stand
        return None
    return None


def timeline(share: dict, now: float, live: bool = True) -> dict:
    """The trip's best timing now: {times: [[depart, arrive]] per leg, eta, source, live_legs, progress_age_s}."""
    legs = share["itinerary"]["legs"]
    times = [[l["depart"], l["arrive"]] for l in legs]
    prog = share.get("progress")
    source, age, live_legs = "plan", None, []
    if prog and prog.get("times") and len(prog["times"]) == len(legs):
        times = [list(t) for t in prog["times"]]
        age = now - prog["at"]
        source = "app" if age <= PROGRESS_FRESH_S else "app_stale"
    if source != "app" and live:
        times, live_legs = _live_retime(legs, times, now)
        if live_legs:
            source = "live"
    eta = times[-1][1]
    if prog and source == "app" and _num(prog.get("eta")) is not None:
        eta = prog["eta"]
    return {"times": times, "eta": eta, "source": source, "live_legs": live_legs, "progress_age_s": age}


def _along(path: list, f: float) -> list[float] | None:
    """The point a fraction f of the way along a path (by length)."""
    if not path:
        return None
    if len(path) == 1 or f <= 0:
        return path[0]
    if f >= 1:
        return path[-1]
    seg = [_metres(a, b) for a, b in zip(path, path[1:])]
    goal, done = f * sum(seg), 0.0
    for (a, b), s in zip(zip(path, path[1:]), seg):
        if done + s >= goal:
            g = (goal - done) / s if s > 0 else 0.0
            return [round(a[0] + (b[0] - a[0]) * g, 6), round(a[1] + (b[1] - a[1]) * g, 6)]
        done += s
    return path[-1]


def position(legs: list[dict], times: list[list[float]], now: float) -> dict:
    """Where the traveller probably is at `now`: {status, leg, phase, lat, lon, fraction}. status: upcoming (not
    left yet), underway, arrived. A ride's wait (ready -> depart) is spent at its first stop."""
    if now < times[0][0]:
        p = _along(legs[0].get("path"), 0)
        return {"status": "upcoming", "leg": 0, "phase": "leave", "lat": p and p[0], "lon": p and p[1], "fraction": 0.0}
    if now >= times[-1][1]:
        p = _along(legs[-1].get("path"), 1)
        return {"status": "arrived", "leg": len(legs) - 1, "phase": "arrived", "lat": p and p[0], "lon": p and p[1],
                "fraction": 1.0}
    for i, (leg, (dep, arr)) in enumerate(zip(legs, times)):
        if now < dep:  # between the last leg's end and this one's start: waiting for a ride (or a gap)
            p = _along(leg.get("path"), 0)
            phase = "wait" if leg["type"] == "ride" else _phase(leg)
            return {"status": "underway", "leg": i, "phase": phase, "lat": p and p[0], "lon": p and p[1], "fraction": 0.0}
        if now < arr:
            f = (now - dep) / max(1.0, arr - dep)
            p = _along(leg.get("path"), f)
            return {"status": "underway", "leg": i, "phase": _phase(leg), "lat": p and p[0], "lon": p and p[1],
                    "fraction": round(f, 3)}
    p = _along(legs[-1].get("path"), 1)
    return {"status": "arrived", "leg": len(legs) - 1, "phase": "arrived", "lat": p and p[0], "lon": p and p[1], "fraction": 1.0}


def _phase(leg: dict) -> str:
    if leg["type"] == "ride":
        return "ride"
    if leg["type"] == "transfer":
        return "bike" if leg.get("kind") == "bike" else "change"
    return "walk"


def view(share: dict, now: float | None = None, live: bool = True) -> dict:
    """GET /api/share/{token}'s answer."""
    now = now or time.time()
    tl = timeline(share, now, live)
    prog = share.get("progress")
    out = {
        "token": share["token"], "destination": share.get("destination"), "summary": share.get("summary"),
        "created_at": share["created_at"], "expires_at": share["expires_at"], "now": now,
        "itinerary": share["itinerary"], "timeline": tl,
        "progress": ({k: prog.get(k) for k in ("leg", "phase", "missed", "ended", "at")} if prog else None),
        "missed_count": share.get("missed_count", 0), "tailnet_only": True,
    }
    out["position"] = position_now(out, now)
    return out


def position_now(out: dict, now: float) -> dict:
    """view()'s position at `now`: status "ended" once the traveller ended the trip in the app before arriving."""
    pos = position(out["itinerary"]["legs"], out["timeline"]["times"], now)
    prog = out.get("progress")
    if prog and prog.get("ended") and pos["status"] != "arrived":
        pos["status"] = "ended"
    return pos


# ---------- endpoints ----------

def share_url(request: Request, token: str) -> str:
    """The viewer link on the host the request came in on (the tailnet name behind Tailscale serve)."""
    h = request.headers
    proto = (h.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (h.get("x-forwarded-host") or h.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}/static/share.html?t={token}"


def _lang(request: Request) -> int:
    return 1 if (request.query_params.get("lang") or "").lower().startswith("es") else 0


@router.post("/api/share")
async def create_share(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "that trip is too big to share")
    try:
        body = json.loads(raw or b"{}")
        made = create(body)
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(400, str(e)) from e
    except OverflowError as e:
        raise HTTPException(503, str(e)) from e
    return {**made, "url": share_url(request, made["token"]), "tailnet_only": True, "note": TAILNET_NOTE[_lang(request)]}


@router.post("/api/share/{token}/progress")
async def share_progress(token: str, request: Request):
    raw = await request.body()
    if len(raw) > 50_000:
        raise HTTPException(413, "progress too big")
    try:
        return record_progress(token, json.loads(raw or b"{}"))
    except KeyError:
        raise HTTPException(404, "no such shared trip (or it has expired)") from None
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(400, str(e)) from e


@router.get("/api/share/{token}")
def get_share(token: str, request: Request):
    now = time.time()
    hit = _timeline_cache.get(token)
    if hit and now - hit[0] < TIMELINE_CACHE_S:
        out = dict(hit[1])
    else:
        share = load(token, now)
        if share is None:
            raise HTTPException(404, "This link has expired or doesn't exist")
        out = view(share, now)
        if len(_timeline_cache) > 500:
            _timeline_cache.clear()
        _timeline_cache[token] = (now, out)
    if out["expires_at"] < now:
        _timeline_cache.pop(token, None)
        raise HTTPException(404, "This link has expired or doesn't exist")
    # The position at this request's time (the cached timeline is reused for a few seconds).
    out["position"] = position_now(out, now)
    out["now"] = now
    out["note"] = TAILNET_NOTE[_lang(request)]
    return out
