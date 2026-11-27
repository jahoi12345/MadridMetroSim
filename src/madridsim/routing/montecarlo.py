"""Monte Carlo evaluation of an itinerary: simulate it many times and report the spread of arrival times.

Each run samples, independently:
- walking speed (one per run, applied to every walk),
- the wait for each frequency service, on the headway the vehicles actually keep (EMT buses: the GTFS headway over
  the share of its buses that run, `service_ratio`): vehicle gaps are irregular, and a passenger arriving at random
  is more likely to land in a long gap, so the gap is drawn from the length-biased gap distribution
  and the wait is a uniform fraction of it (mean = H(1 + CV^2) / 2, more than the naive H/2),
- each ride's running time (a lognormal factor around the planned time, times the mode's and line's measured mean
  ratio of actual to planned time where `ride_mean` has one: Cercanías trains run ~5% over the timetable),
- delays to timetabled services (Cercanías, Metro Ligero), including missing a train and taking the next,
- station entry and interchange times (a lognormal factor around the default).

Every parameter lives in `Distributions`. The defaults are rough priors; `Distributions.from_db` replaces Metro
and EMT gap irregularity, ride-time spread (Metro, EMT, Cercanías) and Cercanías lateness with what the logger
has measured, per (day type, service hour) cell (see `cell_of`). A cell's figure is shrunk towards its line's,
and the line's towards the mode's, by how much data it rests on (`shrink`), so a sparse cell borrows strength
instead of falling off a sample-count cliff.
"""

import math
from dataclasses import MISSING, dataclass, field, fields

import numpy as np

from madridsim.analysis.coverage import DAY_TYPES, SERVICE_DAY_START_HOUR, day_type, service_slot
from madridsim.routing import transfers

# Calibration cells: one per (day type, hour of the service day). The service day runs 04:00-03:59, so the
# hours after midnight are 24-27 of the previous day's service (Saturday 00:30 is hour 24 of Friday's). These
# are the Monte Carlo's own: the coverage grid keeps its four labelled bands (analysis/coverage.BANDS).
HOURS = list(range(SERVICE_DAY_START_HOUR, SERVICE_DAY_START_HOUR + 24))
CELLS = [(dt, h) for dt in DAY_TYPES for h in HOURS]
PRIOR_N = 50  # samples at which a cell's own figure and its parent's weigh the same
MAX_CV = 1.5
REF_RIDE_S = 600  # `ride_sd` is the spread of a ride of this length
# Arrival-time measurement error per end of a measured ride (seconds), removed from the ride spread. EMT: a stop
# polled every ~3 min, 44 s by thinning the 74 s log of 2026-10-22 (analysis/bus_gaps.py); Cercanías: delays come
# in whole minutes (+/-30 s uniform); Metro: not identifiable from the boards (at most ~23 s from the hop
# variance), so none is removed.
TIMING_NOISE_S = {"metro": 0.0, "emt": 44.0, "cercanias": 17.0}
MODE_NAMES = {"metro": "Metro", "emt": "EMT bus", "cercanias": "Cercanías", "metro_ligero": "Metro Ligero"}


def cell_of(ts: float | None) -> tuple[str, int] | None:
    """(day type, hour of the service day, 4..27) of a timestamp, or None without a time. Holidays are Sundays.
    On the night the clocks go back hour 26 happens twice; both count in the same cell."""
    if ts is None:
        return None
    service_day, hour = service_slot(ts)
    return day_type(service_day), hour


def cell_lookup():
    """`cell_of` memoized by quarter hour (time zones shift by whole quarters), for the many samples of a fit."""
    memo: dict[int, tuple[str, int]] = {}

    def at(ts: float) -> tuple[str, int]:
        q = int(ts // 900)
        if q not in memo:
            memo[q] = cell_of(q * 900.0)
        return memo[q]
    return at


def shrink(value: float, n: float, parent: float, k: float = PRIOR_N) -> float:
    """A figure measured on n samples, pulled towards its parent's: weight n / (n + k) on its own."""
    return (n * value + k * parent) / (n + k) if n + k > 0 else parent


def gap_dispersion(groups) -> tuple[float, int]:
    """(sum of squared relative deviations, degrees of freedom) over groups of gaps, each relative to its own
    group's mean: the pooled within-group CV^2 is their ratio. A group is one platform or stop in one cell, so
    neither the scheduled headway changing through the day nor two directions with different headways counts as
    irregularity. Groups of one gap carry nothing."""
    ss, dof = 0.0, 0
    for g in groups:
        if len(g) < 2:
            continue
        m = sum(g) / len(g)
        if m > 0:
            ss += sum((x / m - 1) ** 2 for x in g)
            dof += len(g) - 1
    return ss, dof


def _gap_cv(gaps: list[float]) -> float | None:  # one group's CV, kept for callers that pooled by hand
    ss, dof = gap_dispersion([gaps])
    return min(MAX_CV, math.sqrt(ss / dof)) if dof else None


@dataclass
class Distributions:
    walk_speed_mean: float = 1.30  # m/s
    walk_speed_sd: float = 0.18
    gap_cv: dict = field(default_factory=lambda: {"metro": 0.35, "emt": 0.55})  # irregularity of vehicle gaps
    line_gap_cv: dict = field(default_factory=dict)  # (mode, line) -> calibrated CV, all hours and days pooled
    cell_gap_cv: dict = field(default_factory=dict)  # (mode, line, day type, hour) -> CV in that cell (shrunk)
    ride_sd: dict = field(default_factory=lambda: {"metro": 0.06, "emt": 0.18, "metro_ligero": 0.08, "cercanias": 0.06})
    # Measured ride spread by length: mode -> (a, b), the variance of log(actual / planned) being a + b / seconds
    # (rides vary less, relatively, the longer they are). `ride_sd` holds its value at REF_RIDE_S.
    ride_curve: dict = field(default_factory=dict)
    line_ride_scale: dict = field(default_factory=dict)  # (mode, line) -> factor on the mode's spread (shrunk)
    cell_ride_scale: dict = field(default_factory=dict)  # (mode, line, day type, hour) -> the same, per cell
    # Measured mean of actual / planned ride time (as total actual over total planned seconds), for the modes in
    # RIDE_MEAN_MODES: mode -> factor, shrunk towards 1, and (mode, line) -> factor, shrunk towards the mode's.
    # Empty: rides are centred on the planned time, as before 2026-11-11.
    ride_mean: dict = field(default_factory=dict)
    fixed_sd: float = 0.25  # entry / interchange time spread (lognormal sigma)
    # Timetabled services: probability of leaving on time, mean lateness (s) when late.
    late: dict = field(default_factory=lambda: {"cercanias": (0.55, 150.0), "metro_ligero": (0.75, 60.0)})
    cell_late: dict = field(default_factory=dict)  # (mode, day type, hour) -> the same, in that cell (shrunk)
    # (mode, line) -> the line's (p on time, mean lateness), shrunk towards the pooled figure; `lateness` applies it
    # to the cell's figure as a difference (p on time) and a ratio (mean lateness). Only fitted with PER_LINE_LATENESS (off).
    line_late: dict = field(default_factory=dict)
    # Optional correlation of the lateness of the trains a timetabled leg lists: mode -> (network share, line share,
    # line memory tau in s), see `sample_lateness`. Empty (independent trains) unless set: from_db doesn't fit it,
    # as the backtest showed no gain (see the note there); `fit_late_correlation` can, for experiments.
    late_corr: dict = field(default_factory=dict)
    # Share of the GTFS's buses that run (`fit_service`, from ride_times.emt_service at the logged stops): (mode,) ->
    # ratio shrunk towards 1; (mode, day type, hour) -> shrunk towards the mode's; (mode, line) -> shrunk towards the
    # mode's; (mode, line, day type, hour) -> shrunk towards line x the mode's cell / the mode's. Empty: all of them.
    service: dict = field(default_factory=dict)
    samples: dict = field(default_factory=dict)  # any key above -> the samples its figure rests on
    notes: list = field(default_factory=list)

    def __setstate__(self, state: dict) -> None:
        """Unpickling one stored before a field existed (`ride_mean`, 2026-11-11) gives that field its default."""
        for f in fields(self):
            if f.name not in state:
                state[f.name] = f.default_factory() if f.default_factory is not MISSING else f.default
        self.__dict__.update(state)

    @classmethod
    def default(cls) -> "Distributions":
        d = cls()
        d.notes.append("Reliability uses default variability assumptions (not yet calibrated from logs)")
        return d

    @classmethod
    def from_db(cls, conn, min_samples: int = PRIOR_N, until_ts: float | None = None, days: float = 14) -> "Distributions":
        """Defaults, replaced by what the logger measured in the `days` before `until_ts` (default now; nothing
        logged at or after it is read, so a backtest can fit on the past alone):
        - gap irregularity (CV) per Metro and EMT line, from the gaps between arrivals at each platform or stop
          (Metro gaps that hide a missed train or span a feed dropout are left out; EMT as analysis/bus_gaps.py);
        - ride-time spread per mode and line, from the same vehicle seen at two stops (analysis/ride_times.py);
        - Cercanías lateness, from the delays Renfe reported.
        Each is measured per (day type, service hour) cell, a gap placed by its middle, a ride by its start and a
        stop by its scheduled time, and pooled per line and per mode. `min_samples` sets the shrinkage: a figure
        on n samples (gaps' degrees of freedom, vehicle runs, Cercanías trips) gets weight n / (n + min_samples)
        against its parent: the cell's against the line's, the line's against the mode's, the mode's against the
        default. Below k samples a cell is still used, mostly its parent's figure."""
        import sqlite3
        import time

        from madridsim.analysis import bus_gaps, ride_times
        from madridsim.analysis.delays import MAX_DELAY_S, ON_TIME_S, fit_lateness, stop_delays
        from madridsim.analysis.headways import clean_gaps, flag_dropouts, line_silences, stored_arrivals
        from madridsim.gtfs.network import gtfs_line

        d = cls()
        k = min_samples
        cell_at = cell_lookup()
        until = time.time() if until_ts is None else until_ts
        since = until - days * 86400
        measured = []

        # --- gap irregularity ---
        groups: dict[str, dict[tuple, dict[tuple, list[float]]]] = {"metro": {}, "emt": {}}  # mode -> (line, cell) -> group -> gaps
        metro_records = []
        try:
            metro_records = stored_arrivals(conn, since, until=until)
            flag_dropouts(metro_records, line_silences(conn, since - 3600, until))
            for r in clean_gaps(metro_records):
                cell = cell_at(r["arrived_at"] - r["headway_s"] / 2)
                groups["metro"].setdefault((gtfs_line(r["line"]), cell), {}).setdefault(
                    (r["station_code"], r["platform"]), []).append(r["headway_s"])
        except sqlite3.Error:  # no table yet
            pass
        bus_arrivals, visits, stop_polls = [], [], {}
        try:  # one read of the EMT estimates serves the gaps, the ride samples and the service ratio
            bus_arrivals, untimed, poll_times, failed, visits, stop_polls = _bus_reads(conn, since, until)
            for g in bus_gaps.bus_gaps(bus_arrivals, untimed, poll_times, failed)[0]:
                cell = cell_at(g["arrived_at"] - g["gap_s"] / 2)
                groups["emt"].setdefault((g["line"], cell), {}).setdefault((g["stop_id"], g["destination"]), []).append(g["gap_s"])
        except sqlite3.Error:
            pass
        if FIT_BUS_SERVICE:
            samples = _bus_service_samples(visits, stop_polls, since, until)
            if d.fit_service("emt", samples, k):
                measured.append(f"EMT service measured at {len({s['stop_id'] for s in samples})} stops "
                                f"({d.service[('emt',)]:.0%} of the GTFS buses ran)")
        for mode, by_cell in groups.items():
            if not by_cell:
                continue
            cells = {key: gap_dispersion(g.values()) for key, g in by_cell.items()}
            lines: dict[str, list[float]] = {}
            for (line, _), (ss, dof) in cells.items():
                acc = lines.setdefault(line, [0.0, 0])
                acc[0] += ss
                acc[1] += dof
            mode_ss, mode_dof = sum(v[0] for v in lines.values()), sum(v[1] for v in lines.values())
            if not mode_dof:
                continue
            mode_cv2 = shrink(min(MAX_CV ** 2, mode_ss / mode_dof), mode_dof, d.gap_cv[mode] ** 2, k)
            d.gap_cv[mode] = math.sqrt(mode_cv2)
            d.samples[(mode,)] = mode_dof
            for line, (ss, dof) in lines.items():
                if dof:
                    d.line_gap_cv[(mode, line)] = math.sqrt(shrink(min(MAX_CV ** 2, ss / dof), dof, mode_cv2, k))
                    d.samples[(mode, line)] = dof
            for (line, cell), (ss, dof) in cells.items():
                if dof and (mode, line) in d.line_gap_cv:
                    parent = d.line_gap_cv[(mode, line)] ** 2
                    d.cell_gap_cv[(mode, line, *cell)] = math.sqrt(shrink(min(MAX_CV ** 2, ss / dof), dof, parent, k))
                    d.samples[(mode, line, *cell)] = dof
            name = MODE_NAMES[mode]
            own = sum(1 for key in d.cell_gap_cv if key[0] == mode and d.samples[key] >= k)
            measured.append(f"{name} irregularity measured on {mode_dof} gaps over {len(lines)} lines (CV {d.gap_cv[mode]:.2f} "
                            f"overall), {own} line/day type/hour cells with {k}+ gaps of their own")

        # --- ride-time spread ---
        rides: dict[str, list[dict]] = {}
        if metro_records:
            from madridsim.routing import measured as measured_hops

            # the spread around the ride times the planner uses: the measured hops (routing/measured.py) when it does
            hop_info = measured_hops.hop_times(metro_records) if measured_hops.USE_HOP_TIMES and SPREAD_AROUND_HOP_TIMES else None
            rides["metro"] = ride_times.metro_rides(metro_records, hop_info)
        if bus_arrivals:
            rides["emt"] = ride_times.emt_rides(bus_arrivals, ride_times.cached_emt_offsets({a["stop_id"] for a in bus_arrivals}))
        try:
            delays = stop_delays(conn, since, until=until)
        except sqlite3.OperationalError:  # no table yet
            delays = []
        if delays:
            rides["cercanias"] = ride_times.cercanias_rides(delays)
        for mode, samples in rides.items():
            if d.fit_rides(mode, samples, k):
                measured.append(f"{MODE_NAMES[mode]} ride-time spread measured on {d.samples[('ride', mode)]} "
                                f"vehicle runs ({d.ride_sigma(mode, None, None, 300):.2f} on a 5 min ride, "
                                f"{d.ride_sigma(mode, None, None, 1800):.2f} on 30 min)")

        # --- Cercanías lateness ---
        rows = [{**r, "delay_s": min(max(r["delay_s"], 0), MAX_DELAY_S)} for r in delays]  # as delays.stored_delays
        trips = {(r["trip_id"], r["day"]) for r in rows}
        if trips:
            prior_on, prior_late = d.late["cercanias"]
            p_on, mean_late = fit_lateness([r["delay_s"] for r in rows])
            n_late = len({(r["trip_id"], r["day"]) for r in rows if r["delay_s"] >= ON_TIME_S})
            pooled = (shrink(p_on, len(trips), prior_on, k), shrink(mean_late, n_late, prior_late, k))
            d.late["cercanias"] = pooled
            d.samples[("cercanias",)] = len(trips)
            in_cell: dict[tuple, list[dict]] = {}
            for r in rows:
                in_cell.setdefault(cell_at(r["scheduled"]), []).append(r)
            for cell, cell_rows in in_cell.items():
                n = len({(r["trip_id"], r["day"]) for r in cell_rows})
                n_late = len({(r["trip_id"], r["day"]) for r in cell_rows if r["delay_s"] >= ON_TIME_S})
                c_on, c_late = fit_lateness([r["delay_s"] for r in cell_rows])
                d.cell_late[("cercanias", *cell)] = (shrink(c_on, n, pooled[0], k), shrink(c_late, n_late, pooled[1], k))
                d.samples[("cercanias", *cell)] = n
            if PER_LINE_LATENESS:
                trip_line = _cercanias_trip_lines()
                by_line: dict[str, list[dict]] = {}
                for r in rows:
                    if r["trip_id"] in trip_line:
                        by_line.setdefault(trip_line[r["trip_id"]][0], []).append(r)
                for line, line_rows in by_line.items():
                    n = len({(r["trip_id"], r["day"]) for r in line_rows})
                    n_late = len({(r["trip_id"], r["day"]) for r in line_rows if r["delay_s"] >= ON_TIME_S})
                    l_on, l_late = fit_lateness([r["delay_s"] for r in line_rows])
                    d.line_late[("cercanias", line)] = (shrink(l_on, n, pooled[0], k), shrink(l_late, n_late, pooled[1], k))
                    d.samples[("cercanias", "line", line)] = n
            # Correlated lateness (`fit_late_correlation` -> `late_corr`) is deliberately NOT fitted here: backtested
            # 2026-10-27 (analysis/backtest.py, seed 1, 10-22..26) it left Brier unchanged (0.1217 -> 0.1221; paired
            # Cercanías cases 0.1384 -> 0.1383) and widened the miss (Metro + Cercanías above p90 11% -> 17%).
            own = sum(1 for key in d.cell_late if d.samples[key] >= k)
            measured.append(f"Cercanías lateness measured from {len(trips)} logged Renfe trips ({p_on:.0%} of stops on time, "
                            f"otherwise {mean_late / 60:.0f} min late on average), {own} day type/hour cells with {k}+ trips of their own")
        if measured:
            d.notes.append("; ".join(measured) + "; cells with fewer samples lean on their line's or mode's figure; "
                           "other variability uses defaults")
        else:
            d.notes.append("Reliability uses default variability assumptions (not enough logged data yet)")
        return d

    def fit_rides(self, mode: str, samples: list[dict], k: float = PRIOR_N) -> bool:
        """Set the mode's ride-spread curve and its lines' and cells' factors from ride samples
        (analysis/ride_times.py). The curve, var = a + b / seconds, is fitted to the squared log ratios less the
        timing noise (TIMING_NOISE_S); a line's factor^2 is its samples' mean squared log ratio (less noise) over
        the curve's, shrunk towards 1 by its vehicle runs, and a cell's is shrunk towards its line's. False (and
        nothing set) with fewer than k runs: the curve's shape needs more than a cell's worth."""
        runs = {s["run"] for s in samples}
        if len(runs) < k or len(samples) < 30:
            return False
        r = np.array([s["log_ratio"] for s in samples])
        secs = np.array([s["planned_s"] for s in samples], dtype=float)
        mean_fitted = FIT_RIDE_MEAN and mode in RIDE_MEAN_MODES
        if mean_fitted:  # the spread is then around the fitted mean, not around the plan
            self._fit_ride_mean(mode, samples, k)
            r = r - np.array([math.log(self.ride_factor(mode, s["line"])) for s in samples])
        y = r ** 2 - 2 * TIMING_NOISE_S.get(mode, 0.0) ** 2 / secs ** 2
        X = np.column_stack([np.ones_like(secs), 1 / secs])
        coef = np.linalg.lstsq(X, y, rcond=None)[0]
        if coef[0] < 0 or coef[1] < 0:  # one term is enough: refit with the other alone
            one = 0 if coef[1] < 0 else 1
            coef = np.zeros(2)
            coef[one] = max(0.0, float(X[:, one] @ y / (X[:, one] @ X[:, one])))
        a, b = float(coef[0]), float(coef[1])
        a = max(a, 0.01 ** 2 - b / REF_RIDE_S)  # all noise: floor the spread at 0.01
        prior = self.ride_sd.get(mode, 0.1)
        n_runs = len(runs)
        # The mode's level, shrunk towards the default at REF_RIDE_S like every other figure.
        level = shrink(1.0, n_runs, prior ** 2 / (a + b / REF_RIDE_S), k)
        self.ride_curve[mode] = (a * level, b * level)
        self.ride_sd[mode] = math.sqrt((a + b / REF_RIDE_S) * level)
        self.samples[("ride", mode)] = n_runs
        model = (a + b / secs) * level
        cell_at = cell_lookup()
        by: dict[tuple, list[int]] = {}
        for i, s in enumerate(samples):
            by.setdefault((s["line"],), []).append(i)
            by.setdefault((s["line"], *cell_at(s["start"])), []).append(i)
        for key, idx in sorted(by.items(), key=lambda kv: len(kv[0])):  # lines before their cells
            n = len({samples[i]["run"] for i in idx})
            own = max(0.0, float(y[idx].sum() / model[idx].sum()))
            if len(key) == 1:
                self.line_ride_scale[(mode, *key)] = math.sqrt(shrink(own, n, 1.0, k))
            else:
                parent = self.line_ride_scale[(mode, key[0])] ** 2
                self.cell_ride_scale[(mode, *key)] = math.sqrt(shrink(own, n, parent, k))
            self.samples[("ride", mode, *key)] = n
        return True

    def fit_service(self, mode: str, samples: list[dict], k: float = PRIOR_N) -> bool:
        """`service` from (stop, line, hour) samples of buses seen against buses scheduled (ride_times.emt_service),
        each figure the ratio of their sums, shrunk by its scheduled buses (k of them weigh as much as the parent).
        False (nothing set) without samples."""
        sums: dict[tuple, list[float]] = {}
        cell_at = cell_lookup()
        for x in samples:
            cell = cell_at(x["start"] + 1800)
            for key in ((mode,), (mode, *cell), (mode, x["line"]), (mode, x["line"], *cell)):
                acc = sums.setdefault(key, [0.0, 0.0])
                acc[0] += x["observed"]
                acc[1] += x["scheduled"]
        if not sums.get((mode,), [0, 0])[1]:
            return False

        def fit(key, parent):
            o, e = sums[key]
            self.service[key] = min(SERVICE_RANGE[1], max(SERVICE_RANGE[0], shrink(o / e, e, parent, k)))
            self.samples[("service", *key)] = e

        fit((mode,), 1.0)
        top = self.service[(mode,)]
        for key in sums:
            if len(key) in (2, 3):  # (mode, line) and (mode, day type, hour): towards the mode's
                fit(key, top)
        for key in sums:
            if len(key) == 4:
                cell = self.service.get((mode, *key[2:]), top)
                fit(key, self.service[(mode, key[1])] * cell / top)
        return True

    def service_ratio(self, mode: str, line: str | None, ts: float | None = None) -> float:
        """Share of the scheduled vehicles that run, for a wait at `ts`: the line's (day type, hour) cell, else the
        line's figure moved by the mode's cell, else the mode's cell, else the line's, the mode's, or 1."""
        sv = self.service
        if not sv:
            return 1.0
        cell = cell_of(ts)
        top = sv.get((mode,), 1.0)
        if cell and (mode, line, *cell) in sv:
            return sv[(mode, line, *cell)]
        mode_cell = sv.get((mode, *cell)) if cell else None
        if (mode, line) in sv:
            return sv[(mode, line)] * (mode_cell / top if mode_cell else 1.0)
        return mode_cell or top

    def _fit_ride_mean(self, mode: str, samples: list[dict], k: float = PRIOR_N) -> None:
        """`ride_mean` of a mode and its lines: total actual over total planned seconds of the ride samples, a
        line's shrunk towards the mode's and the mode's towards 1 by their vehicle runs (as `shrink`)."""
        by: dict[str, list[float]] = {}
        for s in samples:
            acc = by.setdefault(s["line"], [0.0, 0.0])
            acc[0] += s["actual_s"]
            acc[1] += s["planned_s"]
        runs: dict[str, set] = {}
        for s in samples:
            runs.setdefault(s["line"], set()).add(s["run"])
        total_a, total_p = sum(v[0] for v in by.values()), sum(v[1] for v in by.values())
        n_runs = len({s["run"] for s in samples})
        mode_f = shrink(total_a / total_p, n_runs, 1.0, k) if total_p > 0 else 1.0
        self.ride_mean[mode] = mode_f
        for line, (a, p) in by.items():
            if p > 0:
                self.ride_mean[(mode, line)] = shrink(a / p, len(runs[line]), mode_f, k)

    def ride_factor(self, mode: str, line: str | None = None) -> float:
        """Mean actual / planned time of a ride (`ride_mean`): the line's, else the mode's, else 1."""
        return self.ride_mean.get((mode, line), self.ride_mean.get(mode, 1.0))

    def cv(self, mode: str, line: str, ts: float | None = None) -> float:
        """Irregularity of the line's gaps at time `ts`: the (day type, hour) cell's figure if measured (already
        shrunk towards the line's), else the line's pooled one, else the mode's. Without a time, the pooled figure."""
        cell = cell_of(ts)
        if cell and (mode, line, *cell) in self.cell_gap_cv:
            return self.cell_gap_cv[(mode, line, *cell)]
        return self.line_gap_cv.get((mode, line), self.gap_cv.get(mode, 0.4))

    def ride_sigma(self, mode: str, line: str | None, ts: float | None = None, seconds: float | None = None) -> float:
        """Lognormal sigma of a ride's actual / planned time: the mode's spread for a ride of `seconds` (measured
        between 4 and 60 min; without a length or a measured curve, `ride_sd`), times the line's or the (day type,
        hour) cell's factor."""
        if mode in self.ride_curve and seconds:
            a, b = self.ride_curve[mode]
            base = math.sqrt(a + b / min(max(seconds, 240.0), 3600.0))
        else:
            base = self.ride_sd.get(mode, 0.1)
        cell = cell_of(ts)
        if cell and (mode, line, *cell) in self.cell_ride_scale:
            return base * self.cell_ride_scale[(mode, line, *cell)]
        return base * self.line_ride_scale.get((mode, line), 1.0)

    def lateness(self, mode: str, ts: float | None = None, line: str | None = None) -> tuple[float, float]:
        """(probability of leaving on time, mean lateness in s when late) for a timetabled service scheduled
        at `ts`: the cell's figure if measured (shrunk towards the pooled one), else the pooled one, else a
        generic default; with a `line` that has a figure of its own (`line_late`), moved by how that line
        differs from the pooled one."""
        cell = cell_of(ts)
        if cell and (mode, *cell) in self.cell_late:
            p_on, mean_late = self.cell_late[(mode, *cell)]
        else:
            p_on, mean_late = self.late.get(mode, (0.8, 60.0))
        if line is not None and (mode, line) in self.line_late and mode in self.late:
            (l_on, l_late), (m_on, m_late) = self.line_late[(mode, line)], self.late[mode]
            p_on = min(0.99, max(0.0, p_on + l_on - m_on))
            mean_late = mean_late * (l_late / m_late if m_late > 0 else 1.0)
        return p_on, mean_late


# ---------- correlated lateness of timetabled trains ----------

# Experiment switch: per-line Cercanías lateness (`line_late`). Off: backtested 2026-10-27 (seed 1, 10-22..26, with
# Renfe's cancellations) it changed nothing that matters (Cercanías cases with the same itinerary: Brier 0.1412 ->
# 0.1410, coverage 87.2% both) and made Metro + Cercanías worse (Brier 0.1581 -> 0.1626), although the lines do
# differ (mean lateness when late: C1 3 min, C2/C4 7-8 min).
PER_LINE_LATENESS = False
# Metro ride spread measured around the planner's ride times, i.e. the measured hop times (routing/measured.py) when
# those are on, rather than the timetable's: around the timetable it also counted the timetable's errors as spread.
SPREAD_AROUND_HOP_TIMES = True
# Rides scaled by their mode's and line's measured mean actual / planned time (`Distributions.ride_mean`), for these
# modes. On 2026-10-22..11-10 Cercanías trains took 4-5% longer than the timetable between any two stops (+65 s on
# the average ride, growing with its length), which a mean-1 spread around the timetable left out; Metro rides are
# planned on measured hop times (routing/measured.py), so theirs is ~1. EMT buses run ~10% faster than the GTFS
# between the logged stops: fitted on 2026-10-22..11-04 (0.92 after shrinking by line), it put the held-out week's
# 12,082 bus rides 54% under their predicted median and 90% under the p90 (69% and 95% without the mean), mean error
# -13 s against -110 s (added 2026-11-12). FIT_RIDE_MEAN = False is the rollback switch for all three modes,
# dropping "emt" from RIDE_MEAN_MODES for buses alone (docs/timing_calibration_2026-11.md).
FIT_RIDE_MEAN = True
RIDE_MEAN_MODES = ("metro", "cercanias", "emt")
# EMT waits on the GTFS headway over the share of the GTFS's buses that run (`Distributions.service`, measured at the
# logged stops by line, day type and hour, shrunk line -> mode; a line without logged stops takes the mode's cell).
# On 2026-11-04 the 37 stops saw 77% of the scheduled buses, 84% on Saturday 11-07, 87% on Sunday 11-08, and the
# replayed bus waits were 0.82-0.86 x the GTFS headway against 0.61 x in the model. False is the rollback switch
# (docs/timing_calibration_2026-11.md).
FIT_BUS_SERVICE = True
SERVICE_RANGE = (0.3, 1.5)  # a measured ratio is kept within this
LATE_PAIR_MAX_S = 3600  # trains at one stop this close in schedule are compared
LATE_CORR_MIN_PAIRS = 500
LATE_TAU_RANGE = (300.0, 4 * 3600.0)


def normal_scores(values) -> np.ndarray:
    """Each value's normal score: the standard normal quantile of its mid-rank (ties share one)."""
    from statistics import NormalDist

    v = np.asarray(values, dtype=float)
    _, inv, counts = np.unique(v, return_inverse=True, return_counts=True)
    mid = np.cumsum(counts) - (counts - 1) / 2
    inv_cdf = NormalDist().inv_cdf
    return np.array([inv_cdf(u) for u in (mid[inv] - 0.5) / len(v)])


def _cercanias_trip_lines() -> dict[str, tuple[str, str]]:
    """trip_id -> (line, direction) from the Cercanías GTFS."""
    import csv

    from madridsim import config

    feed = config.GTFS_DIR / "cercanias"
    if not (feed / "trips.txt").exists():
        return {}
    with open(feed / "routes.txt", encoding="utf-8-sig", newline="") as f:
        names = {r["route_id"]: r.get("route_short_name") or r["route_id"] for r in csv.DictReader(f)}
    with open(feed / "trips.txt", encoding="utf-8-sig", newline="") as f:
        return {r["trip_id"]: (names.get(r["route_id"], r["route_id"]), r.get("direction_id", "")) for r in csv.DictReader(f)}


def fit_late_correlation(rows: list[dict], trip_line: dict) -> tuple[float, float, float, int] | None:
    """(network share, line share, tau s, pairs) of the correlation of trains' lateness, from logged delays (rows of
    `delays.stop_delays`: trip_id, stop_id, scheduled, delay_s) and trip_id -> (line, direction).

    Delays become normal scores (a Gaussian copula, so the lateness distributions stay as fitted). Pairs of trains
    at the same stop scheduled within LATE_PAIR_MAX_S: those of different lines give the network share (on
    2026-10-22..26: 0.12-0.16, flat in the gap); those of one line and direction a correlation fading with the gap
    (0.51 within 10 min, 0.41 at 10-30, 0.31 at 30-60), fitted as network + line * exp(-gap / tau). None with fewer
    than LATE_CORR_MIN_PAIRS pairs of either kind."""
    rows = [r for r in rows if r["trip_id"] in trip_line]
    if len(rows) < 2:
        return None
    z = normal_scores([r["delay_s"] for r in rows])
    by_stop: dict[str, list[tuple[float, float, tuple]]] = {}
    for r, zz in zip(rows, z):
        by_stop.setdefault(r["stop_id"], []).append((r["scheduled"], zz, trip_line[r["trip_id"]]))
    other, same = [], []  # (z_i, z_j) / (gap, z_i, z_j)
    for visits in by_stop.values():
        visits.sort()
        for i, (t_i, z_i, l_i) in enumerate(visits):
            for t_j, z_j, l_j in visits[i + 1:]:
                gap = t_j - t_i
                if gap > LATE_PAIR_MAX_S:
                    break
                if gap <= 0:
                    continue
                if l_i == l_j:
                    same.append((gap, z_i, z_j))
                elif l_i[0] != l_j[0]:
                    other.append((z_i, z_j))
    if len(other) < LATE_CORR_MIN_PAIRS or len(same) < LATE_CORR_MIN_PAIRS:
        return None
    o = np.array(other)
    network = float(np.clip(np.corrcoef(o[:, 0], o[:, 1])[0, 1], 0.0, 0.9))
    a = np.array(same)
    xs, ys, ws = [], [], []
    for lo, hi in ((0, 600), (600, 1800), (1800, LATE_PAIR_MAX_S)):
        m = (a[:, 0] > lo) & (a[:, 0] <= hi)
        if m.sum() >= 50:
            y = float(np.corrcoef(a[m, 1], a[m, 2])[0, 1]) - network
            if y > 0:
                xs.append(float(a[m, 0].mean()))
                ys.append(math.log(y))
                ws.append(float(m.sum()))
    if not xs:
        return network, 0.0, LATE_TAU_RANGE[0], len(other) + len(same)
    x, y, w = np.array(xs), np.array(ys), np.array(ws)
    if len(x) >= 2:
        xm, ym = np.average(x, weights=w), np.average(y, weights=w)
        slope = float(np.sum(w * (x - xm) * (y - ym)) / np.sum(w * (x - xm) ** 2))
        tau = float(np.clip(-1 / slope, *LATE_TAU_RANGE)) if slope < 0 else LATE_TAU_RANGE[1]
        log_b = ym + xm / tau
    else:
        tau, log_b = LATE_TAU_RANGE[1], float(y[0] + x[0] / LATE_TAU_RANGE[1])
    line = float(np.clip(math.exp(log_b), 0.0, 0.95 - network))
    return network, line, tau, len(other) + len(same)


_erf = np.vectorize(math.erf, otypes=[float])


def sample_lateness(rng, runs: int, dep: np.ndarray, lines: list, p_on: np.ndarray, mean_late: np.ndarray,
                    corr: tuple[float, float, float] | None) -> np.ndarray:
    """(runs, trains) lateness in seconds: late with probability 1 - p_on, then exponential with mean `mean_late`,
    per train. With `corr` (network share, line share, tau) the draws come from correlated normals mapped through
    each train's own distribution, so every train keeps its marginal: a per-run network factor, a per-line process
    along the line's trains whose memory fades over tau, and the train's own noise."""
    n = len(dep)
    if not corr:
        return (rng.random((runs, n)) > p_on) * rng.exponential(mean_late, (runs, n))
    network, line_share, tau = corr
    z = math.sqrt(network) * rng.standard_normal((runs, 1)) + math.sqrt(max(0.0, 1 - network - line_share)) * rng.standard_normal((runs, n))
    if line_share > 0:
        part = np.zeros((runs, n))
        for line in dict.fromkeys(lines):
            prev = None
            for i in sorted((i for i in range(n) if lines[i] == line), key=lambda i: dep[i]):
                e = rng.standard_normal(runs)
                if prev is None:
                    x = e
                else:
                    r = math.exp(-max(0.0, dep[i] - dep[prev]) / tau)
                    x = r * x + math.sqrt(1 - r * r) * e
                part[:, i] = x
                prev = i
        z = z + math.sqrt(line_share) * part
    u = 0.5 * (1 + _erf(z / math.sqrt(2)))
    q = np.clip((u - p_on) / np.maximum(1 - p_on, 1e-12), 0.0, 1 - 1e-12)
    return np.where(u > p_on, -mean_late * np.log1p(-q), 0.0)


def _bus_reads(conn, since: float, until: float):
    """What analysis/bus_gaps.stored_arrivals reads and returns (arrivals, untimed, poll times, failed polls by stop),
    plus the bus visits and each stop's poll times it builds them from, so that the service ratio
    (`_bus_service_samples`) needn't read the EMT estimates a second time. Same queries, same classification."""
    import re

    from madridsim.analysis import bus_gaps

    visits = bus_gaps.find_visits(conn.execute(bus_gaps.ROWS_SQL, (since, until)))
    stop_polls: dict[str, list[float]] = {}
    for stop_id, polled_at in conn.execute(
            "SELECT DISTINCT stop_id, polled_at FROM emt_arrivals INDEXED BY emt_arrivals_time"
            " WHERE polled_at >= ? AND polled_at < ? ORDER BY polled_at", (since, until)):
        stop_polls.setdefault(stop_id, []).append(polled_at)
    poll_times = [t for (t,) in conn.execute(
        "SELECT polled_at FROM polls WHERE source='emt' AND ok=1 AND polled_at >= ? AND polled_at < ? ORDER BY polled_at",
        (since, until))]
    failed: dict[str, list[float]] = {}
    for polled_at, error in conn.execute(
            "SELECT polled_at, error FROM polls WHERE source='emt' AND ok=0 AND polled_at >= ? AND polled_at < ?"
            " ORDER BY polled_at", (since, until)):
        named = re.match(r"stop (\S+?):", error or "")
        if named:
            failed.setdefault(named.group(1), []).append(polled_at)
    arrivals, untimed = bus_gaps.classify(visits, poll_times, failed, until, bus_gaps.next_polls(stop_polls, visits))
    return arrivals, untimed, poll_times, failed, visits, stop_polls


def _bus_service_samples(visits, stop_polls: dict[str, list[float]], since: float, until: float) -> list[dict]:
    """ride_times.emt_service over the bus visits and stop polls `_bus_reads` found in [since, until)."""
    from madridsim.analysis import ride_times

    if not stop_polls:
        return []
    schedule = ride_times.cached_emt_schedule(set(stop_polls))
    return ride_times.emt_service(visits, stop_polls, schedule, since, until)


def _lognormal(rng, sigma, n):
    return rng.lognormal(-sigma * sigma / 2, sigma, n)  # mean 1


def simulate(legs: list[dict], depart_ts: float, dists: Distributions, runs: int = 1000,
             arrive_by: float | None = None, seed: int = 7, leg_stats: list | None = None) -> dict:
    """leg_stats (optional, for routing/backup.py): a list that gets one dict per leg, {"ready": the runs' times
    on reaching it}, plus "wait" (frequency rides) or "boarded" (the scheduled departure of the train taken) and
    "board_at" (when it actually left) for timetabled rides, then a last {"arrive": arrival times}. It changes
    nothing else: the same seed gives the same runs with or without it."""
    rng = np.random.default_rng(seed)
    t = np.full(runs, float(depart_ts))
    k = dists.walk_speed_mean / 1.30  # bounds scale with a request's own walking speed (routing/prefs.py)
    speed = np.clip(rng.normal(dists.walk_speed_mean, dists.walk_speed_sd, runs), 0.7 * k, 2.2 * k)
    missed = np.zeros(runs, dtype=bool)
    for leg in legs:
        stat = {"ready": t.copy()} if leg_stats is not None else {}  # per-leg stats (leg_stats)
        if leg_stats is not None:
            leg_stats.append(stat)
        kind = leg["type"]
        if kind == "walk":
            t += leg["metres"] / speed
            if leg.get("entry_s"):
                t += leg["entry_s"] * _lognormal(rng, dists.fixed_sd, runs)
        elif kind == "transfer":
            if leg.get("kind") == "walk":
                street = leg["metres"] * transfers.STREET_DETOUR
                fixed = max(0.0, leg["seconds"] - street / dists.walk_speed_mean)  # planned at that speed
                t += street / speed + fixed * _lognormal(rng, dists.fixed_sd, runs)
            else:  # interchange inside a Metro station, or an official minimum transfer time
                t += leg["seconds"] * _lognormal(rng, dists.fixed_sd, runs)
        elif kind == "ride" and leg.get("kind") == "frequency":
            h, cv = leg["headway"], dists.cv(leg["mode"], leg["line"], leg.get("ready") or leg.get("depart"))
            if leg["mode"] == "emt":  # the buses that actually run (`service_ratio`)
                h = h / dists.service_ratio("emt", leg["line"], leg.get("ready") or leg.get("depart"))
            am = leg.get("alert_model") or {}  # an active service alert on the line (routing/alerts.py): wider
            if am.get("gap_cv_factor", 1.0) > 1.0:
                cv = max(cv, min(MAX_CV, cv * am["gap_cv_factor"]))
            if am.get("extra_board_s"):  # finding a moved stop
                t += rng.random(runs) * am["extra_board_s"]
            shape = 1 / (cv * cv)
            gap = rng.gamma(shape + 1, h / shape, runs)  # length-biased gap
            wait = rng.random(runs) * gap
            if leg.get("_live"):  # live arrival times at this stop (routing/live.py), per run: the random wait is the fallback
                wait = leg["_live"].sample_wait(rng, t, wait, shape)
            t += wait
            stat["wait"] = wait  # per-leg stats (leg_stats)
            sigma = dists.ride_sigma(leg["mode"], leg["line"], leg.get("depart"), leg["ride_seconds"])
            sigma *= am.get("ride_sd_factor", 1.0)
            t += leg["ride_seconds"] * dists.ride_factor(leg["mode"], leg["line"]) * _lognormal(rng, sigma, runs)
            if am.get("extra_alight_s"):
                t += rng.random(runs) * am["extra_alight_s"]
        elif kind == "ride":
            # Timetabled: every listed train gets its own lateness (`sample_lateness`: independent unless
            # `late_corr` is set) and you take the first to actually leave once
            # you're there, which may be a late one scheduled before you arrived (`earlier_departures`, from the
            # planner) or one overtaken by the next. A train that left before you got there is missed. With no
            # listed train left you take the last one listed (`missed_last_listed` counts those runs).
            listed = leg.get("departures") or []
            if not listed:
                continue
            earlier = leg.get("earlier_departures") or []
            lines_of = list(leg.get("earlier_departure_lines") or [leg.get("line")] * len(earlier)) + \
                list(leg.get("departure_lines") or [leg.get("line")] * len(listed))
            order = sorted(range(len(earlier) + len(listed)), key=lambda i: tuple((list(earlier) + list(listed))[i]))
            deps = [tuple((list(earlier) + list(listed))[i]) for i in order]
            lines_of = [lines_of[i] for i in order]
            by_dep = np.array([dists.lateness(leg["mode"], d, line) for (d, _), line in zip(deps, lines_of)])  # each train's own cell (and line)
            p_on, mean_late = by_dep[:, 0], by_dep[:, 1]
            dep = np.array([d for d, _ in deps])
            arr = np.array([a for _, a in deps])
            late = sample_lateness(rng, runs, dep, lines_of, p_on, mean_late, dists.late_corr.get(leg["mode"]))
            actual = dep[None, :] + late
            ok = actual >= t[:, None]
            first = np.where(ok.any(axis=1), np.where(ok, actual, np.inf).argmin(axis=1), len(deps) - 1)
            missed |= ~ok.any(axis=1)
            rows = np.arange(runs)
            sigma = dists.ride_sigma(leg["mode"], leg.get("line"), leg.get("depart") or deps[0][0], float(np.median(arr - dep)))
            ride = (arr - dep)[first] * dists.ride_factor(leg["mode"], leg.get("line")) * _lognormal(rng, sigma, runs)
            stat.update(boarded=dep[first], board_at=actual[rows, first])  # per-leg stats (leg_stats)
            t = np.maximum(t, actual[rows, first]) + ride
    if leg_stats is not None:
        leg_stats.append({"arrive": t.copy()})
    minutes = (t - depart_ts) / 60
    q = np.percentile(minutes, [10, 50, 90])
    hist, edges = np.histogram(minutes, bins=24)
    return {
        "runs": runs, "mean": round(float(minutes.mean()), 1),
        "p10": round(float(q[0]), 1), "p50": round(float(q[1]), 1), "p90": round(float(q[2]), 1),
        "arrive_p50": float(depart_ts + q[1] * 60), "arrive_p90": float(depart_ts + q[2] * 60),
        "on_time": round(float((t <= arrive_by).mean()), 3) if arrive_by else None,
        "missed_last_listed": round(float(missed.mean()), 3),
        "histogram": {"counts": hist.tolist(), "edges": [round(float(e), 2) for e in edges]},
    }
