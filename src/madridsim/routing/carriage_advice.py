"""Which carriage to board, on the route card: for each Metro ride whose alighting station has a walking graph
(carriage.py, carriage_hints.json), where to ride for what comes next there:
- the exit the walk to the destination (or a street change) uses: "exit:<via>";
- a change inside the station to another line: "line:<X>/<towards>" (that ride's direction, by where you get
  off it), else "line:<X>" (mean over its platforms); Cercanías is "line:C".

Shown only when riding at the best position saves at least MIN_SAVING_S against boarding anywhere (the average
position, not the worst), and never where the table says its platforms disagree or where not even the zone holds
over the places along the drawn platform the train may really stop at. Checks on the platform
(api/carriage_checks.py) hold back a car reported wrong (the zone stays), drop advice whose zone was reported
wrong, and mark advice checked right; each piece of advice carries what a check files it under. Getting off at a terminus the arrival
platform is unknown (the table averages over them), and at a station whose geometry is known to be out of date
(Sol), so that advice is marked weak. Every piece of advice says what geometry it was estimated from.

At a station without a walking graph the table may hold an estimate instead (carriage.py; geometry_source
"estimate"): the exit's likely zone from CRTM's map of exits and halls, with no car and no saving. It is shown,
marked "estimated": True, wherever the table advises it; a check on the platform that says its zone is wrong holds
it back until the table is rebuilt (the rebuild then takes the zone the checks give).
"""

from __future__ import annotations

from madridsim.i18n import tr
from madridsim.api import carriage_checks
from madridsim.routing import carriage

MIN_SAVING_S = 15
ZONE_SPAN = {"front": [0.0, 0.33], "middle": [0.33, 0.67], "rear": [0.67, 1.0]}


def station_key(stop_id: str | None) -> str | None:
    """The network station key of a Metro stop id ("M:SOL|3" -> "SOL"), else None."""
    if not stop_id or not stop_id.startswith("M:"):
        return None
    return stop_id[2:].split("|", 1)[0]


def _targets(legs: list[dict], i: int) -> list[tuple[str, str]]:
    """(target, what it is) for ride i, best first: what you do after getting off."""
    nxt = legs[i + 1] if i + 1 < len(legs) else None
    if nxt is None:
        return []
    if nxt["type"] == "walk":
        return [(f"exit:{nxt['via']}", nxt["via"])] if nxt.get("via") else []
    if nxt["type"] == "transfer" and nxt.get("via_from"):
        return [(f"exit:{nxt['via_from']}", nxt["via_from"])]
    ride = next((l for l in legs[i + 1:] if l["type"] == "ride"), None)
    if ride is None:
        return []
    if ride["mode"] == "cercanias":
        return [("line:C", "Cercanías")]
    if ride["mode"] == "metro_ligero":
        return [(f"line:{ride['line']}", f"Metro Ligero {ride['line']}")]
    if ride["mode"] != "metro":
        return []
    out = []
    towards = station_key(ride.get("to_stop"))
    if towards:
        out.append((f"line:{ride['line']}/{towards}", f"Line {ride['line']}"))
    out.append((f"line:{ride['line']}", f"Line {ride['line']}"))
    return out


def for_ride(legs: list[dict], i: int) -> dict | None:
    """The carriage advice for ride i of `legs`, or None (no graph, nothing to aim for, or too small a saving)."""
    leg = legs[i]
    if leg.get("type") != "ride" or leg.get("mode") != "metro":
        return None
    board, alight = station_key(leg.get("from_stop")), station_key(leg.get("to_stop"))
    if not board or not alight:
        return None
    for target, what in _targets(legs, i):
        h = carriage.hint_for_ride(leg["line"], board, alight, target, include_weak=True)
        if h is None:
            continue
        if h.get("estimated"):
            return _estimated(h, leg, alight, target, what)
        saving = h.get("saving_vs_average_s") or 0
        if saving < MIN_SAVING_S or h.get("platforms_agree") is False or (h.get("placement") or {}).get("zone_holds") is False:
            return None
        # Checks on the platform (api/carriage_checks.py): a car reported wrong is held back (the zone stays), a
        # zone reported wrong drops the advice, a hint checked right says so. Until the table is rebuilt.
        checked = carriage_checks.status(h)
        if checked and checked["status"] == "none":
            return None
        if checked and checked["status"] == "zone":
            h = {**h, "car": None, "label": h["zone"]}
        flags = h.get("flags", [])
        terminus = any(f.startswith("terminus") for f in flags)
        layout = any(f.startswith("layout") for f in flags)
        reasons = ([tr("the train ends here and may arrive at either platform",
                       "el tren termina aquí y puede llegar a cualquiera de los andenes")] if terminus else []) + \
                  ([tr("the station model shows its 2009–2021 layout", "el modelo de la estación muestra su distribución de 2009–2021")]
                   if layout else [])
        basis = {"model": tr("Estimated from Albert Guillaumes Marcer's 3D model of the station",
                             "Estimado con el modelo 3D de la estación de Albert Guillaumes Marcer"),
                 "drawing": tr("Estimated from Albert Guillaumes Marcer's drawing of the station",
                               "Estimado con el dibujo de la estación de Albert Guillaumes Marcer")}.get(h.get("geometry_source"))
        return {
            "label": h["label"], "zone": h["zone"], "car": h.get("car"), "cars": h.get("cars"),
            "position": h["position"],
            # Without a car number the advice is the zone: show that third of the train.
            "good_range": h.get("good_range") if h.get("car") else ZONE_SPAN.get(h["zone"], h.get("good_range")),
            "saving_s": round(saving), "saving_vs_worst_s": round(h.get("saving_s") or 0),
            "target": "exit" if target.startswith("exit:") else "line", "target_name": what,
            "station": leg.get("to"), "access_kind": (h.get("access") or {}).get("kind"),
            "weak": bool(reasons), "weak_reason": "; ".join(reasons) if reasons else None, "basis": basis,
            # What a check on the platform files this hint under (POST /api/carriage/checks), and what it can say.
            "station_key": h.get("station", alight), "line": h.get("line", leg["line"]), "direction": h.get("direction"),
            "target_key": h.get("target_key"), "geometry_source": h.get("geometry_source"), "checked": checked,
            "check_targets": check_targets(h.get("station", alight), h.get("line", leg["line"]), h["direction"], h["target_key"])
            if h.get("direction") and h.get("target_key") else [],
        }
    return None


def _estimated(h: dict, leg: dict, alight: str, target: str, what: str) -> dict | None:
    """The advice for an estimated row (a station without a walking graph: carriage.py), or None where the table
    holds it back or a check on the platform said its zone was wrong (a "car N" check in another zone counts as
    wrong). A zone only, no saving: the route card words it as a likely zone, estimated."""
    if not h.get("advise"):
        return None
    checked = carriage_checks.status(h)
    if checked and checked["status"] in ("none", "zone"):  # "zone" can't happen without a car; be safe
        return None
    flags = h.get("flags", [])
    terminus = any(f.startswith("terminus") for f in flags)
    reasons = [tr("the train ends here and may arrive at either platform",
                  "el tren termina aquí y puede llegar a cualquiera de los andenes")] if terminus else []
    return {
        "label": h["zone"], "zone": h["zone"], "car": None, "cars": h.get("cars"), "position": h["position"],
        "good_range": ZONE_SPAN.get(h["zone"], h.get("good_range")), "saving_s": None, "saving_vs_worst_s": None,
        "target": "exit", "target_name": what, "station": leg.get("to"), "access_kind": None,
        "weak": bool(reasons), "weak_reason": "; ".join(reasons) if reasons else None,
        "estimated": True,
        "basis": tr("Estimated from where the station's street exits and halls are on the map, not from a plan of the "
                    "platform; not checked on the platform yet",
                    "Estimado a partir de dónde están en el mapa las salidas y los vestíbulos de la estación, no de un "
                    "plano del andén; aún sin comprobar en el andén")
        if not (checked and checked["status"] == "confirmed") else
        tr("Estimated from where the station's street exits and halls are on the map, not from a plan of the platform",
           "Estimado a partir de dónde están en el mapa las salidas y los vestíbulos de la estación, no de un plano del andén"),
        "station_key": h.get("station", alight), "line": h.get("line", leg["line"]), "direction": h.get("direction"),
        "target_key": h.get("target_key"), "geometry_source": "estimate", "checked": checked,
        "check_targets": check_targets(h.get("station", alight), h.get("line", leg["line"]), h["direction"], h["target_key"])
        if h.get("direction") and h.get("target_key") else [],
    }


def check_targets(station: str, line: str, did: str, first: str) -> list[dict]:
    """What a check may say it was looking for at this station, getting off `line` (direction `did`): `first` (the
    hint's own target), then the station's exits and line changes: {"key", "kind": "exit" | "line", "name" (an
    exit's), "line" and "towards" (a change's, where its direction is known)}."""
    targets = carriage.directions(station, line).get(did, {}).get("targets", {})
    with_dir = {k.split(":")[1].split("/")[0] for k in targets if k.startswith("line:") and "/" in k}
    out = []
    for k in targets:
        if k.startswith("exit:"):
            out.append({"key": k, "kind": "exit", "name": k[5:]})
            continue
        other, _, way = k[5:].partition("/")
        if not way and other in with_dir and k != first:
            continue  # "line:X" (mean over its platforms) where its directions are listed
        towards = carriage.directions(station, other).get(way, {}).get("towards_name") if way else None
        if way and towards is None:  # a direction that doesn't arrive here (it starts here): its itinerary's end
            towards = (carriage.table()["itineraries"].get(other, {}).get(way, {}).get("stations") or [None])[-1]
            towards = towards.title() if towards else None
        out.append({"key": k, "kind": "line", "line": other, "towards": towards})
    out.sort(key=lambda x: (x["key"] != first, x["kind"] != "exit", x["key"]))
    return out


def annotate(it: dict) -> None:
    """Add `carriage` to the itinerary's Metro rides that have advice."""
    for i, leg in enumerate(it["legs"]):
        h = for_ride(it["legs"], i)
        if h:
            leg["carriage"] = h
