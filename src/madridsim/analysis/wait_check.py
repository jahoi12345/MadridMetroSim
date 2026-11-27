"""Does the router's Metro wait model match the waits the logged boards show?

The planner plans a Metro ride with half the published headway as the wait, and the Monte Carlo model
samples it from a length-biased gamma gap with a per-line irregularity (routing/montecarlo.py). The logged
arrivals give the real gaps between trains at each platform, so the wait of a passenger arriving at a random
moment follows from them directly: they land in a gap with probability proportional to its length, then wait
a uniform part of it.

Each (line, day type, hour band) cell compares that observed wait with
- the plan: half the published headway (what RAPTOR times a ride with),
- the router: the Monte Carlo wait from the published headway and the line's irregularity as `Distributions`
  holds it for a ride at the first gap's time in this band (its calibration cells are hours, shrunk towards the
  line's pooled figure; the "all" row has no single cell, so it gets the pooled figure),
- the band's own irregularity: the same with the raw CV of all the band's gaps,
- the shape: the same again with the headway the trains kept, to show whether the gamma form fits when the
  headway is right.
"""

import time
from collections import defaultdict

import numpy as np

from madridsim.analysis.coverage import BANDS
from madridsim.analysis.headways import clean_gaps, stored_arrivals
from madridsim.gtfs.network import gtfs_line
from madridsim.routing.model import day_type_of, get_model
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.planner import service_time

MIN_GAPS = 30  # a cell with fewer gaps says little about irregularity


def wait_stats(gaps: list[float]) -> dict:
    """Mean, median and 90th percentile (seconds) of the wait of a passenger arriving at a random moment,
    given the gaps between consecutive trains."""
    g = np.sort(np.asarray(gaps, dtype=float))
    total = g.sum()
    cum = np.concatenate([[0.0], np.cumsum(g)])
    w = np.arange(0.0, g[-1] + 1)  # P(wait <= w) = sum(min(w, gap)) / sum(gap), on a 1 s grid
    below = np.searchsorted(g, w, side="right")
    cdf = (cum[below] + w * (len(g) - below)) / total
    return {"mean": float((g * g).sum() / (2 * total)),
            "p50": float(w[np.searchsorted(cdf, 0.5)]), "p90": float(w[np.searchsorted(cdf, 0.9)])}


def headway_at(bands: list[tuple[float, float, float]], seconds: float) -> float | None:
    """The published headway in force at `seconds` of the service day, or None outside the service."""
    return next((hw for start, end, hw in bands if start <= seconds < end), None)


def band_of(seconds: float) -> str | None:
    hour = int(seconds // 3600)
    return next((label for lo, hi, label in BANDS if lo <= hour < hi), None)


def _model_wait(line: str, headway: float, dists: Distributions, runs: int = 20000,
                ts: float | None = None) -> tuple[float, float]:
    """(mean, 90th percentile) wait in seconds that the Monte Carlo model draws for a ride on `line` that a
    passenger is ready to board at timestamp `ts` (which picks the calibration cell; none = pooled)."""
    leg = {"type": "ride", "kind": "frequency", "mode": "metro", "line": line, "headway": headway, "ride_seconds": 0}
    if ts is not None:
        leg["ready"] = ts
    s = simulate([leg], 0.0, dists, runs=runs)
    return s["mean"] * 60, s["p90"] * 60


def check_waits(conn, days: float = 14, min_gaps: int = MIN_GAPS, dists: Distributions | None = None) -> list[dict]:
    """One row per (line, day type, band) with at least `min_gaps` logged gaps in the last `days` days; band
    "all" covers every hour. Times in seconds."""
    dists = dists or Distributions.from_db(conn)
    models: dict[str, object] = {}  # day type -> a model of a day of that type
    published: dict[tuple, list] = {}  # (day type, line) -> [(start, end, headway)], the router's bands
    cells: dict[tuple, dict] = defaultdict(lambda: {"gaps": [], "published": [], "ts": None})
    for r in clean_gaps(stored_arrivals(conn, time.time() - days * 86400)):
        line = gtfs_line(r["line"])
        midnight, secs = service_time(r["arrived_at"] - r["headway_s"] / 2)  # a gap belongs to its middle
        dt = day_type_of(midnight.date())
        if dt not in models:
            models[dt] = get_model(midnight.date())
        if (dt, line) not in published:
            # The longest route: Lines 7, 9 and 10 are a route per section, and most of a line's gaps are its trunk's.
            route = max((x for x in models[dt].routes if x.mode == "metro" and x.line == line and x.kind == "freq"),
                        key=lambda x: len(x.stops), default=None)
            published[(dt, line)] = [(b.start, b.end, b.headway) for b in route.bands] if route else []
        hw = headway_at(published[(dt, line)], secs)
        if hw is None:
            continue  # not a line the router plans by headway (Metro Ligero), or outside its service
        for band in ("all", band_of(secs)):
            if band:
                c = cells[(line, dt, band)]
                c["gaps"].append(r["headway_s"])
                c["published"].append(hw)
                if band != "all" and c["ts"] is None:
                    c["ts"] = midnight.timestamp() + secs  # a time in the cell, for the router's calibration lookup
    rows = []
    for (line, dt, band), c in cells.items():
        if len(c["gaps"]) < min_gaps:
            continue
        g = np.array(c["gaps"])
        pub, kept, cv_cell = float(np.mean(c["published"])), float(g.mean()), float(g.std() / g.mean())
        own = Distributions(line_gap_cv={("metro", line): cv_cell})
        runs = {"router": _model_wait(line, pub, dists, ts=c["ts"]), "cell_cv": _model_wait(line, pub, own),
                "shape": _model_wait(line, kept, own)}
        obs = wait_stats(c["gaps"])
        rows.append({
            "line": line, "day_type": dt, "band": band, "gaps": len(g),
            "published_s": pub, "kept_s": kept, "cv_pooled": dists.cv("metro", line),
            "cv_router": dists.cv("metro", line, c["ts"]), "cv_cell": cv_cell,
            "mean_s": {"plan": pub / 2, **{k: v[0] for k, v in runs.items()}, "observed": obs["mean"]},
            "p90_s": {**{k: v[1] for k, v in runs.items()}, "observed": obs["p90"]},
        })
    order = {"all": 0, **{label: i for i, (_, _, label) in enumerate(BANDS, start=1)}}
    num = lambda l: (int("".join(c for c in l if c.isdigit()) or 0), l)  # noqa: E731
    return sorted(rows, key=lambda x: (x["day_type"], num(x["line"]), order[x["band"]]))
