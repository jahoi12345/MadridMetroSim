"""Live arrival times for the boardings of a "leave now" plan.

The planner waits half the headway for a frequency ride (Metro, EMT) and the Monte Carlo model draws a
random wait. For a plan that leaves about now the wait is partly observable:

- Metro platform displays (`metro_latest`): minutes to the next train (`proximo`) and the one after
  (`siguiente`). When `proximo` is blank, `siguiente` is the nearest train (see headways.nearest_min), so
  most boards show a single train. A board maps to a model route and stop the way trains.py maps it.
- EMT estimates (`emt_arrivals`): seconds to each bus, at the stops the logger polls (37 today).

What is live:
- The first ride (`live_waits`): RAPTOR boards the vehicle the stop's own reading shows, and the simulation
  draws around it.
- Later rides (`later_waits`), in the simulation only: each run reaches the stop at its own time, and boards
  the first vehicle expected there by then: Metro trains the boards upstream show, projected on with the
  running times (a train three stations back reaches the stop in about six minutes), and EMT estimates at
  the logged stops. The error grows with the lead time and is shared between vehicles (measured, see the
  section below); vehicles more than METRO_MAX_LEAD_S / EMT_MAX_LEAD_S ahead are not used, as beyond that
  they predicted the wait no better than the statistical model. The planned times stay the expected ones.
Transfers, Metro Ligero and Cercanías keep their expected waits (timetabled trips are already exact).

Staleness: Metro boards are used if the logger's last poll of them is at most METRO_MAX_AGE_S old (three
poll intervals, the rule `/api/live` uses) and the board's own issue time at most BOARD_MAX_ISSUE_AGE_S
old (displays freeze after the last train; an unrefreshed countdown is not trusted), and
`logger.metro.board_status` says it is a current prediction. EMT stops are used if their latest poll is at
most EMT_MAX_AGE_S old: with the wider EMT sample a stop is polled every 3 minutes (every minute before that)
and the Mac copies the server's polls once a minute, so a healthy stop is up to ~4 min old. The predicted
arrival is an absolute time, so an older poll loses no accuracy, only the chance that the feed has stopped.

The passenger boards the first listed vehicle that has not left by the time they reach the platform
(`LiveWait.departure_after`). Past the last listed vehicle the next one is projected a headway later;
past that, the wait reverts to the expected one. Whole-minute countdowns and feed latency make every
reading uncertain, so `LiveWait.sample_wait` perturbs each time by up to its error (METRO_ERR_S).
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from madridsim import config
from madridsim.gtfs.network import gtfs_line, normalize
from madridsim.logger.metro import board_status, predicted_at
from madridsim.routing.model import metro_topology
from madridsim.trains import LOOP_DIRECTION_LABELS, _route_for_board, load_routes

METRO_MAX_AGE_S = 3 * config.METRO_INTERVAL  # 90 s
BOARD_MAX_ISSUE_AGE_S = 180
EMT_MAX_AGE_S = 300
NO_ESTIMATE_S = 3600  # EMT reports very large values when it has no estimate (as /api/buses)
SAME_TRAIN_S = 60  # two boards showing a vehicle this close are one vehicle

# Half-width of the uniform error on a listed arrival, seconds. Metro: displays count whole minutes, so
# about +-1 min. EMT: a share of the time still to go, within the same bounds.
METRO_ERR_S = 60.0
EMT_ERR_FRACTION, EMT_ERR_MIN_S, EMT_ERR_MAX_S = 0.15, 60.0, 180.0


@dataclass
class LiveData:
    """What the logger knows at `now`: Metro `metro_latest` rows and each EMT stop's latest poll's rows."""

    now: float
    boards: list[dict] = field(default_factory=list)  # line, station_name, destination, next_min, following_min, issued_at, polled_at
    emt: list[dict] = field(default_factory=list)  # stop_id, line, destination, estimate_s, polled_at


def load_live(conn, now: float) -> LiveData:
    """Fresh readings from the logger database (`now` is passed in so a plan is consistent with itself)."""
    try:
        boards = [dict(r) for r in conn.execute("SELECT * FROM metro_latest WHERE polled_at >= ?",
                                                (now - METRO_MAX_AGE_S,))]
        emt = [dict(r) for r in conn.execute(
            "SELECT e.stop_id, e.line, e.destination, e.estimate_s, e.polled_at FROM emt_arrivals e"
            " JOIN (SELECT stop_id, MAX(polled_at) AS m FROM emt_arrivals WHERE polled_at >= ? GROUP BY stop_id) k"
            " ON e.stop_id = k.stop_id AND e.polled_at = k.m", (now - EMT_MAX_AGE_S,))]
    except sqlite3.OperationalError:  # tables not created yet
        return LiveData(now)
    return LiveData(now, boards, emt)


@dataclass
class LiveWait:
    """The vehicles expected at one boarding stop, in seconds on one clock (the service day's, or epoch).

    times: sorted departures at the stop; the listed vehicles, then (if `projected`) one more a headway
    after the last listed. errs: half-width of each listed time's uniform error, or with `laplace` the
    scale of a Laplace error (later boardings: peaked, with long tails, measured in `later_waits`), whose
    correlation between vehicles is `corr` (a delay on the line moves them all)."""

    times: list[float]
    errs: list[float]
    projected: bool
    headway: float
    source: str
    laplace: bool = False
    corr: float = 0.0
    # Set by sample_wait: the share of runs that boarded a listed vehicle, and their median wait (s); and the
    # median wait over every run (whichever vehicle it caught), the wait a leg shown as live reports.
    used: float | None = None
    used_wait: float | None = None
    all_wait: float | None = None

    def departure_after(self, ready: float) -> float | None:
        """The first expected vehicle that has not left by `ready`, or None (the expected wait applies)."""
        return next((t for t in self.times if t >= ready), None)

    def shifted(self, offset: float) -> "LiveWait":
        return LiveWait([t + offset for t in self.times], self.errs, self.projected, self.headway, self.source, self.laplace, self.corr)

    def sample_wait(self, rng, t: np.ndarray, fallback: np.ndarray, gap_shape: float) -> np.ndarray:
        """Waits for passengers ready at times `t`: each run perturbs the listed times by their errors,
        projects the next vehicle a gap (mean headway, shape gap_shape) after the last listed, and boards
        the first one not yet gone. Runs that reach the platform after all of them keep `fallback`."""
        runs = len(t)
        n = len(self.times) - self.projected
        base = np.array(self.times[:n])[None, :]
        if self.laplace:  # a shared part (one per run) and each vehicle's own, each Laplace: variance stays 2
            noise = np.sqrt(self.corr) * rng.laplace(0, 1, (runs, 1)) + np.sqrt(1 - self.corr) * rng.laplace(0, 1, (runs, n))
        else:
            noise = rng.uniform(-1, 1, (runs, n))
        times = base + noise * np.array(self.errs[:n])[None, :]
        times.sort(axis=1)
        if self.projected:
            gap = rng.gamma(gap_shape, self.headway / gap_shape, runs)
            times = np.hstack([times, (times[:, -1] + gap)[:, None]])
        ok = times >= t[:, None]
        first = ok.argmax(axis=1)
        wait = np.where(ok.any(axis=1), times[np.arange(runs), first] - t, fallback)
        listed = ok[:, :n].any(axis=1)
        self.used = float(listed.mean()) if runs else 0.0
        self.used_wait = float(np.median(wait[listed])) if listed.any() else None
        self.all_wait = float(np.median(wait)) if runs else None
        return wait


# ---------- readings -> vehicles ----------

def fresh_feeds(data: LiveData) -> dict[str, bool]:
    """Which live feeds have any fresh reading at data.now ({"metro": ..., "emt": ...}), by the limits above."""
    return {"metro": any(b.get("polled_at") is not None and data.now - b["polled_at"] <= METRO_MAX_AGE_S for b in data.boards),
            "emt": any(r.get("polled_at") is not None and data.now - r["polled_at"] <= EMT_MAX_AGE_S for r in data.emt)}


def _metro_vehicles(b: dict, now: float) -> list[tuple[float, float]]:
    """(time, error) of the trains a board shows, [] when it is stale, expired or empty."""
    polled = b.get("polled_at")
    if polled is None or now - polled > METRO_MAX_AGE_S:
        return []
    issued = b.get("issued_at")
    if issued is not None and now - issued > BOARD_MAX_ISSUE_AGE_S:
        return []
    nxt, fol = b.get("next_min"), b.get("following_min")
    if nxt is None:
        nxt, fol = fol, None  # a blank proximo: siguiente is the nearest train
    if nxt is None:
        return []
    base = issued if issued is not None else polled
    if board_status(base, nxt, fol, now)["status"] not in ("arriving", "countdown"):
        return []
    times = [predicted_at(base, nxt)]
    if fol is not None and fol > nxt:
        times.append(predicted_at(base, fol))
    return [(t, METRO_ERR_S) for t in times]


def _emt_error(eta_s: float) -> float:
    return min(EMT_ERR_MAX_S, max(EMT_ERR_MIN_S, EMT_ERR_FRACTION * eta_s))


_GENERIC = {"DE", "DEL", "LA", "LAS", "LOS", "EL", "Y", "ESTACION", "PLAZA", "AVENIDA"}


def _places(name: str | None) -> set[str]:
    return {w for w in normalize(name or "").split() if len(w) > 2 and w not in _GENERIC}


def _same_place(destination: str | None, *names: str | None) -> bool:
    """EMT spells destinations differently from the GTFS headsign ("ESTACION DE ATOCHA" / "Estacion Atocha",
    "BARRIO PEÑAGRANDE" / "Bº Peñagrande"): a shared distinctive word is enough to tell directions apart."""
    return any(_places(destination) & _places(n) for n in names)


def _merge(vehicles: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for v in sorted(vehicles):
        if not out or v[0] - out[-1][0] > SAME_TRAIN_S:
            out.append(v)
    return out


def live_waits(model, data: LiveData, midnight_ts: float, routes: dict | None = None) -> dict[tuple[int, str], LiveWait]:
    """(route index, boarding stop) -> the vehicles expected there, on the service day's clock, for every
    boarding with a fresh reading. `routes`: the Metro route topology (trains.load_routes by default)."""
    found: dict[tuple[int, str], list[tuple[float, float]]] = defaultdict(list)
    source: dict[tuple[int, str], str] = {}

    for ri, _, _, pos, vehicles in _metro_readings(model, data, routes):
        key = (ri, model.routes[ri].stops[pos])
        found[key] += vehicles
        source[key] = "metro"

    for ri, sid, buses in _emt_readings(model, data):
        found[(ri, sid)] += [(t, _emt_error(eta)) for t, eta in buses]
        source[(ri, sid)] = "emt"

    return {key: _live_wait(model, *key, _merge(vehicles), midnight_ts, source[key]) for key, vehicles in found.items()}


def _emt_readings(model, data: LiveData):
    """(route index, stop, [(time, seconds to go when polled)]) for every EMT route at a stop with a fresh poll:
    the buses of its line (EMT `line` is the GTFS route_short_name exactly), told apart by destination where
    the line serves the stop in several directions."""
    by_stop = defaultdict(list)
    for row in data.emt:
        by_stop[row["stop_id"]].append(row)
    for stop_id, rows in by_stop.items():
        polled = max(r["polled_at"] for r in rows)
        sid = f"E:{stop_id}"
        if data.now - polled > EMT_MAX_AGE_S or sid not in model.stops:
            continue
        rows = [r for r in rows if r["polled_at"] == polled and r["estimate_s"] is not None
                and 0 <= r["estimate_s"] < NO_ESTIMATE_S]
        serving = [(ri, pos) for ri, pos in model.routes_by_stop.get(sid, ())
                   if model.routes[ri].mode == "emt" and pos < len(model.routes[ri].stops) - 1]
        for ri, _ in serving:
            route = model.routes[ri]
            same_line = [r for r in rows if r["line"] == route.line]
            if sum(1 for rj, _ in serving if model.routes[rj].line == route.line) > 1:
                last = model.stops[route.stops[-1]].name if route.stops[-1] in model.stops else None
                same_line = [r for r in same_line if _same_place(r["destination"], route.headsign, last)]  # several directions here
            if same_line:
                yield ri, sid, [(polled + r["estimate_s"], r["estimate_s"]) for r in same_line]


def _live_wait(model, ri: int, stop: str, vehicles: list[tuple[float, float]], midnight_ts: float, source: str,
               laplace: bool = False, corr: float = 0.0) -> LiveWait:
    """LiveWait from sorted (epoch time, error) vehicles, with the next one projected a headway after the last."""
    route = model.routes[ri]
    times = [t - midnight_ts for t, _ in vehicles]
    errs = [e for _, e in vehicles]
    pos = min(p for r, p in model.routes_by_stop[stop] if r == ri)
    band = route.band_for(times[-1] - route.bands[0].offsets[pos])
    # The vehicle after the last listed one comes a headway later, unless service ends before it.
    projected = band is not None and route.band_for(times[-1] + band.headway - band.offsets[pos]) is not None
    if projected:
        times.append(times[-1] + band.headway)
    return LiveWait(times, errs, projected, band.headway if band else 0.0, source, laplace, corr)


def _topology_index(model) -> dict[tuple[str, int], tuple[int, int]]:
    """(topology route id, station index) -> (model route index, position) where a train can be boarded. Lines
    7, 9 and 10 are one model route per section (model._metro): a section break's board shows the trains
    leaving it, so the station goes to the section starting there."""
    index: dict[tuple[str, int], tuple[int, int]] = {}
    for ri, route in enumerate(model.routes):
        topo = metro_topology(route)
        if topo is not None:
            for pos in range(len(route.stops) - 1):
                index.setdefault((topo[0], topo[1] + pos), (ri, pos))
    return index


def _metro_readings(model, data: LiveData, routes: dict | None = None):
    """(model route index, topology route, station index on it, position on the model route, [(time, error)]) for
    every fresh Metro board that maps to a model route: the trains it shows (`_metro_vehicles`)."""
    if not data.boards:
        return
    by_line = defaultdict(list)
    for r in (routes if routes is not None else load_routes()).values():
        by_line[r.line].append(r)
    index = _topology_index(model)
    for b in data.boards:
        vehicles = _metro_vehicles(b, data.now)
        if not vehicles:
            continue
        r, i = _route_for_board(by_line, gtfs_line(b["line"]), normalize(b["station_name"]), normalize(b["destination"]),
                                b.get("platform"))
        found = index.get((r.id, i)) if r is not None and i is not None else None
        if found is None:
            continue
        yield found[0], r, i, found[1], vehicles


# ---------- later boardings: trains seen upstream ----------
#
# A board shows the train nearest upstream of its station, and trains don't overtake. So walking upstream
# from a station k, each board's train is either the one the previous (nearer) board showed or the next one
# behind it, and the boards between k and the furthest one in view list every train that reaches k until
# that board's train does. Each reaches k at its board's time plus the running time between the two.
#
# Measured on 2026-10-22, 23 and 25 (every 10 min, 06:00-23:00, 780k projected arrivals against the arrival
# each train's own board showed at k): running is RUN_SCALE x the scheduled time, and the error is close to
# Laplace with a scale growing with the lead time (how far ahead of now the arrival is): about 25 s a minute
# ahead, 95 s at 8 min, 150 s at 17 min, 230 s at 35 min. EMT estimates, timed against when each bus reached
# the stop (500k sightings over the same days): Laplace too, scale 65 s at 3 min to go, 135 s at 12 min,
# 200 s at 25 min. Errors are shared: between one train and the next listed at a station they
# correlate 0.7-0.8 (a held or delayed line moves them all), between consecutive buses about 0.38. Drawn
# independently, the errors would scatter trains into irregular gaps and lengthen waits; shared, a long lead
# shifts the whole sequence and the wait tends to the statistical one.
#
# Where it pays: for a passenger reaching a Metro platform L ahead of now, the median live wait beat the
# statistical one (true mean headway, CV 0.35) by 38 s at L = 1 min, 23 s at 3, 14 s at 5, 8 s at 8 and 5 s
# at 10 min, and lost a little beyond, when trains more than 10 min ahead were used (METRO_MAX_LEAD_S). Bus
# estimates up to 30 min ahead helped at every lead (EMT_MAX_LEAD_S): by 106 s at 2 min, 46 s at 10 min,
# 26 s at 15 min, none by 30 min.

MAX_HOLE = 1  # stations in a row without a fresh board that a projection looks past (feed holes, e.g. Bernabéu)
SAME_TRAIN_UPSTREAM_S = 90  # a board's train projected within this of the nearer board's: the same train
RUN_SCALE = 1.03  # real running time / scheduled (the median residual is within 15 s at every lead up to 30 min)
METRO_MAX_LEAD_S, EMT_MAX_LEAD_S = 600, 1800  # vehicles further ahead than this are not used
METRO_LAPLACE_S, METRO_LAPLACE_PER_S = 20.0, 0.13  # Laplace scale = a + b x lead
EMT_LAPLACE_S, EMT_LAPLACE_PER_S = 40.0, 0.11  # ... x seconds to go when polled
METRO_ERR_CORR, EMT_ERR_CORR = 0.75, 0.35


def _upstream(r, k: int):
    """(station index, scheduled seconds from it to station k) going upstream from k, k itself first, to the
    start of the route or of k's section (trains change at section breaks: the board at the break shows the
    trains leaving it). Loops go round once; their indices run 0..n-1 (station n is station 0)."""
    n = len(r.stations) - 1
    j, run = k, 0.0
    for _ in range(n if r.circular else k + 1):
        yield j, run
        if (j == 0 and not r.circular) or j in r.section_breaks:
            return
        prev = j - 1 if j > 0 else n - 1
        run += r.cum_s[j if j > 0 else n] - r.cum_s[prev]
        j = prev


def projected_arrivals(r, k: int, readings: dict[int, list[tuple[float, float]]], now: float) -> list[tuple[float, float]]:
    """(epoch time, Laplace error scale) of the trains expected at station k of topology route r, in order,
    from the trains the boards upstream show (`readings`: station index -> [(time at that station, error)]).
    Stops at a run of more than MAX_HOLE stations without a fresh board (a train could pass unseen there),
    and METRO_MAX_LEAD_S ahead of now."""
    trains: list[tuple[float, float]] = []
    holes = 0
    for j, run in _upstream(r, k):
        got = readings.get(j)
        if not got:
            holes += 1
            if holes > MAX_HOLE:
                break
            continue
        holes = 0
        for at, _ in sorted(got):
            a = at + run * RUN_SCALE
            if trains and a < trains[-1][0] + SAME_TRAIN_UPSTREAM_S:
                continue  # the train a nearer board already shows (no overtaking), timed better there
            if a - now > METRO_MAX_LEAD_S:
                return trains
            trains.append((a, METRO_LAPLACE_S + METRO_LAPLACE_PER_S * max(0.0, a - now)))
    return trains


def later_waits(model, data: LiveData, midnight_ts: float, routes: dict | None = None) -> dict[tuple[int, str], LiveWait]:
    """(route index, boarding stop) -> the vehicles expected there, for a boarding at whatever time a
    simulated run reaches it: Metro trains projected from the boards upstream (`projected_arrivals`) and EMT
    estimates at the logged stops, each with a Laplace error growing with its lead time. A run that reaches
    the stop after the last of them takes the one projected a headway later, then the expected wait.
    Unlabelled loops are left out: their boards' directions are not told apart (trains.py). Lines 6 and 12
    are labelled (trains.LOOP_DIRECTION_LABELS)."""
    readings: dict[int, tuple] = {}
    for ri, r, i, _, vehicles in _metro_readings(model, data, routes):
        if r.circular and r.line not in LOOP_DIRECTION_LABELS:
            continue
        n = len(r.stations) - 1
        # By topology station: a section's projections look upstream to its start (`_upstream`), and no further.
        readings.setdefault(ri, (r, defaultdict(list)))[1][i % n if r.circular else i] += vehicles
    out = {}
    for ri, (r, got) in readings.items():
        route, n = model.routes[ri], len(r.stations) - 1
        start = metro_topology(route)[1]
        for pos, stop in enumerate(route.stops[:-1]):
            if (ri, stop) in out:
                continue  # loops list each station twice
            trains = projected_arrivals(r, pos % n if r.circular else start + pos, got, data.now)
            if trains:
                out[(ri, stop)] = _live_wait(model, ri, stop, trains, midnight_ts, "metro", True, METRO_ERR_CORR)
    for ri, sid, buses in _emt_readings(model, data):
        buses = [(t, EMT_LAPLACE_S + EMT_LAPLACE_PER_S * eta) for t, eta in sorted(buses) if t - data.now <= EMT_MAX_LEAD_S]
        if buses:
            out[(ri, sid)] = _live_wait(model, ri, sid, _merge(buses), midnight_ts, "emt", True, EMT_ERR_CORR)
    return out
