"""Big events (football, Movistar Arena, IFEMA; logged by logger/events.py) on journey plans.

An option boarding, getting off or riding through a station that serves a venue (event_venues.json: `main` takes
most of the crowd, `near` some) while the crowd arrives or leaves gets a note on its card and ranks as if a few
minutes slower (it["context_penalty_min"], read by alerts.rank_key with the preferences' penalty). Rush windows:
arriving, from 90 min before the start to 15 min after; leaving, from 10 min before the (estimated) end to an hour
after. An event without a time (IFEMA fairs: dates only) has a morning and an evening window on each of its days.

The penalty is per event, the worst of the option's rides: major venue (Bernabéu, Metropolitano) 8 min at the
main station, 4 near it, 2 riding through; moderate (Vallecas, Getafe, Leganés, Movistar Arena) 4 / 2 / 1; trade
fairs 2 / 1 / 0. These are judgement, not fitted: the logs hold too few event days yet (2026-10-27 onwards).
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from madridsim.i18n import tr

DATA = Path(__file__).with_name("event_venues.json")
LOOK_BEFORE_S = 8 * 3600  # events starting this long before a plan (still on, or their crowd leaving)
LOOK_AFTER_S = 6 * 3600


@lru_cache(maxsize=1)
def venues() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def load(conn, start_ts: float, now: float | None = None) -> list[dict]:
    """Events whose crowd a plan starting at start_ts may meet, from the logger's events table. Rows the feeds
    stopped listing (a session moved: logger/events.py) more than 3 days before now are left out."""
    if conn is None:
        return []
    seen_since = min(start_ts, time.time() if now is None else now) - 3 * 86400
    try:
        rows = conn.execute(
            "SELECT source, name, venue, venue_name, start_ts, end_ts, time_known, end_estimated, start_local "
            "FROM events WHERE venue IN (%s) AND start_ts <= ? AND COALESCE(end_ts, start_ts) >= ? "
            "AND last_seen >= ? ORDER BY start_ts" % ",".join("?" * len(venues()["venues"])),
            (*venues()["venues"], start_ts + LOOK_AFTER_S, start_ts - LOOK_BEFORE_S, seen_since)).fetchall()
    except sqlite3.Error:
        return []
    keys = ("source", "name", "venue", "venue_name", "start_ts", "end_ts", "time_known", "end_estimated", "start_local")
    return [dict(zip(keys, r)) for r in rows]


def _hm(day: datetime, hm: str) -> float:
    h, m = hm.split(":")
    return day.replace(hour=int(h), minute=int(m), second=0, microsecond=0).timestamp()


def windows(ev: dict) -> list[tuple[str, float, float, float]]:
    """(phase "in" / "out", from, to, the moment it is about) of an event's rush windows."""
    r = venues()["rush"]
    if ev.get("time_known"):
        start, end = ev["start_ts"], ev.get("end_ts") or ev["start_ts"] + 2 * 3600
        return [("in", start - r["in_before_min"] * 60, start + r["in_after_min"] * 60, start),
                ("out", end - r["out_before_min"] * 60, end + r["out_after_min"] * 60, end)]
    out = []
    day = datetime.fromtimestamp(ev["start_ts"]).replace(hour=0, minute=0, second=0, microsecond=0)
    last = datetime.fromtimestamp(max(ev["start_ts"], (ev.get("end_ts") or ev["start_ts"]) - 1))
    while day.date() <= last.date():
        a, b = (_hm(day, x) for x in r["day_in"])
        c, d = (_hm(day, x) for x in r["day_out"])
        out += [("in", a, b, b), ("out", c, d, c)]
        day += timedelta(days=1)
    return out


def _station(stop) -> str:
    return stop.station_key or stop.name


def _ride_stops(model, leg) -> list[str]:
    for ri, pos in model.routes_by_stop.get(leg["from_stop"], ()):
        r = model.routes[ri]
        if r.mode == leg["mode"] and r.line == leg["line"] and leg["to_stop"] in r.stops[pos + 1:]:
            return r.stops[pos:r.stops.index(leg["to_stop"], pos + 1) + 1]
    return [leg["from_stop"], leg["to_stop"]]


def _role(v: dict, name: str) -> str | None:
    return "main" if name in v["main"] else "near" if name in v.get("near", ()) else None


def annotate(it: dict, events: list[dict], model) -> dict:
    """it["events"]: the events whose crowd the option meets ({name, venue, venue_name, station, role, phase, at,
    level, penalty_min}), worst per event, and the ranking penalty."""
    if not events:
        return it
    vs, pens = venues()["venues"], venues()["penalty_min"]
    found: dict[tuple, dict] = {}
    for l in it["legs"]:
        if l["type"] != "ride":
            continue
        stops = _ride_stops(model, l) if l["mode"] != "emt" else [l["from_stop"], l["to_stop"]]
        span = l["arrive"] - l["depart"]
        for ev in events:
            v = vs.get(ev["venue"])
            if not v:
                continue
            for k, sid in enumerate(stops):
                stop = model.stops.get(sid)
                if stop is None:
                    continue
                role = _role(v, _station(stop))
                if role is None:
                    continue
                end = k in (0, len(stops) - 1)
                kind = role if end else "through"
                t = l["depart"] if k == 0 else l["arrive"] if k == len(stops) - 1 else l["depart"] + span * k / (len(stops) - 1)
                for phase, a, b, at in windows(ev):
                    if not (a <= t <= b):
                        continue
                    p = pens[v["level"]][kind]
                    key = (ev["name"], ev["start_ts"])
                    if p and (key not in found or p > found[key]["penalty_min"]):
                        found[key] = {"name": ev["name"], "venue": ev["venue"], "venue_name": ev.get("venue_name"),
                                      "station": stop.name, "role": kind, "phase": phase, "at": at,
                                      "time_known": bool(ev.get("time_known")), "level": v["level"], "penalty_min": p}
    if found:
        it["events"] = sorted(found.values(), key=lambda e: -e["penalty_min"])
        pen = sum(e["penalty_min"] for e in found.values())
        it["context_penalty_min"] = it.get("context_penalty_min", 0) + pen
        it.setdefault("context_reasons", []).append("event")
    return it


def service_notes(itineraries: list[dict], events: list[dict]) -> list[dict]:
    """The plan's banner, one line per event some option meets."""
    met = {(e["name"], e["at"]) for it in itineraries for e in it.get("events", ())}
    names = {n for n, _ in met}
    out = []
    for ev in events:
        if ev["name"] not in names:
            continue
        v = venues()["venues"].get(ev["venue"], {})
        stations = v.get("label") or " / ".join(v.get("main", ()))
        where = ev.get("venue_name") or ev["venue"]
        if ev.get("time_known"):
            s, e = datetime.fromtimestamp(ev["start_ts"]), datetime.fromtimestamp(ev.get("end_ts") or ev["start_ts"])
            when = tr(f"{s:%H:%M} to about {e:%H:%M}", f"de las {s:%H:%M} a las {e:%H:%M} aproximadamente")
        else:
            when = tr("all day", "todo el día")
        text = tr(f"{ev['name']} at {where}, {when}: crowds at {stations} before and after; options avoiding them rank higher",
                  f"{ev['name']} en {where}, {when}: aglomeraciones en {stations} antes y después; las opciones que las evitan "
                  "quedan más arriba")
        out.append({"kind": "event", "venue": ev["venue"], "name": ev["name"], "start": ev["start_ts"],
                    "end": ev.get("end_ts"), "text": text})
    return out
