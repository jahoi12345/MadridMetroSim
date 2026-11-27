"""Independent earliest-arrival search used only to validate RAPTOR.

A plain time-dependent Dijkstra over the same Model, with the same rules (expected wait on frequency
routes, next departure on timetabled ones, no two walks in a row, the walk to the destination starts
where the last ride ends) but no rounds, no route scanning and no pruning tricks. On the same inputs it
must never find an earlier arrival than RAPTOR, unless the best journey needs more vehicles than
RAPTOR's round limit.
"""

import heapq
import math

from madridsim.routing.model import FreqRoute, Model, TransferWalk


def earliest_arrival(model: Model, sources: dict[str, float], egress: dict[str, float]) -> tuple[float, int]:
    """(earliest arrival at the destination, vehicles used on that journey)."""
    # State: (stop, how it was reached), so a later ride arrival isn't hidden by an earlier walk or the
    # walk from the start: only a ride can end the journey.
    best: dict[tuple[str, str], float] = {}
    heap = [(t, s, "start", 0) for s, t in sources.items()]
    heapq.heapify(heap)
    dest, dest_vehicles = math.inf, 0
    while heap:
        t, s, how, n = heapq.heappop(heap)
        if t >= dest or t > best.get((s, how), math.inf):
            continue
        best[(s, how)] = t
        e = egress.get(s) if how == "ride" else None
        e = e(t) if callable(e) else e  # exits have opening hours: the way out can depend on the time
        if e is not None and t + e < dest:
            dest, dest_vehicles = t + e, n
        if how == "ride":  # as in RAPTOR: no transfer walk straight after the walk from the start
            for other, sec, _, _ in model.footpaths.get(s, ()):
                if isinstance(sec, TransferWalk):  # on streets, through exits open at the time
                    o = sec.best(t)
                    if o is None:
                        continue
                    sec = o[0]
                if t + sec < best.get((other, "walk"), math.inf):
                    heapq.heappush(heap, (t + sec, other, "walk", n))
        for ri, pos in model.routes_by_stop.get(s, ()):
            route = model.routes[ri]
            if isinstance(route, FreqRoute):
                b = route.band_for(t - route.bands[0].offsets[pos])
                if b is None:
                    continue
                board = max(t + b.headway / 2, b.start + b.offsets[pos])
                t0 = board - b.offsets[pos]
                if t0 >= b.end:
                    continue
                arrivals = ((route.stops[j], t0 + b.offsets[j]) for j in range(pos + 1, len(route.stops)))
            else:
                k = route.earliest_trip(pos, t)
                if k is None:
                    continue
                arr = route.trips[k][1]
                arrivals = ((route.stops[j], arr[j]) for j in range(pos + 1, len(route.stops)))
            for stop, a in arrivals:
                if a < best.get((stop, "ride"), math.inf) and a < dest:
                    heapq.heappush(heap, (a, stop, "ride", n + 1))
    return dest, dest_vehicles
