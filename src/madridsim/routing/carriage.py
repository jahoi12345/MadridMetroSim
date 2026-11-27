"""Which part of the train to ride in: the best position along the train for getting off close to an exit or a
line change, from the table scripts/build_carriage_hints.py builds (carriage_hints.json, next to this file).

    >>> hint("MONCLOA", "6", "ARGUELLES", "line:3")          # riding Line 6 towards Argüelles, changing to Line 3
    {'position': 0.0, 'label': 'car 1 of 6 (front)', 'saving_s': 49, ...}

Arguments:
- station_key: where you get off, as a network station key ("PLAZA DE CASTILLA") or a name ("Plaza de Castilla").
- line: the line you are riding ("3", "10", "R").
- towards: which way the train is going, as any station further along the line from here (the terminus, even
  when that is this station, the next stop, or anything in between; on the circular lines 6 and 12 the nearer way round wins, and a tie such as
  "Laguna" for Line 6 is ambiguous: None), a direction id from the table ("6-1/1", "10a/2": CRTM branch/sentido),
  or a GTFS direction_id (int; Metro feed: sentido - 1, and 6-1 / 6-2, 12-1 / 12-2 are 0 / 1). ride_direction()
  finds it from where you board and get off.
- target: "exit:<exit name>" (the CRTM exit name, as in exit_times.json; "exit:" may be left out), "line:<X>" (a
  change to line X, direction not known: mean over its platforms), or "line:<X>/<towards>" (a change to line X in a
  given direction, `towards` as above, resolved for line X at this station).

Stations without a walking graph have an estimate instead where CRTM's layers allow one
(scripts/build_carriage_hints.py, section 8): exits only, a zone only (never a car), estimated: True and
geometry_source "estimate"; no seconds or savings, and held back ("advise": False, estimate.held) where unsure.

Returns None where there is no advice: no walking graph and no estimate, a line or direction it doesn't serve, an
unknown target, a drawn platform too incomplete to place the train on, or a saving under the table's threshold
(min_saving_s, 20 s between the best and the worst position; pass include_weak=True to get those rows anyway, with
"advise": False). Otherwise a dict:
- position: 0 = front of the train (the end in the direction of travel) ... 1 = rear; good_range: the stretch of
  the train within good_within_s (5 s) of the best;
- zone ("front", "middle", "rear"), and car / cars / label: "car 2 of 6 (front)" where the train fills the platform
  (lines 1-7, 9, 10, R) and the car holds wherever along the drawn platform the train may really stop
  ("placement": slide_m, car_holds, zone_holds; see scripts/build_carriage_hints.py), else only the zone; never a
  car on lines 8, 11 and 12, whose short trains stop at a place along the 115 m platforms we don't know. Where not
  even the zone holds, "advise" is False;
- seconds_best / seconds_worst / seconds_average: walking seconds from the best, worst and average position;
  saving_s (best against worst), saving_vs_average_s (best against boarding anywhere);
- access: where the walk leaves the platform (platform id, position along the train, kind: stairs, escalator,
  lift, floor or passage);
- target_key: the table's own key for the target ("exit:<name>", "line:X", "line:X/<direction id>"), which
  carriage checks on the platform (api/carriage_checks.py) are filed under;
- context: station, line, direction id, towards (terminus key), towards_name, next stop, train (cars, length),
  platforms used and flags (terminus: arrival platform unknown; Spanish solution; layout: the station's geometry is
  known to be out of date; ...), and geometry_source ("model": Albert Guillaumes's 3D model, "drawing":
  hand-authored on his drawing, "estimate": from CRTM's exits and platform points alone, see above), estimated.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from madridsim.gtfs.network import normalize

TABLE = Path(__file__).with_name("carriage_hints.json")


@lru_cache(maxsize=1)
def table() -> dict:
    if not TABLE.exists():
        return {"stations": {}, "itineraries": {}}
    return json.loads(TABLE.read_text())


def _key(name: str) -> str:
    return normalize(str(name))


def _resolve(station: str, line: str, towards, directions: dict) -> str | None:
    """Direction id at `station` for `towards` (see the module docstring), or None if unknown or ambiguous."""
    if isinstance(towards, str) and towards in directions:
        return towards
    if isinstance(towards, int) or (isinstance(towards, str) and towards.strip().isdigit()):
        ids = [d for d, e in directions.items() if e["gtfs_direction_id"] == int(towards)]
        return ids[0] if len(ids) == 1 else None
    want = _key(towards)
    ends = [d for d, e in directions.items() if e.get("towards") == want]
    if len(ends) == 1:  # the terminus (also when you get off there); both ways round a circular line: see below
        return ends[0]
    itins = table()["itineraries"].get(line, {})
    best: list[tuple[int, str]] = []
    for did in directions:
        st = itins.get(did, {}).get("stations", [])
        if station not in st:
            continue
        # This station where the train arrives (the end of a circular itinerary, which starts there too).
        i = len(st) - 1 - st[::-1].index(station) if itins[did].get("circular") else st.index(station)
        ahead = st[i + 1:] + (st[1:i + 1] if itins[did].get("circular") else [])
        if want in ahead:
            best.append((ahead.index(want), did))
    best.sort()
    if not best or (len(best) > 1 and best[0][0] == best[1][0]):
        return None
    return best[0][1]


def directions(station_key: str, line: str) -> dict:
    """Direction id -> direction entry (towards, next, train, platforms, accesses, targets) for a line at a
    station: from its walking graph, else the table's estimate for it (geometry_source "estimate": exits only,
    zones only), else empty. A station with a graph never uses an estimate, even for a line its graph lacks."""
    t, key = table(), _key(station_key)
    if key in t["stations"]:
        return t["stations"][key].get(str(line), {})
    return t.get("estimates", {}).get(key, {}).get(str(line), {})


def hint(station_key: str, line: str, towards, target: str, *, include_weak: bool = False) -> dict | None:
    """Where to ride in the train to get off closest to `target` (see the module docstring). None if no advice."""
    station = _key(station_key)
    line = str(line)
    dirs = directions(station, line)
    if not dirs:
        return None
    did = _resolve(station, line, towards, dirs)
    if did is None:
        return None
    entry = dirs[did]
    targets = entry["targets"]
    if target.startswith("line:"):
        other, _, way = target[5:].partition("/")
        if way:
            ids = [t.split("/", 1)[1] for t in targets if t.startswith(f"line:{other}/")]
            # The direction of the line you change to, resolved at this station for that line.
            other_dirs = {i: {"gtfs_direction_id": table()["itineraries"].get(other, {}).get(i, {}).get("gtfs_direction_id")}
                          for i in ids}
            way_id = _resolve(station, other, int(way) if way.strip().isdigit() else way, other_dirs) if other_dirs else None
            key = f"line:{other}/{way_id}" if way_id else None
        else:
            key = f"line:{other}"
    else:
        name = target[5:] if target.startswith("exit:") else target
        key = f"exit:{name}" if f"exit:{name}" in targets else next(
            (t for t in targets if t.startswith("exit:") and _key(t[5:]) == _key(name)), None)
    row = targets.get(key) if key else None
    if row is None or not (row["advise"] or include_weak):
        return None
    return {**row, "station": station, "line": line, "direction": did, "target_key": key, "towards": entry["towards"],
            "towards_name": entry["towards_name"], "next": entry["next"], "train": entry["train"],
            "platforms": entry["platforms"], "flags": entry["flags"], "geometry_source": entry.get("geometry_source"),
            "estimated": entry.get("geometry_source") == "estimate"}


def ride_direction(line: str, board_key: str, alight_key: str) -> str | None:
    """Direction id of a ride on `line` from `board_key` to `alight_key` (the nearer way round on a circular line)."""
    alight = _key(alight_key)
    dirs = directions(alight, str(line))
    if not dirs:
        return None
    # Towards the boarding station from the alighting one is the opposite way; resolve from the boarding side.
    board = _key(board_key)
    itins = table()["itineraries"].get(str(line), {})
    best: list[tuple[int, str]] = []
    for did in dirs:
        st = itins.get(did, {}).get("stations", [])
        if board not in st or alight not in st:
            continue
        circ = itins[did].get("circular")
        i = st.index(board)
        ahead = st[i + 1:] + (st[1:i + 1] if circ else [])
        if alight in ahead:
            best.append((ahead.index(alight), did))
    best.sort()
    return best[0][1] if best else None


def hint_for_ride(line: str, board_key: str, alight_key: str, target: str, **kw) -> dict | None:
    """hint() for a ride on `line` from `board_key` to `alight_key`."""
    did = ride_direction(line, board_key, alight_key)
    return hint(alight_key, line, did, target, **kw) if did else None
