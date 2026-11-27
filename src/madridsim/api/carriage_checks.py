"""Carriage checks on the platform: while riding, the route card's carriage advice ("board near the front (car 2 of
6)") asks whether it was right, and these endpoints keep the answers and feed them back into the advice.

    POST /api/carriage/checks         one check (below); answers {"check": <the record>, "status": <judge()>}
    GET  /api/carriage/checks         every check (station= / line= narrow it) and a summary per line and per hint
    GET  /api/carriage/checks/todo    where a check would teach the most (to_check()), best first; limit=

A check says, for one hint (station, line, direction id and target, as carriage.hint() files them: "target_key"):
- verdict "right": what was shown (the car, or the zone where no car was named) is where the way off the platform to
  the target is; "wrong": it isn't; "car": it is at car `car` (1 = the front, the end the train is heading for).
- the hint as shown (car, cars, zone, position, good_range, geometry_source; the car is missing where the advice
  named only a zone, or a check held its car back), what the table says for it now (table_car / table_zone /
  slide_m: kept so a later rebuild can tell what it was judged against), the time, where it came from ("web" or
  "app": the iOS app or ?app) and the web app's version.

Storage: its own SQLite file, data/carriage_checks.sqlite (MADRIDSIM_CARRIAGE_CHECKS overrides). Rollback journal,
not WAL, so the file's mtime changes with every check and readers notice (checks are a handful a day).

Feeding back, now (routing/carriage_advice.py calls status()): judge() compares a hint's checks with what the table
says today. A car reported wrong as often as right is held back (the advice falls back to its zone), and where the
zone is reported wrong too there is no advice; a hint checked right more often than wrong is marked "checked on the
platform". A check only counts against the table row it was made on: once scripts/build_carriage_hints.py is rerun
(with --checks, it moves where trains stop from these checks) and a hint changes, the old checks stop holding it back.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from madridsim import config
from madridsim.routing import carriage, carriage_advice

router = APIRouter()

VERDICTS = ("right", "wrong", "car")
SOURCES = ("web", "app")
ZONES = ("front", "middle", "rear")
SHORT_TRAIN_LINES = {"8", "11", "12"}  # short trains on long platforms: never a car until checks say where they stop

SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,                 -- unix time of the check
    station TEXT NOT NULL,            -- network station key, as carriage_hints.json ("PLAZA DE CASTILLA")
    line TEXT NOT NULL,
    direction TEXT NOT NULL,          -- CRTM branch/sentido ("10a/2")
    target TEXT NOT NULL,             -- the table's target key: exit:<name> | line:X | line:X/<direction id>
    target_name TEXT,
    verdict TEXT NOT NULL,            -- right | wrong | car
    reported_car INTEGER,             -- verdict car: where it really is (1 = front)
    car INTEGER, cars INTEGER, zone TEXT, position REAL, good_range TEXT, geometry_source TEXT,  -- the hint shown
    table_car INTEGER, table_zone TEXT, slide_m REAL,  -- the table's row when the check came in
    source TEXT,                      -- web | app
    app_version TEXT
);
CREATE INDEX IF NOT EXISTS checks_hint ON checks(station, line, direction, target);
"""


def default_path() -> Path:
    return Path(os.environ.get("MADRIDSIM_CARRIAGE_CHECKS") or config.DATA_DIR / "carriage_checks.sqlite")


def connect(path=None, readonly: bool = False) -> sqlite3.Connection | None:
    """The checks database (created with its schema unless read-only; None when read-only and missing)."""
    path = Path(path or default_path())
    if readonly:
        if not path.exists():
            return None
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5)
        conn.executescript(SCHEMA)
    conn.row_factory = sqlite3.Row
    return conn


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["good_range"] = json.loads(d["good_range"]) if d.get("good_range") else None
    return d


def all_checks(path=None, station: str | None = None, line: str | None = None) -> list[dict]:
    """Every check, oldest first (station / line narrow it)."""
    conn = connect(path, readonly=True)
    if conn is None:
        return []
    with conn:
        q, args = "SELECT * FROM checks", []
        where = [(f, v) for f, v in (("station", station and carriage._key(station)), ("line", line)) if v]
        if where:
            q += " WHERE " + " AND ".join(f"{f} = ?" for f, _ in where)
            args = [v for _, v in where]
        return [_row(r) for r in conn.execute(q + " ORDER BY at, id", args)]


# ---------- what the checks say about a hint ----------

def zone_of_car(car: int, cars: int) -> str:
    """The zone ("front", "middle", "rear") car `car` of `cars` is in, by its middle (the table's own thirds)."""
    pos = (car - 0.5) / cars
    return "front" if pos < 1 / 3 else "rear" if pos > 2 / 3 else "middle"


def _says(c: dict, hc: int | None, hz: str, cars: int) -> tuple[bool | None, bool | None]:
    """What one check says about the table's car `hc` (None: no car named) and zone `hz`: (car right?, zone
    right?), None where it says nothing (it was made on a different car or zone: an older table)."""
    if c["verdict"] == "car" and c.get("reported_car"):
        n = int(c["reported_car"])
        return ((n == hc) if hc else None), zone_of_car(n, cars) == hz
    shown_car, shown_zone = c.get("car"), c.get("zone")
    if c["verdict"] == "right":
        if shown_car:
            return (True if shown_car == hc else None), (True if shown_zone == hz else None)
        return None, (True if shown_zone == hz else None)
    if c["verdict"] == "wrong":
        if shown_car:
            return (False if shown_car == hc else None), None
        zone_wrong = shown_zone == hz
        return (False if zone_wrong and hc else None), (False if zone_wrong else None)
    return None, None


def judge(row: dict, checks: list[dict]) -> dict | None:
    """What a hint's checks mean for the table's `row` (its car, cars, zone): None where none of them apply, else
    {"status": "confirmed" (checked right more often than wrong; the car where one is named, else the zone) |
    "zone" (the car was reported wrong at least as often as right: hold it back, advise the zone) | "none" (the
    zone too: no advice), "right", "wrong" (checks for / against what is kept or dropped), "checks" (that applied),
    "last_at" (the latest), "reported_car" (the latest car a check said it is at)}."""
    hc, hz, cars = row.get("car"), row.get("zone"), row.get("cars") or 6
    said = [(c, *_says(c, hc, hz, cars)) for c in checks]
    used = [(c, car, zone) for c, car, zone in said if car is not None or zone is not None]
    if not used:
        return None
    car_r = sum(car is True for _, car, _ in used)
    car_w = sum(car is False for _, car, _ in used)
    zone_r = sum(zone is True for _, _, zone in used)
    zone_w = sum(zone is False for _, _, zone in used)
    zone_bad = zone_w > 0 and zone_w >= zone_r
    if hc and car_w and car_w >= car_r:
        status, right, wrong = ("none" if zone_bad else "zone"), car_r, car_w
    elif zone_bad:
        status, right, wrong = "none", zone_r, zone_w
    elif (car_r > car_w) if hc else (zone_r > zone_w):
        status, right, wrong = "confirmed", (car_r if hc else zone_r), (car_w if hc else zone_w)
    else:  # e.g. only the zone checked right where the table names a car: nothing to change yet
        return None
    reported = [c["reported_car"] for c, _, _ in used if c.get("reported_car")]
    return {"status": status, "right": right, "wrong": wrong, "checks": len(used),
            "last_at": max(c["at"] for c, _, _ in used), "reported_car": reported[-1] if reported else None}


_cache_lock = threading.Lock()
_cache: dict = {"stamp": None, "by_hint": {}}


def _by_hint(path=None) -> dict:
    """Checks per (station, line, direction, target), reread when the file changes."""
    p = Path(path or default_path())
    try:
        st = p.stat()
        stamp = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _cache_lock:
        if _cache["stamp"] != stamp:
            by: dict = {}
            for c in all_checks(p):
                by.setdefault((c["station"], c["line"], c["direction"], c["target"]), []).append(c)
            _cache.update(stamp=stamp, by_hint=by)
        return _cache["by_hint"]


def status(h: dict, path=None) -> dict | None:
    """judge() for a hint as carriage.hint() returns it (station, line, direction, target_key, car, cars, zone)."""
    try:
        checks = _by_hint(path).get((h.get("station"), h.get("line"), h.get("direction"), h.get("target_key")))
    except sqlite3.Error:  # a broken or locked checks file never stops a plan
        return None
    return judge(h, checks) if checks else None


# ---------- recording ----------

def _int(v, lo: int, hi: int) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def record(body: dict, path=None, now: float | None = None) -> dict:
    """Validate one check against the table and store it; the stored record. ValueError on a bad check."""
    station = carriage._key(str(body.get("station") or ""))
    line, did, target = str(body.get("line") or ""), str(body.get("direction") or ""), str(body.get("target") or "")
    entry = carriage.directions(station, line).get(did)
    if entry is None:
        raise ValueError(f"no carriage advice for line {line!r} direction {did!r} at {station!r}")
    row = entry["targets"].get(target)
    if row is None:
        raise ValueError(f"unknown target {target!r} for line {line} {did} at {station}")
    verdict = body.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
    cars = row.get("cars") or entry["train"]["cars"]
    reported = _int(body.get("car"), 1, cars) if verdict == "car" else None
    if verdict == "car" and reported is None:
        raise ValueError(f"car must be 1..{cars}")
    shown = body.get("shown") if isinstance(body.get("shown"), dict) else None
    if shown is None:  # a check on another target than the one shown (or a client that sends nothing): the table's
        shown = {} if verdict == "car" else {"car": row.get("car"), "zone": row["zone"], "position": row["position"],
                                             "good_range": row.get("good_range")}
    gr = shown.get("good_range")
    gr = [float(x) for x in gr[:2]] if isinstance(gr, list) and len(gr) >= 2 and all(
        isinstance(x, (int, float)) and math.isfinite(x) for x in gr[:2]) else None
    pos = shown.get("position")
    rec = {
        "at": float(now if now is not None else time.time()), "station": station, "line": line, "direction": did,
        "target": target, "target_name": str(body.get("target_name") or target.split(":", 1)[1])[:120],
        "verdict": verdict, "reported_car": reported,
        "car": _int(shown.get("car"), 1, cars), "cars": cars,
        "zone": shown.get("zone") if shown.get("zone") in ZONES else None,
        "position": float(pos) if isinstance(pos, (int, float)) and math.isfinite(pos) else None,
        "good_range": json.dumps(gr) if gr else None,
        "geometry_source": entry.get("geometry_source"),
        "table_car": row.get("car"), "table_zone": row["zone"], "slide_m": (row.get("placement") or {}).get("slide_m"),
        "source": body.get("source") if body.get("source") in SOURCES else "web",
        "app_version": str(body.get("version") or "")[:40] or None,
    }
    conn = connect(path)
    with conn:
        cur = conn.execute(f"INSERT INTO checks ({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
        rec["id"] = cur.lastrowid
    conn.close()
    rec["good_range"] = gr
    return rec


# ---------- summaries ----------

def summary(checks: list[dict]) -> dict:
    """Per line (checks, right, wrong, at a car, stations) and per hint (judge() against today's table)."""
    by_line: dict = {}
    by_hint: dict = {}
    for c in checks:
        s = by_line.setdefault(c["line"], {"checks": 0, "right": 0, "wrong": 0, "car": 0, "stations": set()})
        s["checks"] += 1
        s[c["verdict"]] += 1
        s["stations"].add(c["station"])
        by_hint.setdefault((c["station"], c["line"], c["direction"], c["target"]), []).append(c)
    hints = []
    for (station, line, did, target), cs in sorted(by_hint.items()):
        row = carriage.directions(station, line).get(did, {}).get("targets", {}).get(target)
        hints.append({"station": station, "line": line, "direction": did, "target": target, "checks": len(cs),
                      "table_car": row.get("car") if row else None, "table_zone": row["zone"] if row else None,
                      "judged": judge(row, cs) if row else None})
    return {"checks": len(checks),
            "lines": {k: {**v, "stations": sorted(v["stations"])} for k, v in sorted(by_line.items())},
            "hints": hints}


def _station_names() -> dict[str, str]:
    try:
        from madridsim.gtfs.network import load_network
        return {k: s.name for k, s in load_network().stations.items()}
    except Exception:  # noqa: BLE001 - names are a nicety; keys read fine
        return {}


def _target_name(station: str, line: str, did: str, key: str) -> str:
    """'the Princesa exit', 'the change to line 3 towards El Casar'."""
    x = carriage_advice.check_targets(station, line, did, key)[0]
    if x["kind"] == "exit":
        return f"the {x['name']} exit"
    return f"the change to line {x['line']}" + (f" towards {x['towards']}" if x.get("towards") else "")


def to_check(limit: int = 10, path=None) -> list[dict]:
    """Where a check would teach the most, best first: one item per station, line and direction (the train into
    the station). Score = (hints a check could sharpen + a quarter of the advised ones, since each check also
    tells where that line's trains stop) x (1 + slide/30 m: how far the drawing lets the train slide) x 1.5 on a
    drawing (vs a 3D model) x (1 + 0.25 per other line: busy interchanges) x 0.5 at a terminus (either platform)
    x 0.3 once checked. A hint a check could sharpen: advised as a zone only although the train fills the platform
    (its car changes with where the train stops), any advised hint on lines 8, 11 and 12 (short trains: where they
    stop is not known at all), or one not advised only because its zone changes with where the train stops. Only
    where the route card shows at least one hint there (something to check it on)."""
    t = carriage.table()["stations"]
    checked = {(s, l, d) for (s, l, d, _t) in _by_hint(path)}
    names = _station_names()
    out = []
    for station, lines in t.items():
        n_lines = len(lines) + len({k.split(":")[1].split("/")[0] for d in lines.values() for e in d.values()
                                    for k in e["targets"] if k.startswith("line:")} - set(lines))
        for line, dirs in lines.items():
            for did, e in dirs.items():
                rows = e["targets"]
                advised = [(k, r) for k, r in rows.items() if r["advise"]]
                # What the route card shows (carriage_advice.for_ride), so there is something to check there.
                shown = [(k, r) for k, r in advised if (r.get("saving_vs_average_s") or 0) >= carriage_advice.MIN_SAVING_S
                         and r.get("platforms_agree") is not False]
                sharpen = []
                for k, r in rows.items():
                    p = r.get("placement") or {}
                    if r["advise"] and (line in SHORT_TRAIN_LINES or (r.get("car") is None and e["train"]["fills_platform"])):
                        sharpen.append((k, r))
                    elif not r["advise"] and p.get("zone_holds") is False and r["seconds_worst"] - r["seconds_best"] >= 20:
                        sharpen.append((k, r))
                if not shown:
                    continue
                slide = max(((r.get("placement") or {}).get("slide_m") or 0) for r in rows.values())
                drawing = e.get("geometry_source") == "drawing"
                terminus = any(f.startswith("terminus") for f in e.get("flags", []))
                done = (station, line, did) in checked
                score = (len(sharpen) + 0.25 * len(advised)) * (1 + slide / 30) * (1.5 if drawing else 1.0) \
                    * (1 + 0.25 * (n_lines - 1)) * (0.5 if terminus else 1.0) * (0.3 if done else 1.0)
                # What to look for: a hint the card shows, with the biggest saving (easiest to tell right from wrong).
                pick = max(shown, key=lambda kr: kr[1]["saving_s"])
                reasons = []
                if sharpen:
                    reasons.append(f"{len(sharpen)} hint{'s' if len(sharpen) != 1 else ''} a check could sharpen")
                if line in SHORT_TRAIN_LINES:
                    reasons.append("short trains: where they stop on the platform is not known")
                if slide:
                    reasons.append(f"the train could stop anywhere over {slide:.0f} m of the drawn platform")
                reasons.append("hand-drawn platform" if drawing else "3D model")
                if n_lines > 1:
                    reasons.append(f"interchange, {n_lines} lines")
                if terminus:
                    reasons.append("terminus: the train may come in at either platform")
                if done:
                    reasons.append("checked already")
                out.append({"station": station, "station_name": names.get(station, station.title()), "line": line,
                            "direction": did, "towards_name": e["towards_name"],
                            "next_name": names.get(e.get("next"), (e.get("next") or "").title()) or None,
                            "circular": bool(e.get("circular")), "score": round(score, 1),
                            "hints": len(rows), "advised": len(advised), "sharpen": len(sharpen),
                            "slide_m": slide, "geometry_source": e.get("geometry_source"), "reasons": reasons,
                            "look_for": {"target": pick[0], "name": _target_name(station, line, did, pick[0]), "label": pick[1]["label"],
                                         "access_kind": (pick[1].get("access") or {}).get("kind")}})
    out.sort(key=lambda x: (-x["score"], x["station"], x["line"], x["direction"]))
    return out[:limit] if limit else out


# ---------- endpoints ----------

@router.post("/api/carriage/checks")
def add_check(body: dict):
    try:
        rec = record(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    row = carriage.directions(rec["station"], rec["line"])[rec["direction"]]["targets"][rec["target"]]
    return {"check": rec, "status": status({**row, "station": rec["station"], "line": rec["line"],
                                            "direction": rec["direction"], "target_key": rec["target"]})}


@router.get("/api/carriage/checks")
def list_checks(station: str | None = None, line: str | None = None):
    checks = all_checks(station=station, line=line)
    return {"checks": checks, "summary": summary(checks)}


@router.get("/api/carriage/checks/todo")
def checks_todo(limit: int = 10):
    return {"todo": to_check(max(0, min(limit, 500)))}


if __name__ == "__main__":  # uv run python -m madridsim.api.carriage_checks [limit]: the "what to check" list
    import sys
    for i, x in enumerate(to_check(int(sys.argv[1]) if len(sys.argv) > 1 else 10), 1):
        way = f"next stop {x['next_name']}" if x["circular"] else f"towards {x['towards_name']}"
        print(f"{i:2}. {x['station_name']} - line {x['line']} {way} ({x['direction']}), "
              f"score {x['score']}: look for {x['look_for']['name']} ({x['look_for']['label']}); "
              + "; ".join(x["reasons"]))
