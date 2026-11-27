"""Late at night: the Metro's closing, last trains, night buses.

- `clip`: the day's model with the Metro's last departures where they really are. The Metro GTFS bands run to
  02:00 (the end of service); the last trains leave the termini at 01:30, when the entrances close. Temporary
  closures (service_hours.json: Line 6 ends at 23:00 on Sunday to Thursday nights in 2026, replaced by the free
  SC1/SC2 buses, which the EMT GTFS has) end that line's bands at their closing time. A copy, cached per model.
- `drop_closed`: options riding a loop line (6, 12) after it has closed: a loop's band is timed at one platform,
  so a train that left it before the closing would otherwise run on for two laps.
- `annotate`: each Metro / Metro Ligero / Cercanías ride of a late plan says when the last train of its line
  leaves its boarding stop towards where you get off (leg["last_train"]), and the option says when one is at risk
  (it["last_train_risk"]): the margin between reaching the platform and the last train is under the option's
  spread (p90 - p50) plus RISK_MARGIN_MIN. An option at risk ranks as if RISK_PENALTY_MIN slower.
- `service_notes`: the plan's banner: the Metro closed until 06:00 (night buses, the Búho N lines, are in the EMT
  GTFS and the planner uses them like any bus), Line 6's early closing.

Cercanías trips Renfe lists after midnight on the next day's date (00:xx, a few a night) aren't in the day's model,
so the planner can't board them; the last-train time looks them up in the next day's timetable (`_after_midnight`).
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from madridsim.i18n import tr
from madridsim.routing.model import FreqBand, FreqRoute, Model

DATA = Path(__file__).with_name("service_hours.json")
SHOW_AFTER_S = 21 * 3600  # rides from 21:00 on the service-day clock get their last train
SHOW_WITHIN_S = 90 * 60  # ... and any ride whose last train is this close
RISK_MARGIN_MIN = 3.0
TIGHT_MIN = 15.0
RISK_PENALTY_MIN = 10.0
SECTION_CHANGE_S = 120  # changing trains where a line's sections meet (Puerta de Arganda), with a margin
RAIL = ("metro", "metro_ligero", "cercanias")
# Plans leaving in this window of the service-day clock (04:00-06:00) also search the previous service day, whose
# timetable has the night buses' last hours (EMT GTFS writes them as 24:00-29:59).
NIGHT_GAP_S = (4 * 3600, 6 * 3600)


@lru_cache(maxsize=1)
def hours() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def closures(day: date, mode: str = "metro") -> dict[str, dict]:
    """line -> closure in force on the service day `day` (service_hours.json)."""
    out = {}
    for c in hours()["closures"]:
        if c["mode"] == mode and c["from"] <= day.isoformat() <= c["until"] and day.weekday() in c["service_weekdays"]:
            out[c["line"]] = c
    return out


def metro_close_s(day: date, line: str) -> float:
    """The last departure from a Metro line's first stop on the service day `day`."""
    c = closures(day).get(line)
    last = hours()["metro"]["last_departure_s"]
    return min(last, c["close_s"]) if c else last


def _clip_bands(bands: list[FreqBand], close: float) -> list[FreqBand]:
    out = []
    for b in bands:
        if b.start >= close:
            continue
        out.append(b if b.end <= close else replace(b, end=close))
    return out


_clipped: dict = {}
_section_last: dict = {}  # (service date, route id) -> an extended section's last departure from its first stop


def clip(model: Model) -> Model:
    """The model with each Metro route's bands ending at its last departure (see the module's doc)."""
    hit = _clipped.get(model.service_date)
    if hit and hit[0] is model:
        return hit[1]
    day = date.fromisoformat(model.service_date)
    routes, changed = [], False
    for r in model.routes:
        # Only routes leaving a line's terminus: a section starting where trains change (Line 9 at Puerta de
        # Arganda, model._metro) keeps the GTFS's bands, so the last train on from there still connects.
        if r.mode == "metro" and isinstance(r, FreqRoute) and (r.topo_start == 0 or r.line in closures(day)):
            bands = _clip_bands(r.bands, metro_close_s(day, r.line))
            if bands != r.bands:
                changed = True
                # a line closed all evening keeps one empty band (raptor reads bands[0]); it runs no train
                r = replace(r, bands=bands or [replace(r.bands[0], end=r.bands[0].start)])
        routes.append(r)
    # A section starting where trains change (Line 9's TFM at Puerta de Arganda) runs its last train for the last
    # train arriving there from the trunk: its last band lasts until that arrival plus the change and half its
    # headway (the planner boards half a headway after you reach the platform), not the GTFS's 02:00.
    arrive_at: dict[tuple, float] = {}  # (line, station key) -> the last train's arrival at a section end
    for r in routes:
        if r.mode == "metro" and isinstance(r, FreqRoute) and r.bands and r.topo_start == 0 and r.line not in closures(day):
            b = max(r.bands, key=lambda b: b.end)
            key = (r.line, model.stops[r.stops[-1]].station_key if r.stops[-1] in model.stops else None)
            arrive_at[key] = max(arrive_at.get(key, 0.0), b.end + b.offsets[-1])
    for i, r in enumerate(routes):
        if not (r.mode == "metro" and isinstance(r, FreqRoute) and r.bands and r.topo_start > 0):
            continue
        first = model.stops.get(r.stops[0])
        feed = arrive_at.get((r.line, first.station_key if first else None))
        b = max(r.bands, key=lambda b: b.end)
        if feed is not None and feed + SECTION_CHANGE_S + b.headway / 2 > b.end:
            changed = True
            _section_last[(model.service_date, r.id)] = feed + SECTION_CHANGE_S  # its real last departure
            routes[i] = replace(r, bands=[x if x is not b else replace(b, end=feed + SECTION_CHANGE_S + b.headway / 2)
                                          for x in r.bands])
    out = replace(model, routes=routes) if changed else model
    if len(_clipped) > 8:
        _clipped.clear()
    _clipped[model.service_date] = (model, out)
    return out


def _loop_end_s(day: date, line: str) -> float:
    c = closures(day).get(line)
    return c["close_s"] if c else hours()["metro"]["service_end_s"]


def drop_closed(itineraries: list[dict], midnight) -> list[dict]:
    """Options whose Metro loop ride (leg["circular"]) boards after the line has closed."""
    day = midnight.date()
    t0 = midnight.timestamp()

    def ok(it):
        return all(not (l["type"] == "ride" and l.get("circular") and l["depart"] - t0 > _loop_end_s(day, l["line"]))
                   for l in it["legs"])
    return [it for it in itineraries if ok(it)]


def _routes_for(model, leg) -> list[tuple]:
    """(route, boarding position, alighting position) of every route of the leg's line between its two stops."""
    out = []
    for ri, pos in model.routes_by_stop.get(leg["from_stop"], ()):
        r = model.routes[ri]
        # a timetabled ride: any train between the two stops will do (Cercanías C4 / C4a / C4b, as planner._itinerary)
        same = r.line == leg["line"] or not isinstance(r, FreqRoute)
        if r.mode == leg["mode"] and same and leg["to_stop"] in r.stops[pos + 1:]:
            out.append((r, pos, r.stops.index(leg["to_stop"], pos + 1)))
    return out


AFTER_MIDNIGHT_MODES = ("cercanias", "metro_ligero")
LATE_TIMETABLE_S = 22 * 3600  # a timetabled line's last train this late may have a later one listed after midnight


def _after_midnight(day: date, leg: dict) -> float | None:
    """The latest train between the leg's stops that the next day's timetable lists before 04:00 (Renfe and
    Metro Ligero write a 00:15 train under the next date, not as 24:15), on this service day's clock."""
    from madridsim.routing.model import get_model

    try:
        nxt = get_model(day + timedelta(days=1))
    except Exception:  # noqa: BLE001 - no timetable for tomorrow: keep what today's says
        return None
    best = None
    for r, pos, j in _routes_for(nxt, leg):
        if isinstance(r, FreqRoute):
            continue
        deps = [dep[pos] for _, arr, dep in r.trips if dep[pos] < 4 * 3600]
        if deps:
            best = max(best or 0, max(deps) + 86400)
    return best


def last_departure_s(model, leg: dict, from_street: bool = False) -> float | None:
    """The last train of the leg's line from its boarding stop towards its alighting stop, on the service-day
    clock: a frequency line's last band end there (loops capped at their closing), a timetabled line's last trip.
    from_street: the ride is entered from the street, so the entrances' closing (plus the walk in) bounds it."""
    day = date.fromisoformat(model.service_date)
    best = None
    for r, pos, j in _routes_for(model, leg):
        if isinstance(r, FreqRoute):
            if not r.bands:
                continue
            b = max(r.bands, key=lambda b: b.end)
            t = _section_last.get((model.service_date, r.id), b.end) + b.offsets[pos]
            if r.mode == "metro" and getattr(r, "circular", None):
                t = min(t, _loop_end_s(day, r.line))
        else:
            deps = [dep[pos] for _, arr, dep in r.trips]
            if not deps:
                continue
            t = max(deps)
        best = t if best is None else max(best, t)
    if leg["mode"] in AFTER_MIDNIGHT_MODES and best is not None and best >= LATE_TIMETABLE_S:
        best = max(best, _after_midnight(day, leg) or best)
    if best is not None and from_street and leg["mode"] == "metro":
        stop = model.stops.get(leg["from_stop"])
        closes = [h[1] for h in (stop.hours if stop else []) if h]
        if closes and len(closes) == len(stop.hours):
            best = min(best, max(closes) + (leg.get("entry_s") or 0))
    return best


def annotate(it: dict, model, midnight) -> dict:
    """leg["last_train"] on a late plan's rail rides, it["last_train_risk"] and the ranking penalty."""
    t0 = midnight.timestamp()
    spread = max(0.0, (it.get("sim") or {}).get("p90", 0) - (it.get("sim") or {}).get("p50", 0))
    worst = None
    prev = None
    for l in it["legs"]:
        if l["type"] == "ride" and l["mode"] in RAIL:
            ready = (l.get("ready") or l["depart"]) - t0
            from_street = prev is not None and prev["type"] == "walk"
            last = last_departure_s(model, {**l, "entry_s": prev.get("entry_s") if from_street else 0}, from_street)
            if last is not None and (ready >= SHOW_AFTER_S or last - ready <= SHOW_WITHIN_S):
                margin = (last - ready) / 60
                level = "risk" if margin < spread + RISK_MARGIN_MIN else "tight" if margin < TIGHT_MIN else "ok"
                l["last_train"] = {"at": float(t0 + last), "margin_min": round(float(margin), 1), "level": level}
                if level != "ok" and (worst is None or margin < worst["margin_min"]):
                    worst = {"line": l["line"], "mode": l["mode"], "from": l["from"], "at": float(t0 + last),
                             "margin_min": round(float(margin), 1), "level": level}
        prev = l
    if worst:
        it["last_train_risk"] = worst
        if worst["level"] == "risk":
            it["context_penalty_min"] = it.get("context_penalty_min", 0) + RISK_PENALTY_MIN
            it.setdefault("context_reasons", []).append("last_train")
    return it


def free_lines() -> set[str]:
    return {line for c in hours()["closures"] if c.get("free") for line in c.get("replacement", ())}


def service_notes(model, midnight, t0: float, itineraries: list[dict], o=None, d=None) -> list[dict]:
    """The plan's late-night banner: [{kind, text, ...}]."""
    out = []
    h = hours()["metro"]
    day = midnight.date()
    nights = any(l["type"] == "ride" and l["mode"] == "emt" and str(l["line"]).startswith(hours()["night_bus_prefix"])
                 for it in itineraries for l in it["legs"])
    if t0 >= h["last_departure_s"] or t0 < h["opens_s"]:
        reopen = midnight + timedelta(seconds=h["opens_s"] + (86400 if t0 >= h["opens_s"] else 0))
        text = tr(f"The Metro is closed until {reopen:%H:%M}", f"El Metro está cerrado hasta las {reopen:%H:%M}")
        if nights:
            text += tr("; EMT night buses (Búho, N lines) run meanwhile", "; mientras tanto circulan los autobuses nocturnos de la EMT (Búhos, líneas N)")
        out.append({"kind": "metro_closed", "reopens": reopen.timestamp(), "text": text})
    elif t0 >= h["last_departure_s"] - 2 * 3600:
        close = midnight + timedelta(seconds=h["last_departure_s"])
        out.append({"kind": "metro_closing", "closes": close.timestamp(),
                    "text": tr(f"The Metro closes at {close:%H:%M} (last trains from the end of each line); it reopens at 06:00",
                               f"El Metro cierra a las {close:%H:%M} (últimos trenes desde las cabeceras); abre de nuevo a las 06:00")})
    for line, c in closures(day).items():
        uses = any(l["type"] == "ride" and ((l["mode"] == "metro" and l["line"] == line) or l["line"] in c.get("replacement", ()))
                   for it in itineraries for l in it["legs"])
        if uses and c["close_s"] - 2 * 3600 <= t0 < h["service_end_s"]:
            at = midnight + timedelta(seconds=c["close_s"])
            buses = " / ".join(c.get("replacement", []))
            out.append({"kind": "line_closure", "line": line, "closes": at.timestamp(),
                        "text": tr(f"Line {line} {'closed' if t0 >= c['close_s'] else 'closes'} at {at:%H:%M} tonight (works, Sunday "
                                   f"to Thursday nights); free {buses} buses run along it until about 02:15",
                                   f"La línea {line} {'cerró' if t0 >= c['close_s'] else 'cierra'} a las {at:%H:%M} esta noche "
                                   f"(obras, de domingo a jueves); los autobuses gratuitos {buses} recorren su trazado hasta "
                                   "las 02:15 aproximadamente")})
    return out
