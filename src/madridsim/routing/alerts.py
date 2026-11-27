"""Service alerts in journey plans: shown on the legs they affect, ranked against, and simulated wider.

Sources, read through the logger's helpers:
- EMT bus service alerts (logger/emt_alerts.active_emt_alerts). An alert touches a bus ride when one of its lines
  equals the ride's line exactly (GTFS route_short_name: line "1" is not line "001") and one of its active periods
  overlaps the ride (boarding to alighting).
- Madrid traffic incidents (logger/traffic.active_traffic_incidents): works and lane closures. A bus ride whose
  path passes within ROADWORKS_M of one gets a note; they don't change the ranking or the model.
There is no Metro incident feed and Renfe's alerts aren't logged (frozen feed), so rail legs carry no alerts.

What an alert does depends on its effect (IMPACTS):
- "avoid" (DETOUR, NO_SERVICE, REDUCED_SERVICE, SIGNIFICANT_DELAYS, and STOP_MOVED at a stop you use): the option
  is ranked as if it were `penalty_min` slower (and, with a deadline, that many points less likely on time). It
  is not removed: a stop moved 50 m or a detour round one block may still leave it the best option.
- "caution" (MODIFIED_SERVICE, e.g. a timetable change): wider spread only.
- "info" (anything else, a moved stop the ride only passes, a stop or route being restored): shown only.
A moved stop is "yours" when the alert names it (its stop ids, or the EMT stop code in its PDF's name,
".../20261007-TP-1928-Embajadores.pdf" = stop 1928) and you board or get off there; when the alert names no stop
it may be yours, so it counts.

The model factors (IMPACTS) are conservative guesses: there is no logged data on rides during alerts to fit them
yet. A detour widens the ride-time spread (x1.5) and the gaps (x1.3: buses bunch behind the works); a moved stop
adds up to 2 min (uniform) to find it, at the end you use; less service widens the gaps x1.5. The mean ride time
is left alone (the length of a detour isn't known), so they move p90 more than p50.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field

from madridsim.i18n import tr

ROADWORKS_M = 50.0
MAX_ROADWORKS = 3  # per leg
HORIZON_S = 4 * 3600  # alerts are gathered for this long after the plan's start
STEP_S = 900  # ... at this step (an alert active for less than this between two steps may be missed)


@dataclass(frozen=True)
class Impact:
    penalty_min: float = 0.0  # ranking penalty
    gap_cv_factor: float = 1.0  # on the line's gap irregularity (capped at montecarlo.MAX_CV)
    ride_sd_factor: float = 1.0  # on the ride-time lognormal sigma
    extra_s: float = 0.0  # up to this many extra seconds (uniform), at the moved stop


IMPACTS = {
    "NO_SERVICE": ("avoid", Impact(20, 1.5, 1.3)),
    "REDUCED_SERVICE": ("avoid", Impact(5, 1.5, 1.0)),
    "SIGNIFICANT_DELAYS": ("avoid", Impact(5, 1.3, 1.5)),
    "DETOUR": ("avoid", Impact(5, 1.3, 1.5)),
    "STOP_MOVED": ("avoid", Impact(3, 1.15, 1.0, 120)),
    "MODIFIED_SERVICE": ("caution", Impact(0, 1.15, 1.15)),
}
VERB = {"NO_SERVICE": "isn't running", "REDUCED_SERVICE": "runs a reduced service",
        "SIGNIFICANT_DELAYS": "has significant delays", "DETOUR": "is diverted",
        "MODIFIED_SERVICE": "runs a modified service", "STOP_MOVED": "has a stop moved"}
VERB_ES = {"NO_SERVICE": "no circula", "REDUCED_SERVICE": "tiene servicio reducido",
           "SIGNIFICANT_DELAYS": "tiene retrasos importantes", "DETOUR": "va desviada",
           "MODIFIED_SERVICE": "tiene un servicio modificado", "STOP_MOVED": "tiene una parada trasladada"}
# EMT notice kinds in the PDF's name: TP/TDP stop moved (temporarily / for good), SP stop removed, RP stop
# restored, CP stop created, FO works finished (buses back on their route).
_CODE = re.compile(r"-(TDP|TP|SP|RP|CP)-(\d+)-")
_RESTORED = re.compile(r"-(RP|FO)-|^(Recuperaci|Finalizaci)", re.I)

MODEL_NOTE = ("Bus rides under an active EMT service alert are simulated with a wider spread (detour: gap "
              "irregularity x1.3 and ride-time spread x1.5; moved stop you use: up to 2 min to find it; reduced service: "
              "gaps x1.5) and ranked as if 3-20 min slower; these factors are conservative guesses, not fitted "
              "(no logged rides during alerts yet)")


@dataclass
class AlertBook:
    emt: list = field(default_factory=list)  # active_emt_alerts items, any active during the horizon
    incidents: list = field(default_factory=list)  # traffic works/closures with a position

    def __bool__(self) -> bool:
        return bool(self.emt or self.incidents)


def _closure(inc: dict) -> bool:
    kind = f"{inc.get('cod_tipo') or ''} {inc.get('nom_tipo') or ''}".lower()
    return bool(inc.get("es_obras")) or "cort" in kind or "lcs" in kind or "obra" in kind


def load(conn, start_ts: float, horizon_s: float = HORIZON_S) -> AlertBook:
    """The alerts a plan starting at start_ts may meet: EMT alerts in effect at any STEP_S step of the horizon
    (each leg is matched against their periods later), and traffic works/closures listed at start_ts."""
    from madridsim.logger.emt_alerts import active_emt_alerts
    from madridsim.logger.traffic import active_traffic_incidents

    book = AlertBook()
    if conn is None:
        return book
    try:
        found = {}
        for k in range(int(horizon_s // STEP_S) + 1):
            for a in active_emt_alerts(conn, start_ts + k * STEP_S):
                found.setdefault(a["alert_id"], a)
        book.emt = list(found.values())
    except sqlite3.Error:  # no alert tables (logger not upgraded)
        pass
    try:
        book.incidents = [i for i in active_traffic_incidents(conn, start_ts)
                          if i.get("lat") is not None and i.get("lon") is not None and _closure(i)]
    except sqlite3.Error:
        pass
    return book


def stop_codes(alert: dict) -> set[str]:
    """EMT stop codes an alert names: its entities' stop ids, else the code in its PDF's name."""
    codes = {str(s) for s in alert.get("stop_ids") or ()}
    if not codes and alert.get("url"):
        codes = {m.group(2) for m in _CODE.finditer(alert["url"])}
    return codes


def overlaps(alert: dict, start: float, end: float) -> bool:
    periods = alert.get("periods") or [(alert.get("start"), alert.get("end"))]
    return any((s is None or s < end) and (e is None or start < e) for s, e in periods)


def subject(alert: dict) -> str:
    """The alert's header up to its first full stop: "Obras: Huerta de Castañeda"."""
    h = (alert.get("header") or alert.get("description") or "").strip()
    return re.split(r"\.\s", h + " ", maxsplit=1)[0].strip().rstrip(".") or tr("EMT notice", "Aviso de EMT")


def classify(alert: dict, leg: dict) -> dict:
    """What an alert means for one bus ride: the public fields plus severity ("avoid" / "caution" / "info"),
    which stop of yours it is about (if any), a one-line summary and its Impact (None for info)."""
    effect = alert.get("effect") or "UNKNOWN_EFFECT"
    severity, impact = IMPACTS.get(effect, ("info", None))
    line = leg.get("line")
    stop = None
    verb = tr(VERB.get(effect), VERB_ES.get(effect))
    restored = bool(_RESTORED.search(alert.get("url") or "") or _RESTORED.search(alert.get("header") or ""))
    if restored:
        severity, impact, verb = "info", None, None
    elif effect == "STOP_MOVED":
        codes = stop_codes(alert)
        mine = {"boarding": (leg.get("from_stop") or "").split(":")[-1],
                "alighting": (leg.get("to_stop") or "").split(":")[-1]}
        stop = next((k for k, c in mine.items() if c and c in codes), None)
        removed = "-SP-" in (alert.get("url") or "") or (alert.get("header") or "").lower().startswith("supresi")
        if stop:
            name = leg.get("from") if stop == "boarding" else leg.get("to")
            verb = tr(f"{'no longer stops' if removed else 'has moved its stop'} at your {stop} stop ({name})",
                      f"{'ya no para en' if removed else 'ha trasladado'} tu parada de "
                      f"{'subida' if stop == 'boarding' else 'bajada'} ({name})")
        elif codes:  # a stop you only ride past
            severity, impact = "info", None
            verb = tr("has a stop removed on the way" if removed else "has a stop moved on the way",
                      "tiene una parada suprimida en el recorrido" if removed else "tiene una parada trasladada en el recorrido")
    text = (tr(f"Line {line} {verb} ({subject(alert)})", f"La línea {line} {verb} ({subject(alert)})") if verb
            else tr(f"Line {line}: {subject(alert)}", f"Línea {line}: {subject(alert)}"))
    return {
        "alert_id": alert.get("alert_id"), "effect": effect, "cause": alert.get("cause"),
        "header": alert.get("header"), "description": alert.get("description"), "url": alert.get("url"),
        "start": alert.get("start"), "end": alert.get("end"), "severity": severity, "stop": stop,
        "summary": text, "_impact": impact,
    }


def _xy(lat0):
    k = 111_320.0
    return lambda p: (p[1] * k * math.cos(math.radians(lat0)), p[0] * k)


def path_distance(path, lat: float, lon: float) -> float:
    """Metres from a point to a polyline [(lat, lon), ...] (local flat projection, fine over a city)."""
    if not path:
        return math.inf
    xy = _xy(lat)
    px, py = xy((lat, lon))
    pts = [xy(p) for p in path]
    if len(pts) == 1:
        return math.hypot(pts[0][0] - px, pts[0][1] - py)
    best = math.inf
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
        best = min(best, math.hypot(ax + t * dx - px, ay + t * dy - py))
    return best


def roadworks(leg: dict, incidents: list, within_m: float = ROADWORKS_M) -> list:
    path = leg.get("path") or []
    if not path or not incidents:
        return []
    lats, lons = [p[0] for p in path], [p[1] for p in path]
    pad = within_m / 80_000
    out = []
    for inc in incidents:
        lat, lon = inc["lat"], inc["lon"]
        if not (min(lats) - pad <= lat <= max(lats) + pad and min(lons) - pad <= lon <= max(lons) + pad):
            continue
        d = path_distance(path, lat, lon)
        if d <= within_m:
            out.append({"id": inc.get("id"), "type": inc.get("nom_tipo"), "description": inc.get("descripcion"),
                        "lat": lat, "lon": lon, "metres": round(d)})
    out.sort(key=lambda r: r["metres"])
    return out[:MAX_ROADWORKS]


def annotate(it: dict, book: AlertBook | None) -> dict:
    """Attach to each bus ride of an itinerary the alerts in effect during it (leg["alerts"], most severe
    first), the roadworks it passes (leg["roadworks"]) and the widened model the simulation uses
    (leg["alert_model"]); to the itinerary the ranking penalty (alert_penalty_min) and its reason. Call before
    the simulation (planner._finish)."""
    if not book:
        return it
    order = {"avoid": 0, "caution": 1, "info": 2}
    penalty, reasons = 0.0, []
    for leg in it["legs"]:
        if leg.get("type") != "ride" or leg.get("mode") != "emt":
            continue
        start = leg.get("ready") or leg.get("depart")
        end = max(leg.get("arrive") or start, start + 1)
        hits = [classify(a, leg) for a in book.emt
                if str(leg.get("line")) in a.get("lines", ()) and overlaps(a, start, end)]
        works = roadworks(leg, book.incidents)
        if works:
            leg["roadworks"] = works
        if not hits:
            continue
        hits.sort(key=lambda h: (order[h["severity"]], -(h["_impact"].penalty_min if h["_impact"] else 0)))
        impacts = [(h["_impact"], h["stop"]) for h in hits if h["_impact"]]
        if impacts:
            model = {"gap_cv_factor": max(i.gap_cv_factor for i, _ in impacts),
                     "ride_sd_factor": max(i.ride_sd_factor for i, _ in impacts)}
            extra = [(i.extra_s, s) for i, s in impacts if i.extra_s]
            if extra:  # a moved stop: at the end you use (both ends when the alert doesn't say which stop)
                model["extra_board_s"] = max((e for e, s in extra if s in (None, "boarding")), default=0.0)
                model["extra_alight_s"] = max((e for e, s in extra if s in (None, "alighting")), default=0.0)
            leg["alert_model"] = model
            worst = max(impacts, key=lambda x: x[0].penalty_min)
            if worst[0].penalty_min:
                penalty += worst[0].penalty_min
                reasons.append(next(h["summary"] for h in hits if h["_impact"] is worst[0]))
        for h in hits:
            h.pop("_impact")
        leg["alerts"] = hits
    if penalty:
        it["alert_penalty_min"] = penalty
        it["alert_reason"] = "; ".join(reasons)
    return it


def rank_key(it: dict, penalized: bool = True) -> tuple:
    """The planner's ranking (most reliable first: chance of arriving on time, then worst case, then typical),
    with an alert's penalty: p90 and p50 as if `alert_penalty_min` slower, and with a deadline one point of
    on-time chance less per penalty minute. The travel preferences' penalty (`pref_penalty_min`, routing/prefs.py:
    fewer changes, less walking, step-free steps not verified) counts the same way, penalized or not."""
    s = it["sim"]
    # context_penalty_min: the plan's conditions (routing/night.py last train at risk, events, weather, live
    # disruptions), counted like the preferences'
    pen = ((it.get("alert_penalty_min", 0.0) if penalized else 0.0) + it.get("pref_penalty_min", 0.0)
           + it.get("context_penalty_min", 0.0))
    on_time = -round(s["on_time"] - pen / 100, 2) if s.get("on_time") is not None else 0
    return on_time, s["p90"] + pen, s["p50"] + pen


def variant_key(it: dict) -> tuple:
    """For picking one of several variants of the same lines (planner: by p90 then p50), with the penalty."""
    return rank_key(it)[1:]


def truncate(ranked: list, n: int) -> list:
    """The first n of the ranked options, plus (as the n+1th) the best penalized one that only the penalty
    pushed out of them, so the plan still shows the line it steers away from and why."""
    out = ranked[:n]
    if len(ranked) > n:
        plain = sorted(ranked, key=lambda it: rank_key(it, penalized=False))[:n]
        pushed = [it for it in plain if it.get("alert_penalty_min") and not any(it is o for o in out)]
        out += pushed[:1]
    return out


def explain(itineraries: list) -> None:
    """After ranking: a note on each penalized option saying what the alert did to its place."""
    if not itineraries:
        return
    top = rank_key(itineraries[0])
    for i, it in enumerate(itineraries):
        if not it.get("alert_penalty_min"):
            continue
        reason, plain = it["alert_reason"], rank_key(it, penalized=False)
        if i == 0:
            it["alert_note"] = tr(f"{reason}; still the most reliable option", f"{reason}; aun así es la opción más fiable")
        elif plain < top:
            it["alert_note"] = tr(f"{reason}; another option is ranked first", f"{reason}; otra opción queda primera")
        elif plain < rank_key(itineraries[i - 1]):
            it["alert_note"] = tr(f"{reason}; ranked lower because of it", f"{reason}; por eso queda más abajo")
        else:
            it["alert_note"] = reason


def notes(itineraries: list) -> list:
    """The assumption the plan's notes carry when any leg was simulated under an alert."""
    if any(l.get("alert_model") for it in itineraries for l in it["legs"]):
        return [MODEL_NOTE]
    return []


def public(alert: dict) -> dict:
    """An active_emt_alerts item for the map (no entity rows)."""
    keys = ("alert_id", "notice_id", "cause", "effect", "header", "description", "url", "start", "end", "lines")
    return {**{k: alert.get(k) for k in keys}, "summary": subject(alert),
            "severity": IMPACTS.get(alert.get("effect"), ("info",))[0]}
