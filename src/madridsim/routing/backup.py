"""Backup plans and tight changes for the route card: "if you miss the 08:45 at Atocha, ..." and "hurry at Atocha".

Which rides can be missed: a timetabled train (Cercanías, Metro Ligero) is missed when the Monte Carlo run boards
a train scheduled after the planned one (a late-running earlier train that is still there counts as caught). A
frequency line has no train to miss, you just wait for the next, so only long-headway ones count (a bus every 10
minutes or more, night buses): one is "missed" when the run waits FREQ_MISS_S longer than the plan's wait, which
is what having just missed one feels like (with live estimates, the vehicle the plan aims for has gone).

For each such ride missed in more than RISK_MIN of the runs (and where missing costs at least MIN_EXTRA_S at the
destination), the ride gets `backup` (see `assess`):
- p_miss, and what missing costs: the next train (timetabled) or the headway, and the median arrival of the runs
  that caught it against those that missed it;
- hurry: a change is tight when P(catch) is within TIGHT and walking it HURRY_FACTOR faster (the same runs,
  re-simulated with that change's walk shortened) raises P(catch) by HURRY_MIN_GAIN or more;
- alternative (the top TOP options only, `alternatives`): a search from the boarding stop at the time the runs
  that missed find out, without the missed line, kept when its simulated median arrival beats waiting (`waiting`:
  the plan's later trains from that moment, simulated the same way) by ALT_MIN_SAVING_S. Cached per stop, time
  slot and destination.

`assess` runs inside planner._finish (it needs the same simulation, live data included); `alternatives` after
the ranking, on the options shown first.
"""

from __future__ import annotations

import copy
import math
import threading
import time

import numpy as np

RISK_MIN = 0.10  # P(miss) below this: no backup
LONG_HEADWAY_S = 600  # frequency rides at least this far apart can be "missed"
FREQ_MISS_S = 300  # ... when the wait is this much longer than planned
MIN_EXTRA_S = 180  # missing must cost at least this at the destination (else the next train is right behind)
TIGHT = (0.30, 0.85)  # P(catch) of a change worth hurrying for
HURRY_FACTOR = 1.2  # walking that much faster on the change
HURRY_MIN_GAIN = 0.08  # 8 points: with the logged lateness, a 2-8 min change rarely gains more (max seen 9)
TOP = 2  # options that get an alternative search
ALT_RUNS = 200
ALT_ACCESS_M = 600  # the alternative starts from the stop: other stops within this walk
ALT_MIN_SAVING_S = 180
ALT_MAX = 2  # alternative journeys simulated per missed ride (fastest for 1, 2, ... vehicles)
CACHE_TTL_S = 600
CACHE_MAX = 256
SLOT_S = 120  # alternatives within this of each other share a cache entry

_cache: dict[tuple, tuple[float, dict | None]] = {}
_lock = threading.Lock()


def can_miss(leg: dict) -> bool:
    """A ride where missing the planned vehicle is a thing: timetabled, or a frequency line with a long headway."""
    if leg.get("type") != "ride":
        return False
    if leg.get("kind") == "timetable":
        return bool(leg.get("departures"))
    return leg.get("kind") == "frequency" and (leg.get("headway") or 0) >= LONG_HEADWAY_S


def caught(leg: dict, stat: dict) -> np.ndarray | None:
    """Per run: did it board the vehicle the plan aims for? (`stat`: the ride's montecarlo leg_stats entry.)"""
    if leg.get("kind") == "timetable":
        return None if "boarded" not in stat else stat["boarded"] <= leg["depart"] + 1
    if "wait" not in stat:
        return None
    return stat["wait"] <= (leg.get("wait") or 0) + FREQ_MISS_S


def next_departure(leg: dict) -> dict | None:
    """The next listed train after the planned one: {depart, arrive, line, later_min} (minutes later at the stop
    you get off), or for a frequency ride {every_min}."""
    if leg.get("kind") == "frequency":
        # Rounded half up, as the ride's own "every N min" (web legLabels.mins: Math.round): Python's round()
        # rounds 10.5 to 10, so a 630 s headway said "every 11 min" on the ride and "every 10 min" here.
        return {"every_min": max(1, math.floor(leg["headway"] / 60 + 0.5))}
    lines = leg.get("departure_lines") or [leg.get("line")] * len(leg.get("departures") or [])
    for (d, a), line in zip(leg.get("departures") or [], lines):
        if d > leg["depart"] + 30:
            return {"depart": d, "arrive": a, "line": line, "later_min": round((a - leg["arrive"]) / 60, 1)}
    return None


def _change_legs(legs: list[dict], i: int) -> list[int]:
    """Indices of the change walks between the ride before ride i and ride i (none for the first ride)."""
    out = []
    for j in range(i - 1, -1, -1):
        if legs[j]["type"] == "ride":
            return out
        if legs[j]["type"] == "transfer":
            out.append(j)
    return []  # reached the start: the first ride, nothing to hurry on


def _hurried(legs: list[dict], idx: list[int]) -> list[dict]:
    """The legs with the changes `idx` walked HURRY_FACTOR faster (live data copied, so the original's stats stay)."""
    out = []
    for j, leg in enumerate(legs):
        leg = dict(leg)
        if j in idx:
            leg["metres"] = leg.get("metres", 0) / HURRY_FACTOR
            leg["seconds"] = leg.get("seconds", 0) / HURRY_FACTOR
        if leg.get("_live") is not None:
            leg["_live"] = copy.copy(leg["_live"])
        out.append(leg)
    return out


def assess(it: dict, stats: list[dict], depart_ts: float, dists, runs: int, arrive_by: float | None) -> None:
    """Add `backup` to the rides of `it` that may be missed, from `stats` (montecarlo.simulate's leg_stats for
    it["legs"]). Must run before the legs' private `_live` data is dropped (the hurry re-simulation uses it)."""
    from madridsim.routing.montecarlo import simulate

    legs = it["legs"]
    if len(stats) != len(legs) + 1:
        return
    arrive = stats[-1]["arrive"]
    for i, leg in enumerate(legs):
        if not can_miss(leg):
            continue
        ok = caught(leg, stats[i])
        if ok is None:
            continue
        p_miss = float((~ok).mean())
        if p_miss <= RISK_MIN:
            continue
        arr_caught = float(np.median(arrive[ok])) if ok.any() else None
        arr_missed = float(np.median(arrive[~ok]))
        if arr_caught is not None and arr_missed - arr_caught < MIN_EXTRA_S:
            continue
        nxt = next_departure(leg)
        if leg.get("kind") == "timetable":
            miss_at = float(np.median(stats[i]["ready"][~ok]))  # on the platform, the train gone
        else:
            miss_at = leg["depart"] + FREQ_MISS_S  # "no bus by then"
        b = {"p_miss": round(p_miss, 2), "planned": leg["depart"], "next": nxt, "miss_at": miss_at,
             "arrive_caught": arr_caught, "arrive_missed": arr_missed,
             "extra_min": round((arr_missed - arr_caught) / 60, 1) if arr_caught is not None else None}
        p_catch = 1 - p_miss
        change = _change_legs(legs, i)
        if change and TIGHT[0] <= p_catch <= TIGHT[1]:
            fast = []
            simulate(_hurried(legs, change), depart_ts, dists, runs=runs, arrive_by=arrive_by, leg_stats=fast)
            ok_fast = caught(leg, fast[i]) if len(fast) == len(legs) + 1 else None
            if ok_fast is not None:
                p_fast = float(ok_fast.mean())
                if p_fast - p_catch >= HURRY_MIN_GAIN:
                    b["hurry"] = {"at": legs[change[-1]]["from"], "p_catch": round(p_catch, 2), "p_fast": round(p_fast, 2),
                                  "faster_pct": round((HURRY_FACTOR - 1) * 100)}
        leg["backup"] = b


# ---------- the alternative from the stop ----------

def alternatives(itineraries: list[dict], model, midnight, d_lat: float, d_lon: float, dists, alerts=None) -> None:
    """For the rides with a `backup` in `itineraries` (pass the top TOP): what to do instead of waiting, if
    anything beats it (`backup.alternative`). Waiting is timed the way the alternative is (`waiting`), from the
    same moment with fresh runs: the runs that missed are the slow walkers and the unlucky ones, so their own
    arrival would flatter any alternative."""
    for it in itineraries:
        for i, leg in enumerate(it["legs"]):
            b = leg.get("backup")
            if not b or "alternative" in b or leg.get("from_stop") not in model.stops:
                continue
            wait = waiting(it["legs"], i, b["miss_at"], dists)
            if wait is not None:
                b["arrive_waiting"] = wait
            base = wait if wait is not None else b["arrive_missed"]
            alt = _cached_alternative(model, midnight, leg, b["miss_at"], d_lat, d_lon, dists, alerts)
            if alt and alt["arrive_p50"] <= base - ALT_MIN_SAVING_S:
                b["alternative"] = {**alt, "saves_min": round((base - alt["arrive_p50"]) / 60, 1)}


def waiting(legs: list[dict], i: int, at: float, dists) -> float | None:
    """Median arrival (instant) of staying on the plan after missing timetabled ride i: on the platform at `at`,
    the trains after the planned one, then the rest of the legs, simulated ALT_RUNS times. None for a frequency
    ride (its own missed runs already carry the long wait) or with no later train listed."""
    from madridsim.routing.montecarlo import simulate

    leg = legs[i]
    if leg.get("kind") != "timetable":
        return None
    lines = leg.get("departure_lines") or [leg.get("line")] * len(leg["departures"])
    later = [(d, line) for d, line in zip(leg["departures"], lines) if d[0] > leg["depart"] + 1]
    if not later:
        return None
    ride = {**leg, "departures": [d for d, _ in later], "departure_lines": [line for _, line in later],
            "earlier_departures": [], "earlier_departure_lines": []}
    rest = [ride] + [{k: v for k, v in l.items() if k != "_live"} for l in legs[i + 1:]]
    return simulate(rest, at, dists, runs=ALT_RUNS)["arrive_p50"]


def _barred_lines(leg: dict) -> set[tuple[str, str]]:
    return {(leg["mode"], leg["line"]), *((leg["mode"], x) for x in leg.get("also") or ())}


def _alerts_key(alerts) -> tuple | None:
    """A content key for an AlertBook: its EMT alerts' and traffic incidents' ids."""
    if alerts is None:
        return None
    return (tuple(sorted(str(a.get("alert_id")) for a in getattr(alerts, "emt", ()))),
            tuple(sorted(str(i.get("id")) for i in getattr(alerts, "incidents", ()))))


def _cached_alternative(model, midnight, leg, ts, d_lat, d_lon, dists, alerts):
    # the model's view (avoided modes, step-free, walking speed: routing/prefs.py), the simulated walking speed
    # and the alerts' content are part of the answer; id(alerts) could be reused by a later book
    key = (model.service_date, getattr(model, "prefs", None), round(getattr(dists, "walk_speed_mean", 0.0), 3),
           leg["from_stop"], leg["to_stop"], round(ts / SLOT_S), round(d_lat, 4), round(d_lon, 4),
           tuple(sorted(_barred_lines(leg))), _alerts_key(alerts))
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
    alt = _alternative(model, midnight, leg, ts, d_lat, d_lon, dists, alerts)
    with _lock:
        if len(_cache) >= CACHE_MAX:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[: CACHE_MAX // 4]:
                _cache.pop(k, None)
        _cache[key] = (now, alt)
    return alt


def _alternative(model, midnight, leg, ts, d_lat, d_lon, dists, alerts) -> dict | None:
    """The best journey from the ride's boarding stop leaving at instant `ts` that doesn't use the
    missed line: one RAPTOR search (the planner's alternatives would take eight), its fastest journeys for 1..ALT_MAX
    vehicles simulated ALT_RUNS times, the best median arrival. A compact summary, or None."""
    from madridsim.routing import alerts as service_alerts
    from madridsim.routing import planner
    from madridsim.routing.raptor import raptor, reconstruct

    stop = model.stops[leg["from_stop"]]
    t0 = ts - midnight.timestamp()
    access = planner._access(model, planner._walk_options(model, stop.lat, stop.lon, max_m=ALT_ACCESS_M), t0)
    egress_opts = planner._walk_options(model, d_lat, d_lon, reverse=True)
    if not access or not egress_opts:
        return None
    # The missed line is barred everywhere, not only at this stop: the vehicle you missed is ahead of you, and
    # walking to another stop of a frequency line would only reset the wait to the planner's expected one.
    barred = _barred_lines(leg)
    exclude = frozenset(ri for ri, r in enumerate(model.routes) if (r.mode, r.line) in barred)
    sources = {s: t0 + v[0] for s, v in access.items()}
    labels, by_round, ends = raptor(model, sources, planner._egress(model, egress_opts), exclude=exclude)
    best, found = math.inf, []
    for k, (arr, end) in enumerate(zip(by_round, ends), start=1):
        if end is None or arr >= best or len(found) >= ALT_MAX:
            continue
        best = arr
        s, last = end
        chain = reconstruct(model, labels, k, s, last)
        if not any(lab.kind == "ride" for _, lab in chain):
            continue
        way_out = planner._way_out(model, s, egress_opts[s], chain[-1][1].time)
        if way_out is None:
            continue
        it = planner._itinerary(model, chain, access, way_out, midnight, t0)
        service_alerts.annotate(it, alerts)
        found.append(planner._finish(it, ts, dists, ALT_RUNS, None))
    if not found:
        return None
    it = min(found, key=lambda x: x["sim"]["arrive_p50"])
    first = it["legs"][0]
    rides = [l for l in it["legs"] if l["type"] == "ride"]
    return {
        "summary": it["summary"], "depart": ts, "arrive_p50": it["sim"]["arrive_p50"], "arrive_p90": it["sim"]["arrive_p90"],
        "walk_first": {"to": first["to"], "metres": first["metres"], "seconds": first["seconds"]} if first["metres"] > 30 else None,
        "rides": [{k: r.get(k) for k in ("mode", "line", "color", "text_color", "headsign", "from", "to", "depart", "kind", "headway")}
                  for r in rides],
    }
