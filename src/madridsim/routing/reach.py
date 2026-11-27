"""Travel-time map: from one point at one time, the time you can count on to every part of the city.

"How far can I get in 30 minutes, 9 times in 10?" One search from the origin reaches every stop, each stop's
journey is timed by the planner's Monte Carlo model, and walking spreads those times from the stops' exits onto a
grid of GRID_M cells.

1. Transit, one to all. RAPTOR (routing/raptor.py) from the stops you can walk to, with no destination, gives every
   stop its fastest planned journey for each number of vehicles (the Pareto set the planner's first search finds).
   The journeys form a tree: each is its boarding stop's journey plus one ride, or a ride plus a walk between stops.
2. Spread of arrival times. The Monte Carlo of `montecarlo.simulate`, run down that tree: each node (round, stop)
   holds `runs` simulated arrival times, its parent's plus fresh draws for its own leg: the wait from the length-
   biased gap and the ride's lognormal factor (frequency lines), the listed trains' correlated lateness, missed
   trains and late trains caught (timetabled lines), the entry, exit and interchange factors, and one walking
   speed per run shared by every walk. So each stop's times are distributed as simulate's are for that journey,
   on fewer runs (RUNS = 512; against simulate on 4,000 runs, a stop's p90 is off by about half a minute on average).
3. Street. From each stop reached by a ride, out through its exits open at the time (with their platform-to-street
   time), the street walk to every grid cell within EGRESS_MAX_M (the planner's limit for the walk to the
   destination), precomputed per exit (`EgressTable`). A cell's time through one exit is the quantile of (time out
   of the exit + metres / walking speed), interpolated in metres between KNOTS_M. A cell takes the best over every
   exit, stop and number of vehicles, and over the direct walk from the origin: you choose the route in advance, as
   the planner ranks its options by their own quantiles.

Approximations against planning to the cell (`planner.plan`), measured in scripts/reach_validate.py:
- Only the fastest planned journey per stop and number of vehicles is timed. The planner also searches alternatives
  (one leg blocked at a time) and keeps the most reliable, so where a slower-planned option is more reliable the map
  can be a little pessimistic.
- A cell's walk is the mean of the street metres to its junctions (a typical point in it, not its best corner).
- No live arrivals (leave-now plans use them for the first boarding) and no service alerts.
"""

import base64
import heapq
import math
import pickle
import threading
import time
from dataclasses import dataclass

import numpy as np

from madridsim import config
from madridsim.routing import measured, transfers, walk
from madridsim.routing.model import FreqRoute, Model, get_model
from madridsim.routing.montecarlo import Distributions, _lognormal, sample_lateness
from madridsim.routing.planner import DIRECT_WALK_MAX_M, LATE_LOOKBACK_S, MAX_ACCESS_M, _access, _walk_options, service_time
from madridsim.routing.raptor import raptor

GRID_M = 200  # cell side
REF_LAT = 40.42  # east-west metres per degree of longitude are taken at Madrid's latitude
RUNS = 512
MAX_ROUNDS = 5
EGRESS_MAX_M = MAX_ACCESS_M * 1.2  # the planner's walks to the destination count up to this long (walk.walks_from)
DIRECT_MAX_M = DIRECT_WALK_MAX_M * 1.2
KNOTS_M = (0.0, 500.0, EGRESS_MAX_M)  # a quantile of (time + metres / speed) is close to linear in metres between these
PRUNE_SLACK_S = 15 * 60  # a stop reached (planned) this much later than the limit can't be within it
MAX_MINUTES = 90
UNREACHED = 255
BANDS = (5, 10, 15, 20, 25, 30, 35, 40, 45)  # minutes: the map's contour steps up to the default 45 min limit


def bands_for(max_minutes: float) -> tuple[float, ...]:
    """The map's contour steps ending at the limit: every 5 min up to a 45 min limit, every 10 beyond (60 -> 10, 20,
    ... 60), the last being the limit itself. The web map (web/src/map/reachContours.js levelsFor) uses the same rule
    and draws a line at each step, so the steps can be many without the bands running together."""
    step = 5 if max_minutes <= 45 else 10
    out, m = [], step
    while m < max_minutes - 1e-9:
        out.append(m)
        m += step
    return (*out, max_minutes)
TABLE_VERSION = 1
TABLE_PATH = config.DATA_DIR / "router" / f"reach_egress_v{TABLE_VERSION}.pkl"


def band_index(minutes: float, bands=BANDS) -> int | None:
    """The colour step of a time: the first band it is within (10 min -> 0, 10.5 -> 1), None beyond the last."""
    for i, b in enumerate(bands):
        if minutes <= b:
            return i
    return None


# ---------- grid ----------

@dataclass(frozen=True)
class Grid:
    lat0: float  # south-west corner of cell (0, 0)
    lon0: float
    dlat: float
    dlon: float
    rows: int
    cols: int

    @classmethod
    def around(cls, lat: np.ndarray, lon: np.ndarray, cell_m: float = GRID_M) -> "Grid":
        dlat, dlon = cell_m / 111_320, cell_m / (111_320 * math.cos(math.radians(REF_LAT)))
        lat0, lon0 = float(lat.min()) - dlat / 2, float(lon.min()) - dlon / 2
        rows = int((float(lat.max()) - lat0) / dlat) + 1
        cols = int((float(lon.max()) - lon0) / dlon) + 1
        return cls(lat0, lon0, dlat, dlon, rows, cols)

    def cell(self, lat, lon):
        """Flat cell index (row * cols + col) of points (scalars or arrays)."""
        r = np.floor((np.asarray(lat) - self.lat0) / self.dlat).astype(np.int64)
        c = np.floor((np.asarray(lon) - self.lon0) / self.dlon).astype(np.int64)
        return r * self.cols + c


# ---------- street walks from exits to cells ----------

def metres_from(g: walk.WalkGraph, lat: float, lon: float, max_m: float) -> dict[int, float] | None:
    """Street metres from a point to every junction within max_m, along the walk the planner would take (the
    cheapest under the graph's pavement costs, as walk.walks_from), the point's way onto the street included.
    None when the point is off the network."""
    s = g.snap(lat, lon)
    if s is None:
        return None
    L = float(g.lengths[s.k])
    heads_m = {int(g.src[s.k]): s.along, int(g.indices[s.k]): L - s.along}
    f = g.factor(s.k)
    dist = {n: m * f for n, m in heads_m.items()}
    walked = dict(heads_m)
    done: dict[int, float] = {}
    heap = [(d, n) for n, d in dist.items()]
    heapq.heapify(heap)
    indptr, indices, lengths, cost = g.indptr, g.indices, g.lengths, g.cost
    while heap:
        d, u = heapq.heappop(heap)
        if u in done or d > dist.get(u, math.inf):
            continue
        mu = walked[u]
        done[u] = mu + s.perp
        for k in range(indptr[u], indptr[u + 1]):
            c = float(cost[k])
            if c == math.inf:
                continue
            v, nd = int(indices[k]), d + c
            if v in done or nd >= dist.get(v, math.inf):
                continue
            nm = mu + float(lengths[k])
            if nm + s.perp > max_m:
                continue
            dist[v], walked[v] = nd, nm
            heapq.heappush(heap, (nd, v))
    return done


def cell_metres(grid: Grid, g: walk.WalkGraph, node_m: dict[int, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(cells, least metres, mean metres) over the junctions reached in each cell."""
    if not node_m:
        return np.zeros(0, np.int32), np.zeros(0, np.float32), np.zeros(0, np.float32)
    nodes = np.fromiter(node_m.keys(), np.int64, len(node_m))
    m = np.fromiter(node_m.values(), np.float64, len(node_m))
    cells = grid.cell(g.lat[nodes], g.lon[nodes])
    uniq, inv = np.unique(cells, return_inverse=True)
    least = np.full(len(uniq), np.inf)
    np.minimum.at(least, inv, m)
    mean = np.bincount(inv, weights=m) / np.bincount(inv)
    return uniq.astype(np.int32), least.astype(np.float32), mean.astype(np.float32)


class EgressTable:
    """Per exit (any stop access point, by its coordinates): the grid cells within EGRESS_MAX_M on the streets and
    the metres to them. Built once (about a minute for Madrid's ~5,900 access points), kept in TABLE_PATH and
    extended when a day's model has a new point."""

    def __init__(self, g: walk.WalkGraph, grid: Grid, key: tuple = ()):
        self.g, self.grid, self.key = g, grid, key
        self.index: dict[tuple[float, float], int] = {}
        self.parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        self._flat = None
        self.lock = threading.Lock()

    @staticmethod
    def point(lat: float, lon: float) -> tuple[float, float]:
        return round(lat, 6), round(lon, 6)

    def ensure(self, points) -> int:
        """Add any missing points; returns how many were added."""
        added = 0
        with self.lock:
            for p in points:
                p = self.point(*p)
                if p in self.index:
                    continue
                node_m = metres_from(self.g, p[0], p[1], EGRESS_MAX_M)
                if node_m is None:  # off the street network: only its own cell
                    part = (self.grid.cell(p[0], p[1]).reshape(1).astype(np.int32), np.zeros(1, np.float32), np.zeros(1, np.float32))
                else:
                    part = cell_metres(self.grid, self.g, node_m)
                self.index[p] = len(self.parts)
                self.parts.append(part)
                added += 1
            if added:
                self._flat = None
        return added

    def flat(self):
        """(ptr, cells, least metres, mean metres): every point's cells end to end, point i at ptr[i]:ptr[i+1]."""
        if self._flat is None:
            with self.lock:
                lens = np.array([len(p[0]) for p in self.parts], dtype=np.int64)
                ptr = np.concatenate([[0], np.cumsum(lens)])
                cat = lambda i, dt: np.concatenate([p[i] for p in self.parts]).astype(dt) if self.parts else np.zeros(0, dt)  # noqa: E731
                self._flat = (ptr, cat(0, np.int32), cat(1, np.float32), cat(2, np.float32))
        return self._flat

    def save(self, path=TABLE_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(pickle.dumps({"key": self.key, "grid": self.grid, "index": self.index, "parts": self.parts},
                                     protocol=pickle.HIGHEST_PROTOCOL))
        tmp.replace(path)

    @classmethod
    def load(cls, g: walk.WalkGraph, grid: Grid, key: tuple, path=TABLE_PATH) -> "EgressTable":
        t = cls(g, grid, key)
        try:
            d = pickle.loads(path.read_bytes())
            if d["key"] == key and d["grid"] == grid:
                t.index, t.parts = d["index"], d["parts"]
        except (OSError, ValueError, KeyError, pickle.UnpicklingError, EOFError):
            pass
        return t


_state: dict = {}
_state_lock = threading.Lock()


def _graph_key() -> tuple:
    st = walk.NPZ.stat() if walk.NPZ.exists() else None
    return (TABLE_VERSION, GRID_M, st.st_size if st else 0, int(st.st_mtime) if st else 0)


def egress_table(model: Model | None = None) -> EgressTable | None:
    """The street-walk table for the real walking network, with every access point of `model` in it."""
    with _state_lock:
        key = _graph_key()
        t = _state.get("table")
        if t is None or t.key != key:
            g = walk.graph()
            if g is None:
                return None
            t = _state["table"] = EgressTable.load(g, Grid.around(g.lat, g.lon), key)
    if model is not None:
        started = time.time()
        added = t.ensure((a, b) for s in model.stops.values() for a, b, _ in s.access)
        if added:
            t.save()
            if added > 50:
                print(f"travel-time map: street walks from {added} exits computed in {time.time() - started:.0f}s")
    return t


# ---------- transit: one search, Monte Carlo down its tree ----------

class _Memo:
    """The Distributions lookups, memoized by quarter hour (they depend on the (day type, hour) cell)."""

    def __init__(self, d: Distributions):
        self.d, self.m = d, {}

    def cv(self, mode, line, ts):
        k = ("cv", mode, line, int(ts // 900))
        if k not in self.m:
            self.m[k] = self.d.cv(mode, line, ts)
        return self.m[k]

    def sigma(self, mode, line, ts, seconds):
        k = ("s", mode, line, int(ts // 900), round(seconds))
        if k not in self.m:
            self.m[k] = self.d.ride_sigma(mode, line, ts, seconds)
        return self.m[k]

    def late(self, mode, ts):
        k = ("l", mode, int(ts // 900))
        if k not in self.m:
            self.m[k] = self.d.lateness(mode, ts)
        return self.m[k]


@dataclass
class Transit:
    """The one-to-all result. Times are seconds after leaving the origin."""
    samples: np.ndarray  # (nodes, runs) simulated arrival at the node's stop (platform)
    nodes: list[tuple[int, str]]  # (round, stop) per row
    planned: np.ndarray  # planned arrival per row
    kind: list[str]  # label kind per row: access | ride | walk
    inv_speed: np.ndarray  # (runs,) 1 / walking speed of each run
    labels: list  # RAPTOR labels per round
    t0: float  # departure, seconds of the service day


def _timetabled(model: Model, lab, board: str, stop: str, clock: float):
    """The trains the planner lists for a timetabled ride (planner._itinerary): (departures, arrivals, lines) of
    every timetabled route running board -> stop, from a minute before `clock` (12 at most), with the ones scheduled
    up to LATE_LOOKBACK_S earlier first (running late, they may not have left yet)."""
    deps, earlier = [], []
    alight_pos = {ri: pos for ri, pos in model.routes_by_stop.get(stop, ())}
    for ri, pos in model.routes_by_stop.get(board, ()):
        other = model.routes[ri]
        j = alight_pos.get(ri, -1)
        if isinstance(other, FreqRoute) or j <= pos:
            continue
        for _, arr, dep in other.trips:
            if dep[pos] >= clock - 60:
                deps.append((dep[pos], arr[j], other.line))
            elif dep[pos] >= clock - LATE_LOOKBACK_S:
                earlier.append((dep[pos], arr[j], other.line))
    return sorted(earlier) + sorted(deps)[:12]


def transit(model: Model, access: dict, t0: float, day_start: float, dists: Distributions, max_s: float,
            runs: int = RUNS, seed: int = 7) -> Transit:
    """access: stop -> (seconds to its platform, street metres, ...) as planner._access gives. day_start: the
    timestamp of the service day's 0 s (for the Distributions' hour cells)."""
    rng = np.random.default_rng(seed)
    memo = _Memo(dists)
    speed = np.clip(rng.normal(dists.walk_speed_mean, dists.walk_speed_sd, runs), 0.7, 2.2)
    inv_speed = 1 / speed
    sources = {s: t0 + v[0] for s, v in access.items()}
    labels, _, _ = raptor(model, sources, {}, max_rounds=MAX_ROUNDS) if sources else ([{}], [], [])
    limit = t0 + max_s + PRUNE_SLACK_S
    nodes, row = [], {}
    for k, labs in enumerate(labels):
        for s, lab in labs.items():
            if lab.time <= limit:
                row[(k, s)] = len(nodes)
                nodes.append((k, s))
    S = np.zeros((len(nodes), runs), dtype=np.float64)
    planned = np.array([labels[k][s].time - t0 for k, s in nodes])
    kinds = [labels[k][s].kind for k, s in nodes]
    rounds_of: dict[str, list[int]] = {}
    for k, s in nodes:
        rounds_of.setdefault(s, []).append(k)

    def parent_row(k, s):
        """Row of the latest node of stop s in round k or before (how reconstruct walks back), or None."""
        for kk in reversed(rounds_of.get(s, ())):
            if kk <= k:
                return row[(kk, s)]
        return None

    fsd = dists.fixed_sd
    # round 0: the walk from the origin to each stop's platform
    for s, v in access.items():
        r = row.get((0, s))
        if r is None:
            continue
        sec, metres = v[0], v[1]
        entry = max(0.0, sec - metres / transfers.WALK_SPEED_MS)
        S[r] = metres * inv_speed + (entry * _lognormal(rng, fsd, runs) if entry else 0.0)

    for k in range(1, len(labels)):
        freq, walks = [], []
        for s, lab in labels[k].items():
            r = row.get((k, s))
            if r is None:
                continue
            if lab.kind == "walk":
                walks.append((r, s, lab))
                continue
            route = model.routes[lab.route]
            board = route.stops[lab.board_pos]
            p = parent_row(k - 1, board)
            if p is None:  # its boarding stop was pruned: so is it, in effect
                S[r] = np.inf
                continue
            ready = labels[nodes[p][0]][board].time
            if isinstance(route, FreqRoute):
                band = route.bands[lab.vehicle[1]]
                ride_s = band.offsets[lab.alight_pos] - band.offsets[lab.board_pos]
                cv = memo.cv(route.mode, route.line, day_start + ready)
                sigma = memo.sigma(route.mode, route.line, day_start + lab.board_time, ride_s)
                freq.append((r, p, band.headway, cv, ride_s, sigma))
            else:
                S[r] = _ride_timetabled(rng, model, memo, lab, route, board, s, ready, S[p], t0, day_start, runs, dists)
        if freq:
            rr, pp, h, cv, ride_s, sigma = (np.array(x) for x in zip(*freq))
            shape = 1 / (cv * cv)
            gap = rng.gamma((shape + 1)[:, None], (h / shape)[:, None], (len(rr), runs))
            wait = rng.random((len(rr), runs)) * gap
            ride = ride_s[:, None] * rng.lognormal((-sigma * sigma / 2)[:, None], sigma[:, None], (len(rr), runs))
            S[rr] = S[pp] + wait + ride
        # walks between stops, after the rides they follow (a walk's own start can be a walk: then after that one)
        pending = walks
        while pending:
            later, waiting = [], {r for r, _, _ in pending}
            for r, s, lab in pending:
                p = row.get((k, lab.from_stop))
                if p is None:
                    S[r] = np.inf
                    continue
                if p in waiting and p != r:
                    later.append((r, s, lab))
                    continue
                if lab.walk_kind == "walk":
                    street = lab.metres * transfers.STREET_DETOUR
                    fixed = max(0.0, lab.seconds - street / transfers.WALK_SPEED_MS)
                    S[r] = S[p] + street * inv_speed + fixed * _lognormal(rng, fsd, runs)
                else:  # interchange inside a station, or an official minimum transfer time
                    S[r] = S[p] + lab.seconds * _lognormal(rng, fsd, runs)
            if len(later) == len(pending):  # a cycle can't happen (walks only improve), but never loop
                for r, *_ in later:
                    S[r] = np.inf
                break
            pending = later
    return Transit(S, nodes, planned, kinds, inv_speed, labels, t0)


def _ride_timetabled(rng, model, memo, lab, route, board, stop, ready, t, t0, day_start, runs, dists):
    """montecarlo.simulate's timetabled leg: every listed train gets its own (correlated) lateness and you take the
    first to actually leave once you are there; with none left, the last listed."""
    trains = _timetabled(model, lab, board, stop, ready)
    if not trains:
        return t + (lab.time - lab.board_time)
    dep = np.array([d for d, _, _ in trains]) - t0
    arr = np.array([a for _, a, _ in trains]) - t0
    by_dep = np.array([memo.late(route.mode, day_start + t0 + d) for d in dep])
    late = sample_lateness(rng, runs, dep, [line for *_, line in trains], by_dep[:, 0], by_dep[:, 1],
                           dists.late_corr.get(route.mode))
    actual = dep[None, :] + late
    ok = actual >= t[:, None]
    first = np.where(ok.any(axis=1), np.where(ok, actual, np.inf).argmin(axis=1), len(dep) - 1)
    sigma = memo.sigma(route.mode, route.line, day_start + lab.board_time, float(np.median(arr - dep)))
    ride = (arr - dep)[first] * _lognormal(rng, sigma, runs)
    return np.maximum(t, actual[np.arange(runs), first]) + ride




# ---------- street spread ----------

def exit_quantiles(model: Model, tr: Transit, table: EgressTable, quantiles, max_s: float, fixed_sd: float,
                   rng=None) -> tuple[np.ndarray, np.ndarray]:
    """Per (stop reached by a ride, exit open when you get there): the exit's table point and the quantiles of the
    arrival KNOTS_M metres from it, (pairs, quantiles, knots) in seconds. The exit adds its platform-to-street time
    (with simulate's lognormal factor); the walk, metres / the run's walking speed. Pairs whose first quantile at the
    exit is already past max_s are left out."""
    rng = rng or np.random.default_rng(11)
    rows, points, entries = [], [], []
    for r, (k, s) in enumerate(tr.nodes):
        if tr.kind[r] != "ride" or not np.isfinite(tr.samples[r, 0]):
            continue
        stop = model.stops[s]
        ta = tr.t0 + tr.planned[r]
        for i, ap in enumerate(stop.access):
            entry = transfers.entry_seconds(stop.mode, stop.station_key, stop.line, ap, getattr(stop, "section", None))
            if not stop.open_at(i, ta + entry, leaving=True):
                continue
            rows.append(r)
            points.append(table.index[EgressTable.point(ap[0], ap[1])])
            entries.append(entry)
    nq, nk = len(quantiles), len(KNOTS_M)
    if not rows:
        return np.zeros(0, np.int64), np.zeros((0, nq, nk))
    rows, points, entries = np.array(rows), np.array(points), np.array(entries, dtype=float)
    runs = tr.samples.shape[1]
    Y = tr.samples[rows] + entries[:, None] * _lognormal(rng, fixed_sd, len(rows) * runs).reshape(len(rows), runs)
    Q = np.empty((len(rows), nq, nk))
    for j, m in enumerate(KNOTS_M):
        Q[:, :, j] = np.quantile(Y + m * tr.inv_speed[None, :], quantiles, axis=1).T
    keep = Q[:, 0, 0] <= max_s
    return points[keep], Q[keep]


def interpolate(Q: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Q (n, knots) at metres m (n,), piecewise linear between KNOTS_M (and beyond the last, along its last piece)."""
    K = np.asarray(KNOTS_M)
    j = np.clip(np.searchsorted(K, m, side="right") - 1, 0, len(K) - 2)
    lo, hi = Q[np.arange(len(m)), j], Q[np.arange(len(m)), j + 1]
    return lo + (hi - lo) * (m - K[j]) / (K[j + 1] - K[j])


def spread(table: EgressTable, points: np.ndarray, Q: np.ndarray, cell_metres_of: str = "mean") -> np.ndarray:
    """Best time per grid cell (quantiles, rows * cols) in seconds, inf where no exit reaches, from exit_quantiles."""
    grid = table.grid
    nq = Q.shape[1]
    best = np.full((nq, grid.rows * grid.cols), np.inf)
    if not len(points):
        return best
    ptr, cells, least, mean = table.flat()
    starts, lens = ptr[points], ptr[points + 1] - ptr[points]
    pair = np.repeat(np.arange(len(points)), lens)
    idx = starts[pair] + (np.arange(int(lens.sum())) - np.repeat(np.cumsum(lens) - lens, lens))
    m = (mean if cell_metres_of == "mean" else least)[idx].astype(float)
    c = cells[idx]
    for q in range(nq):
        np.minimum.at(best[q], c, interpolate(Q[pair, q, :], m))
    return best


def walk_only(table: EgressTable, lat: float, lon: float, inv_speed: np.ndarray, quantiles, max_s: float,
              cell_metres_of: str = "mean") -> np.ndarray:
    """Best time per cell (quantiles, cells) walking all the way, up to the planner's direct-walk limit."""
    grid, g = table.grid, table.g
    best = np.full((len(quantiles), grid.rows * grid.cols), np.inf)
    q_inv = np.quantile(inv_speed, quantiles)
    node_m = metres_from(g, lat, lon, min(DIRECT_MAX_M, max_s / float(q_inv.min()) + GRID_M))
    if node_m:
        cells, least, mean = cell_metres(grid, g, node_m)
        m = mean if cell_metres_of == "mean" else least
        for q in range(len(quantiles)):
            best[q, cells] = m * q_inv[q]
    return best


# ---------- the map ----------

def reach(lat: float, lon: float, depart_ts: float, dists: Distributions | None = None, max_minutes: float = 45,
          confidence: float = 0.9, runs: int = RUNS, cell_metres_of: str = "mean", raw: bool = False) -> dict:
    """The travel-time map from (lat, lon) leaving at depart_ts: per grid cell the median and the `confidence`
    quantile of the door-to-door time, in whole minutes, as a raster (see `encode`)."""
    started = time.time()
    max_s = min(max_minutes, MAX_MINUTES) * 60
    quantiles = (0.5, confidence)
    dists = dists or Distributions.default()
    midnight, t0 = service_time(depart_ts)
    model = measured.adjust(get_model(midnight.date()))
    table = egress_table(model)
    if table is None:
        raise RuntimeError("No walking network: run `madridsim walk-graph` first")
    access = _access(model, _walk_options(model, lat, lon), t0)
    tr = transit(model, access, t0, midnight.timestamp(), dists, max_s, runs=runs)
    t_transit = time.time()
    points, Q = exit_quantiles(model, tr, table, quantiles, max_s, dists.fixed_sd)
    best = np.minimum(spread(table, points, Q, cell_metres_of),
                      walk_only(table, lat, lon, tr.inv_speed, quantiles, max_s, cell_metres_of))
    t_spread = time.time()
    out = encode(table.grid, best, max_s)
    if raw:  # unrounded seconds per cell of the whole grid, for validation
        out["_best"], out["_grid"] = best, table.grid
    reached = {s for (k, s), kind in zip(tr.nodes, tr.kind) if kind == "ride"}
    out.update({
        "origin": {"lat": lat, "lon": lon}, "depart": depart_ts, "service_date": model.service_date,
        "day_type": model.day_type, "max": max_s / 60, "quantiles": list(quantiles), "bands": list(bands_for(max_s / 60)),
        "stops": len(reached), "access_stops": len(access),
        "timing_ms": {"transit": round((t_transit - started) * 1000), "spread": round((t_spread - t_transit) * 1000),
                      "total": round((time.time() - started) * 1000)},
        "assumptions": [
            f"Each place's time is the median and the {confidence:.0%} quantile of simulated door-to-door times "
            f"({runs} runs), by the fastest planned journey to each stop for each number of vehicles, then the "
            f"walk from that stop's exits; cells are {GRID_M} m, timed to a typical point in them",
            "Waits are the expected ones for the time of day (no live arrivals), and service alerts are not included",
        ] + model.assumptions + dists.notes,
    })
    return out


def encode(grid: Grid, best: np.ndarray, max_s: float) -> dict:
    """The cells within max_s as a raster cropped to them: per quantile, rows * cols bytes (row 0 the southernmost,
    west to east), each the time in whole minutes rounded up, UNREACHED (255) beyond max_s, base64."""
    within = best <= max_s
    any_q = within.any(axis=0).reshape(grid.rows, grid.cols)
    if not any_q.any():
        return {"grid": None, "rasters": [], "cells": 0}
    rs, cs = np.flatnonzero(any_q.any(axis=1)), np.flatnonzero(any_q.any(axis=0))
    r0, r1, c0, c1 = int(rs[0]), int(rs[-1]) + 1, int(cs[0]), int(cs[-1]) + 1
    rasters = []
    for q in range(best.shape[0]):
        b = best[q].reshape(grid.rows, grid.cols)[r0:r1, c0:c1]
        minutes = np.where(b <= max_s, np.ceil(np.minimum(b, max_s) / 60 - 1e-9), UNREACHED).astype(np.uint8)
        rasters.append(base64.b64encode(minutes.tobytes()).decode())
    return {"grid": {"lat0": grid.lat0 + r0 * grid.dlat, "lon0": grid.lon0 + c0 * grid.dlon, "dlat": grid.dlat,
                     "dlon": grid.dlon, "rows": r1 - r0, "cols": c1 - c0},
            "rasters": rasters, "cells": int(any_q.sum()), "unreached": UNREACHED}


def decode(out: dict, q: int = 1) -> tuple[dict, np.ndarray]:
    """(grid, minutes as a (rows, cols) array) of one quantile's raster from `encode` (tests and validation)."""
    g = out["grid"]
    a = np.frombuffer(base64.b64decode(out["rasters"][q]), dtype=np.uint8).reshape(g["rows"], g["cols"])
    return g, a


def minutes_at(out: dict, lat: float, lon: float, q: int = 1) -> float | None:
    g, a = decode(out, q)
    r, c = int((lat - g["lat0"]) // g["dlat"]), int((lon - g["lon0"]) // g["dlon"])
    if not (0 <= r < g["rows"] and 0 <= c < g["cols"]) or a[r, c] == UNREACHED:
        return None
    return float(a[r, c])


# ---------- validation against the planner ----------

def validate(origins: list[tuple[str, float, float]], depart_ts: float, n: int = 30, dists: Distributions | None = None,
             max_minutes: float = 45, seed: int = 1, runs: int = 1000, log=print) -> dict:
    """The map against full point-to-point plans: for each origin, n random street points the map reaches within
    max_minutes, planned with planner.plan (all its candidates, `runs` Monte Carlo runs each); the map's median and
    90% times against the best median and best p90 of the planner's options. Also the Monte Carlo down the tree
    against montecarlo.simulate on the same journeys (platform arrival at n random stops), which separates the
    sampling from the choice of journey."""
    import random

    from madridsim.routing import planner
    from madridsim.routing.montecarlo import simulate
    from madridsim.routing.raptor import reconstruct

    dists = dists or Distributions.default()
    rng = random.Random(seed)
    report = {"origins": [], "points": [], "journeys": []}
    for name, lat, lon in origins:
        t = time.time()
        out = reach(lat, lon, depart_ts, dists, max_minutes=max_minutes, raw=True)
        ms = (time.time() - t) * 1000
        report["origins"].append({"name": name, "ms": round(ms), "cells": out["cells"], "stops": out["stops"]})
        log(f"{name}: map in {ms:.0f} ms, {out['cells']} cells, {out['stops']} stops")
        table = egress_table()
        g, a90 = decode(out, 1)
        cand = np.flatnonzero(a90.ravel() != UNREACHED)
        # street points: junctions in reached cells
        grid = table.grid
        node_cells = grid.cell(table.g.lat, table.g.lon)
        r0 = round((g["lat0"] - grid.lat0) / grid.dlat)
        c0 = round((g["lon0"] - grid.lon0) / grid.dlon)
        picked = 0
        for ci in rng.sample(list(cand), len(cand)):
            if picked >= n:
                break
            cell = (r0 + ci // g["cols"]) * grid.cols + c0 + ci % g["cols"]
            nodes = np.flatnonzero(node_cells == cell)
            if not len(nodes):
                continue
            node = int(rng.choice(list(nodes)))
            d_lat, d_lon = float(table.g.lat[node]), float(table.g.lon[node])
            res = planner.plan(lat, lon, d_lat, d_lon, depart_ts, runs=runs, dists=dists)
            its = res["itineraries"]
            if not its:
                continue
            p50, p90 = min(it["sim"]["p50"] for it in its), min(it["sim"]["p90"] for it in its)
            cell_i = int(grid.cell(d_lat, d_lon))
            m50, m90 = (round(float(out["_best"][q, cell_i]) / 60, 2) for q in (0, 1))
            row = {"origin": name, "lat": d_lat, "lon": d_lon, "plan_p50": p50, "plan_p90": p90, "map_p50": m50,
                   "map_p90": m90, "best": min(its, key=lambda it: it["sim"]["p90"])["summary"]}
            report["points"].append(row)
            picked += 1
            log(f"  {d_lat:.4f},{d_lon:.4f}  plan p50 {p50:5.1f} p90 {p90:5.1f} | map p50 {m50} p90 {m90}  ({row['best']})")
        # the same journeys, simulated by the planner's Monte Carlo
        midnight, t0 = service_time(depart_ts)
        model = measured.adjust(get_model(midnight.date()))
        access = _access(model, _walk_options(model, lat, lon), t0)
        tr = transit(model, access, t0, midnight.timestamp(), dists, max_minutes * 60)
        rides = [r for r, kind in enumerate(tr.kind) if kind == "ride" and tr.planned[r] <= max_minutes * 60]
        for r in rng.sample(rides, min(n, len(rides))):
            k, s = tr.nodes[r]
            chain = reconstruct(model, tr.labels, k, s)
            it = planner._itinerary(model, chain, access, (0.0, 0.0, [], None, True), midnight, t0)
            sim = simulate(it["legs"][:-1], depart_ts, dists, runs=4000)
            q50, q90 = (float(x) / 60 for x in np.quantile(tr.samples[r], [0.5, 0.9]))
            report["journeys"].append({"origin": name, "stop": s, "sim_p50": sim["p50"], "sim_p90": sim["p90"],
                                       "tree_p50": round(q50, 2), "tree_p90": round(q90, 2), "rides": it["summary"]})
    pts = [p for p in report["points"] if math.isfinite(p["map_p90"])]
    if pts:
        e50 = np.array([p["map_p50"] - p["plan_p50"] for p in pts if math.isfinite(p["map_p50"])])
        e90 = np.array([p["map_p90"] - p["plan_p90"] for p in pts])
        report["summary"] = {
            "points": len(pts),
            "p90_bias_min": round(float(e90.mean()), 2), "p90_mae_min": round(float(np.abs(e90).mean()), 2),
            "p90_within_3_min": round(float((np.abs(e90) <= 3).mean()), 2),
            "p90_rel_mae": round(float(np.mean([abs(p["map_p90"] - p["plan_p90"]) / p["plan_p90"] for p in pts])), 3),
            "p50_bias_min": round(float(e50.mean()), 2), "p50_mae_min": round(float(np.abs(e50).mean()), 2),
        }
    js = report["journeys"]
    if js:
        d90 = np.array([j["tree_p90"] - j["sim_p90"] for j in js])
        d50 = np.array([j["tree_p50"] - j["sim_p50"] for j in js])
        report.setdefault("summary", {}).update({
            "journeys": len(js), "tree_vs_sim_p90_bias": round(float(d90.mean()), 2),
            "tree_vs_sim_p90_mae": round(float(np.abs(d90).mean()), 2), "tree_vs_sim_p50_mae": round(float(np.abs(d50).mean()), 2)})
    log(report.get("summary"))
    return report
