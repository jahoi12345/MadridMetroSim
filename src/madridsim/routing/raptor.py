"""RAPTOR (round-based public transit routing; Delling, Pajor & Werneck 2012) over a Model.

Round k finds the earliest arrival at every stop using at most k vehicles. Walking transfers are
relaxed after each round. The result is a Pareto set: fastest journey for each number of vehicles,
kept only when it arrives earlier than any journey with fewer.

Frequency routes (FreqRoute) are boarded with the expected wait (headway / 2). The boarded "virtual
vehicle" is identified by its departure time t0 from the route's first stop; arrival at position j
is t0 + offset[j].
"""

import math
from dataclasses import dataclass

from madridsim.routing.model import FreqRoute, Model, TransferWalk

INF = math.inf


@dataclass
class Label:
    kind: str  # "access" | "ride" | "walk"
    # ride: route index, boarding position, alighting position, board time, alight time, vehicle id
    route: int = -1
    board_pos: int = -1
    alight_pos: int = -1
    board_time: float = 0.0
    time: float = 0.0
    vehicle: object = None  # trip index (TripRoute) or (t0, band index) (FreqRoute)
    wait: float = 0.0  # expected wait before boarding (frequency routes)
    # walk: previous stop and walk seconds; access: walk seconds from the origin
    from_stop: str = ""
    seconds: float = 0.0
    walk_kind: str = ""
    metres: float = 0.0
    access_pair: tuple[int, int] | None = None  # walk between stops: (exit of from_stop, entrance of this stop)
    live: bool = False  # ride boarded at a live arrival time instead of the expected wait (see routing/live.py)


def raptor(model: Model, sources: dict[str, float], egress: dict[str, float], max_rounds: int = 5,
           exclude: frozenset = frozenset(), no_boarding: frozenset = frozenset(), live: dict | None = None):
    """exclude: route indices not to use at all. no_boarding: (route index, stop) pairs where boarding
    is not allowed (used to look for alternatives without banning a whole line). live: (route index, stop)
    -> routing.live.LiveWait, the vehicles expected there; the first ride (round 1) boards the first one
    not gone by the time the passenger is ready, instead of waiting half a headway."""
    """sources: stop -> time ready at the platform. egress: stop -> seconds from that stop to the destination,
    or a function of the arrival time returning seconds or None (exits have opening hours).
    Returns (labels per round, best arrival at destination per round, and per round the (stop, ride label)
    the journey gets off at, or None; pass both to `reconstruct`)."""
    tau: list[dict[str, float]] = [dict(sources)]
    labels: list[dict[str, Label]] = [{s: Label("access", time=t) for s, t in sources.items()}]
    best = dict(sources)
    dest_best, dest_by_round, dest_end = INF, [], []
    # No walking transfer straight after the walk from the start, or straight before the walk to the
    # destination: those walks already reach every stop within range on the real footpath network
    # (chaining a crow-fly transfer onto them only adds noise, e.g. a "transfer" to a bus stop used as a
    # waypoint for the walk out). So a journey ends where its last ride does.
    marked = set(sources)
    live_by_route: dict[int, dict] = {}
    for (ri, stop), lw in (live or {}).items():
        live_by_route.setdefault(ri, {})[stop] = lw
    for k in range(1, max_rounds + 1):
        tau.append(dict(tau[k - 1]))  # arrivals with fewer vehicles still count (labels hold only new ones)
        labels.append({})
        queue: dict[int, int] = {}
        for s in marked:
            for ri, pos in model.routes_by_stop.get(s, ()):
                if ri not in exclude and pos < queue.get(ri, 1 << 30):
                    queue[ri] = pos
        marked = set()
        prev = tau[k - 1]
        # Best way off a vehicle this round. A ride arrival counts even when a walk reached the same stop
        # earlier (that walk can't end the journey).
        end = [dest_by_round[-1] if dest_by_round else INF, None]

        def alight(s, t, label):
            e = egress.get(s)
            if callable(e):
                e = e(t)
            if e is not None and t + e < end[0]:
                end[0], end[1] = t + e, (s, label)

        for ri, pos0 in queue.items():
            route = model.routes[ri]
            blocked = {s for r, s in no_boarding if r == ri} if no_boarding else ()
            if isinstance(route, FreqRoute):
                _scan_freq(ri, route, pos0, prev, tau[k], labels[k], best, marked, dest_best, blocked, alight,
                           live_by_route.get(ri) if k == 1 else None)
            else:
                _scan_trips(ri, route, pos0, prev, tau[k], labels[k], best, marked, dest_best, blocked, alight)
        _relax_footpaths(model, tau[k], labels[k], best, marked, dest_best)
        dest_by_round.append(end[0])
        dest_end.append(end[1])
        dest_best = min(dest_best, end[0])
        if not marked:
            break
    return labels, dest_by_round, dest_end


def _improve(s, t, k_tau, k_labels, best, marked, dest_best, label):
    if t < best.get(s, INF) and t < dest_best:
        k_tau[s] = t
        best[s] = t
        k_labels[s] = label
        marked.add(s)


def _scan_trips(ri, route, pos0, prev, k_tau, k_labels, best, marked, dest_best, blocked=(), alight=None):
    trip, board_pos = None, -1
    for i in range(pos0, len(route.stops)):
        s = route.stops[i]
        if trip is not None:
            arr = route.trips[trip][1][i]
            label = Label("ride", ri, board_pos, i, route.trips[trip][2][board_pos], arr, trip)
            _improve(s, arr, k_tau, k_labels, best, marked, dest_best, label)
            if alight:
                alight(s, arr, label)
        ready = None if s in blocked else prev.get(s)
        if ready is not None and (trip is None or ready <= route.trips[trip][2][i]):
            j = route.earliest_trip(i, ready)
            if j is not None and (trip is None or route.trips[j][2][i] < route.trips[trip][2][i]):
                trip, board_pos = j, i


def _scan_freq(ri, route, pos0, prev, k_tau, k_labels, best, marked, dest_best, blocked=(), alight=None, live=None):
    t0, band, board_pos, board_time, wait, seen = None, None, -1, 0.0, 0.0, False
    for i in range(pos0, len(route.stops)):
        s = route.stops[i]
        if t0 is not None:
            arr = t0 + band.offsets[i]
            label = Label("ride", ri, board_pos, i, board_time, arr, (t0, route.bands.index(band)), wait, live=seen)
            _improve(s, arr, k_tau, k_labels, best, marked, dest_best, label)
            if alight:
                alight(s, arr, label)
        ready = None if s in blocked else prev.get(s)
        if ready is None:
            continue
        lw = live.get(s) if live else None
        dep = lw.departure_after(ready) if lw else None
        if dep is not None:  # a vehicle expected at the platform (display / estimate), not the expected wait
            b = route.band_for(dep - route.bands[0].offsets[i]) or route.bands[-1]
            board = dep
        else:
            b = route.band_for(ready - route.bands[0].offsets[i])
            if b is None:
                continue
            board = max(ready + b.headway / 2, b.start + b.offsets[i])
        cand = board - b.offsets[i]
        if dep is None and cand >= b.end:
            # Past the band's last vehicle: the next band's (else a ride ready in a band's last half headway,
            # Line 8 at Colombia on a Sunday at 22:00, found no train at all).
            b = route.band_for(cand)
            if b is None:
                continue
            board = max(ready + b.headway / 2, b.start + b.offsets[i])
            cand = board - b.offsets[i]
        # Switch vehicles if this one leaves stop i earlier than the one we're on. (Comparing departure
        # times at the first stop is wrong when bands have different running times, e.g. EMT by hour.)
        if t0 is None or board < t0 + band.offsets[i]:
            t0, band, board_pos, board_time, wait, seen = cand, b, i, board, board - ready, dep is not None


def _relax_footpaths(model, k_tau, k_labels, best, marked, dest_best):
    for s in list(marked):
        if s not in k_tau:
            continue
        base = k_tau[s]
        if k_labels[s].kind == "walk":
            continue  # no chained walks
        for other, sec, kind, metres in model.footpaths.get(s, ()):
            pair = None
            if isinstance(sec, TransferWalk):  # on streets, through exits open at the time
                o = sec.best(base)
                if o is None:
                    continue
                sec, metres, pair = o[0], o[1], (o[2], o[3])
            _improve(other, base + sec, k_tau, k_labels, best, marked, dest_best,
                     Label("walk", time=base + sec, from_stop=s, seconds=sec, walk_kind=kind, metres=metres,
                           access_pair=pair))


def reconstruct(model: Model, labels, k: int, stop: str, last: Label | None = None) -> list[tuple[str, Label]]:
    """Chain of (stop, label) from the access stop to `stop` for a journey found in round k. `last`: the
    ride label it got off with (raptor's per-round end), when that isn't the stop's best label."""
    chain = []
    while True:
        while last is None and stop not in labels[k]:  # reached in an earlier round
            k -= 1
        lab, last = last or labels[k][stop], None
        chain.append((stop, lab))
        if lab.kind == "access":
            break
        if lab.kind == "walk":
            stop = lab.from_stop
            continue
        route = model.routes[lab.route]
        stop = route.stops[lab.board_pos]
        k -= 1  # the boarding stop was reached with one vehicle fewer
    return list(reversed(chain))
