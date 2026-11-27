"""Correlated lateness of timetabled trains: the sampler keeps each train's distribution, and the fit recovers
the correlation it was given."""

from datetime import datetime

import numpy as np
import pytest

from madridsim.routing.montecarlo import Distributions, fit_late_correlation, normal_scores, sample_lateness, simulate

T = datetime(2026, 10, 23, 9, 0).timestamp()


def _trains(n_per_line=6, spacing=600.0, lines=("C3", "C4")):
    dep, names = [], []
    for k, line in enumerate(lines):
        for i in range(n_per_line):
            dep.append(T + i * spacing + k * 120)
            names.append(line)
    return np.array(dep), names


def test_without_correlation_it_is_the_independent_draw():
    dep, lines = _trains()
    p_on, mean = np.full(len(dep), 0.3), np.full(len(dep), 300.0)
    a = sample_lateness(np.random.default_rng(5), 100, dep, lines, p_on, mean, None)
    rng = np.random.default_rng(5)
    b = (rng.random((100, len(dep))) > p_on) * rng.exponential(mean, (100, len(dep)))
    assert np.array_equal(a, b)


def test_correlated_draws_keep_each_trains_distribution():
    dep, lines = _trains()
    p_on, mean = np.full(len(dep), 0.2), np.linspace(200, 500, len(dep))
    late = sample_lateness(np.random.default_rng(1), 40000, dep, lines, p_on, mean, (0.15, 0.35, 2400.0))
    assert (late == 0).mean(axis=0) == pytest.approx(p_on, abs=0.01)
    when_late = np.array([late[late[:, i] > 0, i].mean() for i in range(len(dep))])
    assert when_late == pytest.approx(mean, rel=0.03)


def test_trains_of_a_line_are_more_alike_than_trains_of_different_lines():
    dep, lines = _trains()
    late = sample_lateness(np.random.default_rng(2), 40000, dep, lines, np.full(len(dep), 0.0), np.full(len(dep), 300.0),
                           (0.15, 0.35, 2400.0))
    z = np.column_stack([normal_scores(late[:, i]) for i in range(len(dep))])
    c = np.corrcoef(z.T)
    assert c[0, 1] == pytest.approx(0.15 + 0.35 * np.exp(-600 / 2400), abs=0.02)  # C3, 10 min apart
    assert c[0, 5] == pytest.approx(0.15 + 0.35 * np.exp(-3000 / 2400), abs=0.02)  # C3, 50 min apart
    assert c[0, 6] == pytest.approx(0.15, abs=0.02)  # C3 and C4


def test_fit_recovers_the_correlation():
    """Logged delays made by the sampler itself: each run is a stop with a C3 and a C4 train every 10 min for an hour."""
    dep, lines = _trains()
    runs = 3000
    late = sample_lateness(np.random.default_rng(3), runs, dep, lines, np.full(len(dep), 0.1), np.full(len(dep), 360.0),
                           (0.15, 0.3, 2400.0))
    rows, trip_line = [], {}
    for i, (d, line) in enumerate(zip(dep, lines)):
        trip_line[f"{line}-{i}"] = (line, "0")
    for run in range(runs):
        for i, (d, line) in enumerate(zip(dep, lines)):
            rows.append({"trip_id": f"{line}-{i}", "stop_id": f"S{run}", "scheduled": d, "delay_s": round(late[run, i] / 60) * 60})
    network, line_share, tau, pairs = fit_late_correlation(rows, trip_line)
    assert network == pytest.approx(0.15, abs=0.04)
    assert line_share == pytest.approx(0.3, abs=0.07)
    assert 1500 < tau < 4000
    assert pairs > 10000


def test_fit_needs_enough_pairs():
    rows = [{"trip_id": "a", "stop_id": "S", "scheduled": T, "delay_s": 60}, {"trip_id": "b", "stop_id": "S", "scheduled": T + 60, "delay_s": 0}]
    assert fit_late_correlation(rows, {"a": ("C3", "0"), "b": ("C4", "0")}) is None


def test_simulate_with_correlated_lateness():
    legs = [{"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C4", "depart": T + 300,
             "departures": [(T + 300, T + 900), (T + 900, T + 1500)], "departure_lines": ["C4", "C3"],
             "earlier_departures": [(T - 300, T + 300)], "earlier_departure_lines": ["C4"]}]
    d = Distributions()
    d.late["cercanias"] = (0.2, 300.0)
    indep = simulate(legs, T, d, runs=4000, arrive_by=T + 900)
    d.late_corr["cercanias"] = (0.15, 0.35, 2400.0)
    corr = simulate(legs, T, d, runs=4000, arrive_by=T + 900)
    assert 0 < corr["on_time"] < 1 and corr["missed_last_listed"] < 0.05
    # the same marginals: the chance of the first listed train alone doesn't change, only how trains go together
    assert abs(corr["on_time"] - indep["on_time"]) < 0.1
    # legs without line lists (older callers) still work
    del legs[0]["departure_lines"], legs[0]["earlier_departure_lines"]
    assert simulate(legs, T, d, runs=200)["p50"] > 0


def test_a_lines_own_lateness_moves_the_cells_figure():
    d = Distributions()
    d.late["cercanias"] = (0.2, 300.0)
    d.cell_late[("cercanias", "weekday", 9)] = (0.3, 240.0)
    d.line_late[("cercanias", "C1")] = (0.4, 150.0)  # C1: more often on time, half as late as the pooled lines
    p, m = d.lateness("cercanias", T, "C1")
    assert p == pytest.approx(0.5) and m == pytest.approx(120.0)
    assert d.lateness("cercanias", T) == (0.3, 240.0) and d.lateness("cercanias", T, "C9") == (0.3, 240.0)
