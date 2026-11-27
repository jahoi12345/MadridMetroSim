"""Live Metro disruptions from the platform displays: a line stalled or badly slowed in one direction.

A display (metro_boards / metro_latest) says how long until the next train. At a station where trains come every
H minutes (the median gap there at that hour and day class over the last BASELINE_DAYS of logged arrivals,
`baseline`), a countdown longer than max(GAP_FACTOR x H, H + GAP_EXTRA_MIN) is a long gap. One display doing it is
noise (a delayed train, a display that skipped one); a line and direction where at least MIN_STATIONS stations show
a long gap at once is flagged, and only when it holds at PERSIST_OF of the last PERSIST_CHECKS checks a minute apart
(`detect`). A display whose countdown hasn't gone down for STUCK_MIN while its issue time moved on (a train not
moving) counts as a long gap too.

Plans leaving now (within LIVE_WINDOW_S) get it: an option riding a flagged line in the flagged direction through
a flagged station says so on its card and ranks as if it were slower by the excess wait (the longest gap there
less the usual half headway, PENALTY_MIN_MIN to PENALTY_MAX_MIN; `annotate`), and the plan's banner names the line.

Tuning against the logs (`backtest`): docs/features_2026-11.md has the replay over the logged history and its
false-alarm rate. A false alarm is a flagged line where, at most of
the flagged stations, a train in fact arrived within the usual gap (metro_arrivals).
"""

from __future__ import annotations

import sqlite3
import statistics
import time
from collections import defaultdict
from datetime import datetime

from madridsim.gtfs.network import gtfs_line, normalize
from madridsim.i18n import tr

GAP_FACTOR = 2.0
GAP_EXTRA_MIN = 4.0  # backtest 2026-10-23..11-11: 69 flags, 1 false alarm (6.0: 2 flags; 2 stations: 4% false)
MIN_STATIONS = 3
PERSIST_CHECKS, PERSIST_OF, CHECK_STEP_S = 3, 2, 60
BOARD_MAX_AGE_S = 150  # a display's reading at check time t: its latest at most this old
STUCK_MIN = 4.0
BASELINE_DAYS = 7
DEFAULT_HEADWAY_S = 420.0
LIVE_WINDOW_S = 30 * 60
PENALTY_MIN_MIN, PENALTY_MAX_MIN = 5.0, 25.0


def _day_class(ts: float) -> str:
    wd = datetime.fromtimestamp(ts).weekday()
    return "sat" if wd == 5 else "sun" if wd == 6 else "wk"


def baseline(conn, now: float, days: int = BASELINE_DAYS) -> dict:
    """(line, station_code, platform, day class, hour) -> median gap in seconds, from metro_arrivals."""
    try:
        rows = conn.execute(
            "SELECT line, station_code, platform, arrived_at, headway_s FROM metro_arrivals "
            "WHERE arrived_at BETWEEN ? AND ? AND headway_s BETWEEN 60 AND 2400", (now - days * 86400, now)).fetchall()
    except sqlite3.Error:
        return {}
    cells = defaultdict(list)
    for line, code, plat, at, hw in rows:
        d = datetime.fromtimestamp(at)
        cells[(line, code, plat, _day_class(at), d.hour)].append(hw)
    return {k: statistics.median(v) for k, v in cells.items() if len(v) >= 3}


def _usual(base: dict, b: dict, t: float) -> float:
    h = datetime.fromtimestamp(t).hour
    k = (b["line"], b["station_code"], b["platform"], _day_class(t))
    for hh in (h, (h - 1) % 24, (h + 1) % 24):
        if (*k, hh) in base:
            return base[(*k, hh)]
    return DEFAULT_HEADWAY_S


def _wait_s(b: dict, t: float) -> float | None:
    """Seconds until the nearest train at t, from a display reading (countdowns run down from the issue time)."""
    m = b["next_min"] if b.get("next_min") is not None else b.get("following_min")
    if m is None:
        return None
    issued = b.get("issued_at") or b["polled_at"]
    return max(0.0, m * 60 - (t - issued))


def _stuck(history: list[dict]) -> bool:
    """A display showing the same countdown (2 min or more) at every reading for STUCK_MIN while its issue time
    moved on: the train isn't getting closer."""
    mins = [r["next_min"] if r.get("next_min") is not None else r.get("following_min") for r in history]
    if len(history) < 3 or any(m is None for m in mins) or len(set(mins)) != 1 or mins[0] < 2:
        return False
    first, last = history[0], history[-1]
    span = (last.get("issued_at") or last["polled_at"]) - (first.get("issued_at") or first["polled_at"])
    return span >= STUCK_MIN * 60


def check(rows: list[dict], t: float, base: dict) -> dict[tuple, dict]:
    """(line, destination) -> {stations: [(name, wait_min, usual_min)]} of the long gaps at t, flagged lines only.
    rows: metro_boards readings up to t (for "stuck", a few minutes of them)."""
    by_board = defaultdict(list)
    for r in rows:
        if t - BOARD_MAX_AGE_S - STUCK_MIN * 60 <= r["polled_at"] <= t:
            by_board[(r["line"], r["station_code"], r["platform"])].append(r)
    found = defaultdict(list)
    for key, hist in by_board.items():
        hist.sort(key=lambda r: r["polled_at"])
        cur = hist[-1]
        if t - cur["polled_at"] > BOARD_MAX_AGE_S or cur.get("expired"):
            continue
        wait = _wait_s(cur, t)
        usual = _usual(base, cur, t)
        long_gap = wait is not None and wait > max(GAP_FACTOR * usual, usual + GAP_EXTRA_MIN * 60)
        recent = [r for r in hist if r["polled_at"] >= t - STUCK_MIN * 60 - 60]
        if long_gap or _stuck(recent):
            found[(gtfs_line(cur["line"]), cur.get("destination") or "")].append(
                (cur["station_name"], round((wait or 0) / 60, 1), round(usual / 60, 1), cur["station_code"], cur["platform"],
                 cur["line"]))
    return {k: {"stations": v} for k, v in found.items() if len({s[0] for s in v}) >= MIN_STATIONS}


def detect(rows: list[dict], now: float, base: dict) -> list[dict]:
    """Flagged lines at `now` that also held at enough of the previous checks."""
    checks = [check(rows, now - k * CHECK_STEP_S, base) for k in range(PERSIST_CHECKS)]
    out = []
    for key, d in checks[0].items():
        if sum(key in c for c in checks) >= PERSIST_OF:
            st = sorted(d["stations"], key=lambda s: -s[1])
            out.append({"line": key[0], "destination": key[1], "stations": [s[0] for s in st],
                        "worst_wait_min": st[0][1], "usual_min": st[0][2], "at": now,
                        "_boards": [(s[5], s[3], s[4]) for s in st]})
    return out


def _rows(conn, start: float, end: float) -> list[dict]:
    cols = ("line", "station_code", "station_name", "platform", "destination", "next_min", "following_min",
            "issued_at", "polled_at", "expired")
    try:
        got = conn.execute(f"SELECT {', '.join(cols)} FROM metro_boards WHERE polled_at BETWEEN ? AND ?", (start, end)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(zip(cols, r)) for r in got]


_base_cache: dict = {}


def load(conn, start_ts: float, now: float | None = None) -> list[dict]:
    """The disruptions a plan leaving at start_ts meets: only for a plan leaving within LIVE_WINDOW_S of now."""
    now = time.time() if now is None else now
    if conn is None or abs(start_ts - now) > LIVE_WINDOW_S:
        return []
    key = int(now // 3600)
    if _base_cache.get("key") != key:
        _base_cache.update(key=key, base=baseline(conn, now))
    span = (PERSIST_CHECKS - 1) * CHECK_STEP_S + BOARD_MAX_AGE_S + STUCK_MIN * 60 + 60
    out = detect(_rows(conn, now - span, now), now, _base_cache["base"])
    for d in out:
        d.pop("_boards", None)
    return out


# ---------- on plans ----------

def _places(name: str | None) -> set[str]:
    return {w for w in normalize(name or "").split() if len(w) > 2}


def _direction_matches(d: dict, leg: dict) -> bool:
    want = _places(d["destination"])
    return bool(want & (_places(leg.get("headsign")) | _places(leg.get("direction"))))


UPSTREAM_STOPS = 3  # a long wait this many stations before yours reaches you too (the gap travels down the line)


def _ride_names(model, leg) -> set[str]:
    """The stations whose long waits concern a ride: its own, and UPSTREAM_STOPS before where you board."""
    for ri, pos in model.routes_by_stop.get(leg["from_stop"], ()):
        r = model.routes[ri]
        if r.mode == leg["mode"] and r.line == leg["line"] and leg["to_stop"] in r.stops[pos + 1:]:
            j = r.stops.index(leg["to_stop"], pos + 1)
            return {normalize(model.stops[s].name) for s in r.stops[max(0, pos - UPSTREAM_STOPS):j + 1] if s in model.stops}
    return {normalize(leg["from"]), normalize(leg["to"])}


def annotate(it: dict, disruptions: list[dict], model) -> dict:
    """it["disruption"] and the ranking penalty when an option rides a flagged line and direction through one of
    its flagged stations."""
    if not disruptions:
        return it
    worst = None
    for l in it["legs"]:
        if l["type"] != "ride" or l["mode"] != "metro":
            continue
        for d in disruptions:
            if d["line"] != l["line"] or not _direction_matches(d, l):
                continue
            hit = [s for s in d["stations"] if normalize(s) in _ride_names(model, l)]
            if not hit:
                continue
            pen = min(PENALTY_MAX_MIN, max(PENALTY_MIN_MIN, d["worst_wait_min"] - d["usual_min"] / 2))
            if worst is None or pen > worst["penalty_min"]:
                worst = {"line": d["line"], "destination": d["destination"], "stations": hit,
                         "worst_wait_min": d["worst_wait_min"], "usual_min": d["usual_min"], "penalty_min": round(pen, 1)}
    if worst:
        it["disruption"] = worst
        it["context_penalty_min"] = it.get("context_penalty_min", 0) + worst["penalty_min"]
        it.setdefault("context_reasons", []).append("disruption")
    return it


def service_notes(itineraries: list[dict], disruptions: list[dict]) -> list[dict]:
    met = {(it["disruption"]["line"], it["disruption"]["destination"]) for it in itineraries if it.get("disruption")}
    out = []
    for d in disruptions:
        if (d["line"], d["destination"]) not in met:
            continue
        st = ", ".join(d["stations"][:3])
        out.append({"kind": "disruption", "line": d["line"], "destination": d["destination"],
                    "text": tr(f"Line {d['line']} towards {d['destination']} looks disrupted: the displays show "
                               f"{d['worst_wait_min']:.0f} min to the next train at {st} (usually every "
                               f"{d['usual_min']:.0f} min); options avoiding it rank higher",
                               f"La línea {d['line']} hacia {d['destination']} parece tener incidencias: los paneles "
                               f"marcan {d['worst_wait_min']:.0f} min para el próximo tren en {st} (normalmente cada "
                               f"{d['usual_min']:.0f} min); las opciones que la evitan quedan más arriba")})
    return out


# ---------- tuning against the logs ----------

def backtest(conn, start: float, end: float, step_s: float = 600, hours: tuple[int, int] = (7, 23)) -> dict:
    """Replay `detect` every step_s over [start, end) within service hours, and judge each flagged line against
    the logged arrivals: at each flagged display, the time until the next logged arrival after the check. A flag
    is confirmed when at most of its displays (with a logged arrival within the hour) that wait was itself long
    (> max(1.5 x usual, usual + 3 min)); a false alarm when at most of them a train came within that. Returns
    {checks, flags, confirmed, false_alarms, unknown, false_alarm_rate, examples}."""
    base = baseline(conn, end, days=max(BASELINE_DAYS, int((end - start) / 86400) + 1))
    out = {"checks": 0, "flags": 0, "confirmed": 0, "false_alarms": 0, "unknown": 0, "examples": []}
    span = (PERSIST_CHECKS - 1) * CHECK_STEP_S + BOARD_MAX_AGE_S + STUCK_MIN * 60 + 60
    t = start
    while t < end:
        if hours[0] <= datetime.fromtimestamp(t).hour < hours[1]:
            out["checks"] += 1
            for d in detect(_rows(conn, t - span, t), t, base):
                out["flags"] += 1
                good = bad = 0
                for live_line, code, plat in d["_boards"]:
                    nxt = conn.execute("SELECT MIN(arrived_at) FROM metro_arrivals WHERE line = ? AND station_code = ? "
                                       "AND platform = ? AND arrived_at > ? AND arrived_at < ?",
                                       (live_line, code, plat, t - 30, t + 3600)).fetchone()[0]
                    if nxt is None:
                        continue
                    usual = _usual(base, {"line": live_line, "station_code": code, "platform": plat}, t)
                    if nxt - t > max(1.5 * usual, usual + 180):
                        good += 1
                    else:
                        bad += 1
                if good + bad == 0:
                    out["unknown"] += 1
                elif good >= bad:
                    out["confirmed"] += 1
                else:
                    out["false_alarms"] += 1
                if len(out["examples"]) < 40:
                    out["examples"].append({"at": datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M"), "line": d["line"],
                                            "destination": d["destination"], "stations": d["stations"][:4],
                                            "worst_wait_min": d["worst_wait_min"], "usual_min": d["usual_min"],
                                            "confirmed": good, "against": bad})
        t += step_s
    judged = out["confirmed"] + out["false_alarms"]
    out["false_alarm_rate"] = round(out["false_alarms"] / judged, 3) if judged else None
    return out
