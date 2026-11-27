"""A rough guess at how busy each ride is: quiet / normal / busy / very busy. Shown, labelled rough, never ranked on.

Per-station or hourly ridership isn't public (only system-wide daily totals: CRTM's daily demand series), so this
is a judgement model, not a measurement:

    score = DAY[day type] x HOUR[day type][hour] x place x direction x mode x event

- DAY: the Metro's mean daily ridership by day type in 2025, relative to Monday-Friday (CRTM daily demand series:
  2.24 M weekday, 1.64 M Saturday, 1.29 M Sunday; holidays count as Sunday).
- HOUR: a typical commuter-city profile (weekday peaks 08:00-09:00, 14:00 and 18:00-19:00; weekends building to
  the afternoon and evening), mean about 1 over service hours. Assumed, not measured.
- place: 1.2 for a ride through the centre (any of its stops within CORE_M of Puerta del Sol), 0.8 otherwise.
- direction: on weekday mornings (07-10) a ride towards the centre x1.15 and away x0.85; evenings (17-20) the
  reverse.
- mode: EMT buses x0.9; Metro, Metro Ligero and Cercanías x1.
- event: an option meeting an event crowd (routing/event_crowds.py) at that ride x1.6.
Levels: under 0.6 quiet, under 1.2 normal, under 1.8 busy, else very busy.
"""

from __future__ import annotations

import math
from datetime import date, datetime

from madridsim.i18n import tr

SOL = (40.4169, -3.7035)
CORE_M = 2500.0
DAY = {"weekday": 1.0, "friday": 1.0, "saturday": 1.64 / 2.24, "sunday": 1.29 / 2.24}
_WK = {5: 0.2, 6: 0.5, 7: 1.6, 8: 2.2, 9: 1.6, 10: 0.9, 11: 0.8, 12: 0.9, 13: 1.1, 14: 1.4, 15: 1.2, 16: 1.0, 17: 1.3,
       18: 1.6, 19: 1.5, 20: 1.1, 21: 0.7, 22: 0.5, 23: 0.4, 0: 0.3, 1: 0.2}
_SAT = {5: 0.1, 6: 0.2, 7: 0.3, 8: 0.4, 9: 0.6, 10: 0.8, 11: 1.0, 12: 1.2, 13: 1.3, 14: 1.2, 15: 1.0, 16: 1.1, 17: 1.3,
        18: 1.4, 19: 1.4, 20: 1.3, 21: 1.1, 22: 0.9, 23: 0.8, 0: 0.7, 1: 0.5}
_SUN = {**_SAT, 0: 0.4, 1: 0.3, 20: 1.1, 21: 0.9, 22: 0.7, 23: 0.5}
HOUR = {"weekday": _WK, "friday": {**_WK, 21: 0.9, 22: 0.7, 23: 0.6, 0: 0.5, 1: 0.4}, "saturday": _SAT, "sunday": _SUN}
LEVELS = ((0.6, "quiet"), (1.2, "normal"), (1.8, "busy"), (math.inf, "very_busy"))
EVENT_FACTOR = 1.6
RAIL_AND_BUS = ("metro", "metro_ligero", "cercanias", "emt")


def _metres(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


def day_type(day: date) -> str:
    from madridsim.routing.model import day_type_of
    return day_type_of(day)


def score(leg: dict, path_pts: list, dtype: str, hour: int, event: bool = False) -> float:
    s = DAY.get(dtype, 1.0) * HOUR.get(dtype, _WK).get(hour, 0.1)
    if path_pts:
        s *= 1.2 if min(_metres(p, SOL) for p in path_pts) <= CORE_M else 0.8
        d0, d1 = _metres(path_pts[0], SOL), _metres(path_pts[-1], SOL)
        if dtype in ("weekday", "friday") and abs(d1 - d0) > 1000:
            inbound = d1 < d0
            if 7 <= hour < 10:
                s *= 1.15 if inbound else 0.85
            elif 17 <= hour < 20:
                s *= 0.85 if inbound else 1.15
    if leg.get("mode") == "emt":
        s *= 0.9
    if event:
        s *= EVENT_FACTOR
    return s


def level(s: float) -> str:
    return next(name for top, name in LEVELS if s < top)


def annotate(it: dict) -> dict:
    """leg["crowd"] = {level, score} on each ride; it["crowd"] = the busiest ride's, when busy or very busy."""
    event_stations = {e["station"] for e in it.get("events", ())}
    worst = None
    for l in it["legs"]:
        if l["type"] != "ride" or l.get("mode") not in RAIL_AND_BUS:
            continue
        t = datetime.fromtimestamp(l["depart"])
        # the service day: before 04:00 belongs to the day before (planner.service_time)
        sday = date.fromordinal(t.date().toordinal() - (1 if t.hour < 4 else 0))
        dtype = day_type(sday)
        ev = l.get("from") in event_stations or l.get("to") in event_stations
        s = score(l, l.get("path") or [], dtype, t.hour, ev)
        l["crowd"] = {"level": level(s), "score": round(s, 2)}
        if worst is None or s > worst[0]:
            worst = (s, l)
    if worst and level(worst[0]) in ("busy", "very_busy"):
        s, l = worst
        it["crowd"] = {"level": level(s), "line": l["line"], "mode": l["mode"], "score": round(s, 2)}
    return it


def note() -> str:
    return tr("Crowding is a rough guess from the time, day, line and events (no per-station ridership is public); "
              "it doesn't change the ranking",
              "La ocupación es una estimación aproximada a partir de la hora, el día, la línea y los eventos (no hay "
              "datos públicos de viajeros por estación); no cambia el orden")
