"""When should I leave? The chance of arriving by a deadline against the time you leave, for an arrive-by plan.

Each of a plan's top options is simulated again at every whole minute of a window of leave times. The option
is kept as it is (same lines, stops and changes): leaving earlier or later only moves the start of the walk,
so walks, changes and the waits for frequency lines shift with it, while a timetabled leg (Cercanías, Metro
Ligero) catches whichever train is there when you are, which makes the curve step at its departures. The
planner lists only the next dozen trains after its own leave time, so a timetabled leg gets its own list here,
every train between its two stops over the whole window (plus the late-running lookback before it and 45
minutes after), the same list at every leave time.

Common random numbers: every leave time uses the same seed and the same legs, so each simulated run (its
walking speed, waits, train lateness) is the same person leaving a minute earlier or later. A run that left
later never arrives earlier unless a later train is faster (an express overtaking), so the curve falls
monotonically with leave time instead of wobbling with sampling noise, and the recommendation reads off it.
"""

import time

import numpy as np

from madridsim.routing.model import FreqRoute, get_model
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.planner import LATE_LOOKBACK_S, service_time

TARGETS = (80, 90, 95, 99)  # percent: "leave by ... for 95%"
STEP_S = 60
OPTIONS = 3  # top options that get a curve
RUNS = 1000
SEED = 7  # simulate()'s default: the curve agrees with the cards' on-time figures at their leave time
EARLY_MARGIN_MIN = 12  # window starts this long before the deadline minus the option's 90th-percentile time
LATE_MARGIN_MIN = 2  # and ends this long after the deadline minus its 10th-percentile time
EXTEND_MIN = 15  # widened by this, at most MAX_EXTEND times a side, until it shows 99% and drops under 70%
MAX_EXTEND = 2
MAX_POINTS = 90
AFTER_S = 45 * 60  # trains listed after the latest planned time at the platform (a run later still takes the last)


def train_window(model, midnight_ts: float, board: str, alight: str, lo: float, hi: float) -> list[tuple[float, float, str]]:
    """Every timetabled train from stop `board` to stop `alight` (any route serving both, in that order)
    leaving between instants `lo` and `hi`: [(departure, arrival, line)], times as instants, sorted."""
    out = []
    alight_pos = {ri: pos for ri, pos in model.routes_by_stop.get(alight, ())}
    for ri, pos in model.routes_by_stop.get(board, ()):
        route = model.routes[ri]
        j = alight_pos.get(ri, -1)
        if isinstance(route, FreqRoute) or j <= pos:
            continue
        for _trip, arr, dep in route.trips:
            d = midnight_ts + dep[pos]
            if lo <= d <= hi:
                out.append((d, midnight_ts + arr[j], route.line))
    out.sort()
    return out


def window_legs(legs: list[dict], model, midnight_ts: float, shift_lo: float, shift_hi: float) -> list[dict]:
    """The legs with each timetabled leg's trains widened to cover leaving `shift_lo`..`shift_hi` seconds from
    the planned time. Legs the model can't place (no stop ids) keep the planner's lists."""
    out = []
    for leg in legs:
        if leg.get("type") == "ride" and leg.get("kind") == "timetable" and model is not None \
                and leg.get("from_stop") in model.stops and leg.get("to_stop") in model.stops:
            ready = leg.get("ready") or leg["depart"]
            trains = train_window(model, midnight_ts, leg["from_stop"], leg["to_stop"],
                                  ready + shift_lo - LATE_LOOKBACK_S, ready + shift_hi + AFTER_S)
            if trains:  # each train's line too, as the planner gives them (simulate correlates a line's lateness)
                leg = {**leg, "departures": [(d, a) for d, a, _ in trains], "departure_lines": [ln for *_, ln in trains],
                       "earlier_departures": [], "earlier_departure_lines": []}
        out.append(leg)
    return out


def on_time_at(legs: list[dict], times, arrive_by: float, dists: Distributions, runs: int = RUNS,
               seed: int = SEED) -> list[float]:
    """Chance of arriving by `arrive_by` leaving at each of `times`, the same seed (common random numbers)."""
    return [simulate(legs, float(t), dists, runs=runs, arrive_by=arrive_by, seed=seed)["on_time"] for t in times]


def latest_leave(times, probs, target: float):
    """The latest leave time that still gives at least `target` (0..1): the last time before the curve first
    drops under it, so a blip back above the target later on is never recommended. None if even the
    earliest time falls short."""
    best = None
    for t, p in zip(times, probs):
        if p + 1e-9 < target:
            break
        best = t
    return best


def _minute(ts: float, up: bool = False) -> float:
    m = ts / 60
    return float((np.ceil(m) if up else np.floor(m)) * 60)


def option_curve(it: dict, arrive_by: float, dists: Distributions, model, midnight_ts: float,
                 runs: int = RUNS, seed: int = SEED) -> dict | None:
    """One option's curve: {times, on_time, leave_by: {"95": ts | None, ...}}."""
    legs, sim = it.get("legs"), it.get("sim") or {}
    if not legs or sim.get("p10") is None:
        return None
    start = _minute(arrive_by - (sim["p90"] + EARLY_MARGIN_MIN) * 60)
    end = _minute(arrive_by - (sim["p10"] - LATE_MARGIN_MIN) * 60, up=True)
    if (end - start) / STEP_S + 1 > MAX_POINTS:
        start = end - (MAX_POINTS - 1) * STEP_S
    planned = legs[0]["depart"]
    reach = MAX_EXTEND * EXTEND_MIN * 60
    wl = window_legs(legs, model, midnight_ts, start - reach - planned, end + reach - planned)

    times = [float(t) for t in np.arange(start, end + 1, STEP_S)]
    probs = on_time_at(wl, times, arrive_by, dists, runs, seed)
    for _ in range(MAX_EXTEND):  # earlier until it shows 99%, later until it drops under 70%
        grow_early, grow_late = probs[0] < 0.99, probs[-1] > 0.7
        if not (grow_early or grow_late) or len(times) >= MAX_POINTS:
            break
        if grow_early:
            more = [float(t) for t in np.arange(times[0] - EXTEND_MIN * 60, times[0], STEP_S)]
            times, probs = more + times, on_time_at(wl, more, arrive_by, dists, runs, seed) + probs
        if grow_late:
            more = [float(t) for t in np.arange(times[-1] + STEP_S, times[-1] + EXTEND_MIN * 60 + 1, STEP_S)]
            times, probs = times + more, probs + on_time_at(wl, more, arrive_by, dists, runs, seed)
    return {
        "times": times, "on_time": [round(float(p), 3) for p in probs],
        "leave_by": {str(k): latest_leave(times, probs, k / 100) for k in TARGETS},
    }


def leave_curves(result: dict, dists: Distributions, runs: int = RUNS, options: int = OPTIONS, seed: int = SEED) -> dict | None:
    """Add `leave_curve` to the top `options` itineraries of an arrive-by plan (`planner.plan` output) and
    return the summary: {targets, runs, step_s, best: {"95": {"option": i, "leave": ts}, ...}, ms}. `best` is
    the option that lets you leave latest for each target (ties: the higher-ranked)."""
    arrive_by, its = result.get("arrive_by"), result.get("itineraries") or []
    if not arrive_by or not its:
        return None
    t0 = time.perf_counter()
    midnight, _ = service_time(result["depart"])
    try:
        model = get_model(midnight.date())
    except Exception:  # noqa: BLE001 - no timetable to widen: the planner's train lists still give a curve
        model = None
    best: dict[str, dict] = {}
    for i, it in enumerate(its[:options]):
        curve = option_curve(it, arrive_by, dists, model, midnight.timestamp(), runs, seed)
        if curve is None:
            continue
        it["leave_curve"] = curve
        for k, ts in curve["leave_by"].items():
            if ts is not None and (k not in best or ts > best[k]["leave"]):
                best[k] = {"option": i, "leave": ts}
    return {"targets": list(TARGETS), "runs": runs, "step_s": STEP_S, "seed": seed, "best": best,
            "ms": round((time.perf_counter() - t0) * 1000)}
