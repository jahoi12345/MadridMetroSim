"""Monte Carlo inputs calibrated per (day type, service hour) cell, shrunk towards the line's and the mode's
figures. Cercanías lateness cells are tested with the rest of the Renfe delays in test_delays.py."""

import math
import sqlite3
from datetime import date, datetime, time as clock, timedelta

import numpy as np
import pytest

from madridsim import config
from madridsim.analysis import headways
from madridsim.analysis.coverage import day_type
from madridsim.analysis.headways import flag_dropouts, line_silences
from madridsim.logger import store
from madridsim.routing import montecarlo
from madridsim.routing.montecarlo import CELLS, HOURS, Distributions, cell_of, gap_dispersion, shrink, simulate


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(store.SCHEMA)
    return c


@pytest.fixture(autouse=True)
def no_merged_flags(monkeypatch):
    # flag_merged compares neighbouring stations against the GTFS routes; these gaps are synthetic
    monkeypatch.setattr(headways, "flag_merged", lambda records: [{**r, "merged": False} for r in records])


def _last_day(kind: str) -> date:
    """The most recent day of a day type before today (within the 14 days from_db reads)."""
    return next(d for d in (date.today() - timedelta(days=i) for i in range(1, 14)) if day_type(d) == kind)


def _at(day: date, hour: int, minute: int = 0) -> float:
    return datetime.combine(day, clock(hour, minute)).timestamp()


def _log_gaps(conn, line, n, start, mean_gap, cv, platform="1"):
    """n gaps at one platform of alternating length mean_gap * (1 -/+ cv) (population CV exactly cv), their
    middles within 30 n seconds of `start`. Returns the cell estimate's (CV^2, degrees of freedom)."""
    gaps = [mean_gap * (1 + cv * (-1) ** i) for i in range(n)]
    for i, g in enumerate(gaps):
        conn.execute("INSERT INTO metro_arrivals VALUES (?, 'S', 'Station', ?, 'Dest', ?, ?)",
                     (line, platform, start + i * 30 + g / 2, g))
    return cv * cv * n / (n - 1), n - 1


# --- which cell a time belongs to ---

def test_cell_of_gives_day_type_and_service_hour():
    thursday, saturday = date(2026, 10, 22), date(2026, 10, 24)
    assert cell_of(None) is None
    assert cell_of(_at(thursday, 8, 30)) == ("weekday", 8)
    assert cell_of(_at(date(2026, 10, 23), 12, 0)) == ("weekday", 12)  # a Friday is a weekday here
    assert cell_of(_at(thursday, 15, 0)) == ("weekday", 15)  # every hour has a cell, not just four bands
    assert cell_of(_at(saturday, 21, 59)) == ("saturday", 21)
    assert cell_of(_at(date(2026, 11, 1), 9, 0)) == ("sunday", 9)


def test_cells_cover_the_whole_service_day():
    assert HOURS == list(range(4, 28))
    assert len(CELLS) == 3 * 24


def test_a_holiday_is_a_sunday(monkeypatch):
    monkeypatch.setattr(config, "HOLIDAYS", {"2026-10-22"})
    assert cell_of(_at(date(2026, 10, 22), 8, 30)) == ("sunday", 8)


def test_hours_after_midnight_belong_to_the_previous_service_day():
    friday, saturday, sunday = date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)
    assert cell_of(_at(friday, 23, 50)) == ("weekday", 23)
    assert cell_of(_at(saturday, 0, 30)) == ("weekday", 24)  # Friday night, not Saturday
    assert cell_of(_at(sunday, 1, 59)) == ("saturday", 25)
    assert cell_of(_at(sunday + timedelta(days=1), 0, 30)) == ("sunday", 24)  # Sunday night, a Monday date
    assert cell_of(_at(saturday, 3, 59)) == ("weekday", 27)
    assert cell_of(_at(saturday, 4, 0)) == ("saturday", 4)  # the service day starts at 04:00


def test_the_repeated_hour_when_the_clocks_go_back_stays_in_one_cell():
    # 2026-10-25 03:00 CEST became 02:00 CET: 02:30 happened twice, both hour 26 of Saturday's service.
    first = datetime(2026, 10, 25, 0, 30).timestamp() + 2 * 3600  # 02:30 CEST
    if datetime.fromtimestamp(first).hour != 2:
        pytest.skip("needs the Europe/Madrid time zone")
    assert cell_of(first) == cell_of(first + 3600) == ("saturday", 26)


# --- shrinkage and the dispersion estimate ---

def test_shrink_weighs_a_figure_by_its_samples():
    assert shrink(1.0, 0, 0.0) == 0.0  # no data: the parent
    assert shrink(1.0, 50, 0.0) == 0.5  # PRIOR_N samples: half way
    assert shrink(1.0, 450, 0.0) == pytest.approx(0.9)
    assert shrink(1.0, 10, 0.0, k=10) == 0.5


def test_dispersion_is_relative_to_each_groups_own_mean():
    # Two perfectly regular platforms, one every 3 min, one every 10: no irregularity, though pooled CV is large.
    assert gap_dispersion([[180.0] * 20, [600.0] * 20]) == (0.0, 38)
    ss, dof = gap_dispersion([[100.0, 300.0], [500.0]])  # a group of one gap carries nothing
    assert (ss / dof, dof) == (pytest.approx(0.5), 1)


# --- Metro gaps: cell, then line, then mode, then default, all shrunk ---

def test_cv_shrinks_from_the_cell_to_the_line_to_the_mode(conn):
    weekday, saturday = _last_day("weekday"), _last_day("saturday")
    am = _log_gaps(conn, "1", 100, _at(weekday, 8, 0), 240, 0.2)  # 100 gaps, middles 08:01-08:52
    noon = _log_gaps(conn, "1", 100, _at(weekday, 12, 0), 300, 0.4)
    few = _log_gaps(conn, "1", 10, _at(saturday, 21, 0), 400, 0.9)
    d = Distributions.from_db(conn)
    k, prior = 50, Distributions().gap_cv["metro"] ** 2
    cv2_line = (am[0] * am[1] + noon[0] * noon[1] + few[0] * few[1]) / (am[1] + noon[1] + few[1])
    dof_line = am[1] + noon[1] + few[1]
    mode = shrink(cv2_line, dof_line, prior, k)
    assert d.gap_cv["metro"] == pytest.approx(math.sqrt(mode))
    line = shrink(cv2_line, dof_line, mode, k)
    assert d.line_gap_cv == {("metro", "1"): pytest.approx(math.sqrt(line))}
    assert d.cv("metro", "1", _at(weekday, 8, 45)) == pytest.approx(math.sqrt(shrink(am[0], am[1], line, k)))
    assert d.cv("metro", "1", _at(weekday, 12, 40)) == pytest.approx(math.sqrt(shrink(noon[0], noon[1], line, k)))
    sat = d.cv("metro", "1", _at(saturday, 21, 2))  # 9 dof: mostly the line's figure, a little of its own
    assert sat == pytest.approx(math.sqrt(shrink(few[0], few[1], line, k)))
    assert math.sqrt(line) < sat < 0.9
    assert d.cv("metro", "1", _at(weekday, 15, 0)) == pytest.approx(math.sqrt(line))  # an hour never logged
    assert d.cv("metro", "1") == pytest.approx(math.sqrt(line))  # no time
    assert d.cv("metro", "3") == d.gap_cv["metro"]  # a line never logged: the mode's figure
    assert d.cv("emt", "27", _at(weekday, 8, 45)) == Distributions().gap_cv["emt"]  # no EMT data: the default
    assert d.cv("tram", "T1") == 0.4  # not even a mode default


def test_more_gaps_move_a_cell_smoothly_from_its_line_towards_its_own_figure(conn):
    weekday = _last_day("weekday")
    _log_gaps(conn, "1", 400, _at(weekday, 12, 0), 300, 0.1, platform="2")  # the line's bulk: regular, at noon
    seen = []
    for n in (5, 20, 60, 120):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.executescript(store.SCHEMA)
        c.executemany("INSERT INTO metro_arrivals VALUES (?,?,?,?,?,?,?)", conn.execute("SELECT * FROM metro_arrivals"))
        _log_gaps(c, "1", n, _at(weekday, 8, 0), 240, 0.6)
        seen.append(Distributions.from_db(c).cv("metro", "1", _at(weekday, 8, 1)))
    assert seen == sorted(seen) and seen[0] < 0.25 < seen[-1] < 0.6  # no jump at a sample threshold


def test_min_samples_sets_the_shrinkage(conn):
    weekday = _last_day("weekday")
    _log_gaps(conn, "1", 100, _at(weekday, 12, 0), 300, 0.1, platform="2")
    _log_gaps(conn, "1", 21, _at(weekday, 8, 0), 240, 0.6)
    loose = Distributions.from_db(conn, min_samples=1).cv("metro", "1", _at(weekday, 8, 5))
    tight = Distributions.from_db(conn, min_samples=500).cv("metro", "1", _at(weekday, 8, 5))
    assert loose == pytest.approx(0.6 * math.sqrt(21 / 20), rel=0.05) and tight < 0.4


def test_a_gap_after_midnight_is_calibrated_in_the_previous_days_cell(conn):
    saturday = _last_day("saturday")
    friday = saturday - timedelta(days=1)
    _log_gaps(conn, "1", 60, _at(saturday, 0, 10), 600, 0.5)  # Friday night, logged on a Saturday date
    d = Distributions.from_db(conn)
    assert {key[2:] for key in d.cell_gap_cv} == {(day_type(friday), 24)}


def test_notes_say_what_was_measured(conn):
    weekday = _last_day("weekday")
    _log_gaps(conn, "1", 60, _at(weekday, 8, 0), 240, 0.2)
    _log_gaps(conn, "2", 10, _at(weekday, 8, 0), 240, 0.2)
    note = Distributions.from_db(conn).notes[0]
    assert "Metro irregularity measured on 68 gaps over 2 lines" in note
    assert "1 line/day type/hour cells with 50+ gaps of their own" in note


def test_no_measurement_leaves_the_defaults_and_says_so(conn):
    d = Distributions.from_db(conn)
    assert d.cell_gap_cv == {} and d.line_gap_cv == {} and d.gap_cv == Distributions().gap_cv
    assert d.notes == ["Reliability uses default variability assumptions (not enough logged data yet)"]


def test_live_line_names_are_mapped_to_the_gtfs_line(conn):
    _log_gaps(conn, "0", 60, _at(_last_day("weekday"), 8, 0), 240, 0.2)  # the Ramal is "0" on the platform boards
    assert {key[:2] for key in Distributions.from_db(conn).cell_gap_cv} == {("metro", "R")}


def test_from_db_reads_no_gap_at_or_after_until_ts(conn):
    weekday = _last_day("weekday")
    _log_gaps(conn, "1", 60, _at(weekday, 8, 0), 240, 0.2)
    _log_gaps(conn, "2", 60, _at(weekday, 12, 0), 240, 0.2)
    d = Distributions.from_db(conn, until_ts=_at(weekday, 11, 0))
    assert set(d.line_gap_cv) == {("metro", "1")}


# --- feed dropouts ---

def _boards(conn, line, times, n_boards=12):
    for t in times:
        conn.execute("INSERT INTO metro_boards (poll_id, polled_at, line, station_code, station_name, platform) "
                     "VALUES (0, ?, ?, 'S', 'Station', '1')", (t, line))
    conn.executemany("INSERT INTO metro_latest (line, station_code, platform, station_name, polled_at) VALUES (?,?,'1','S',0)",
                     [(line, f"S{i}") for i in range(n_boards)])


def test_a_gap_across_a_line_dropping_out_of_the_feed_is_flagged(conn):
    _boards(conn, "7", [i * 30.0 for i in range(40)] + [2000 + i * 30.0 for i in range(40)])  # silent 1170..2000
    _boards(conn, "0", [0.0, 2000.0], n_boards=2)  # too few boards to tell a dropout from a quiet line
    silences = line_silences(conn, 0)
    assert silences == {"7": [(1170.0, 2000.0)]}
    recs = [{"line": "7", "arrived_at": 2100.0, "headway_s": 1500.0},  # spans the silence
            {"line": "7", "arrived_at": 1100.0, "headway_s": 300.0},  # before it
            {"line": "7", "arrived_at": 1200.0, "headway_s": 200.0},  # reaches into it
            {"line": "1", "arrived_at": 2100.0, "headway_s": 1500.0},  # another line
            {"line": "7", "arrived_at": 900.0, "headway_s": None}]
    assert [r["dropout"] for r in flag_dropouts(recs, silences)] == [True, False, True, False, False]
    assert len(headways.clean_gaps(recs)) == 2


# --- ride-time spread ---

def _rides(mode, line, n_runs, sigma, start, lengths=(300, 600, 1200, 2400), seed=1):
    rng = np.random.default_rng(seed)
    out = []
    for run in range(n_runs):
        for L in lengths:
            r = rng.normal(0, sigma)
            out.append({"mode": mode, "line": line, "start": start + run, "planned_s": L, "actual_s": L * math.exp(r),
                        "log_ratio": r, "run": (line, run)})
    return out


def test_fit_rides_measures_the_spread_per_line_and_cell():
    day = _last_day("weekday")
    d = Distributions()
    samples = _rides("metro", "1", 2000, 0.10, _at(day, 8, 0)) + _rides("metro", "2", 2000, 0.20, _at(day, 12, 0), seed=2)
    assert d.fit_rides("metro", samples)
    assert d.ride_sigma("metro", None, None, 600) == pytest.approx(math.sqrt(0.5 * 0.01 + 0.5 * 0.04), rel=0.05)
    assert d.ride_sigma("metro", "1", None, 600) == pytest.approx(0.10, rel=0.05)
    assert d.ride_sigma("metro", "2", _at(day, 12, 30), 600) == pytest.approx(0.20, rel=0.05)
    assert d.ride_sigma("metro", "3", None, 600) == pytest.approx(d.ride_sd["metro"])  # unmeasured line: the mode
    assert d.ride_sigma("emt", "27", None, 600) == Distributions().ride_sd["emt"]  # unmeasured mode: the default


def test_ride_spread_falls_with_the_rides_length():
    d = Distributions(ride_curve={"metro": (0.0, 6.0)})  # variance 6 / seconds
    assert d.ride_sigma("metro", "1", None, 600) == pytest.approx(0.1)
    assert d.ride_sigma("metro", "1", None, 2400) == pytest.approx(0.05)
    assert d.ride_sigma("metro", "1", None, 60) == d.ride_sigma("metro", "1", None, 240)  # clamped to what was measured
    assert d.ride_sigma("metro", "1") == Distributions().ride_sd["metro"]  # no length: ride_sd


def test_fit_rides_removes_the_timing_noise(monkeypatch):
    # EMT arrivals are timed to ~44 s; rides with that noise at both ends and no real spread fit near zero.
    rng = np.random.default_rng(3)
    samples = []
    for run in range(3000):
        L = rng.choice([300, 600, 1200])
        actual = L + rng.normal(0, 44) - rng.normal(0, 44)
        samples.append({"mode": "emt", "line": "27", "start": 0.0, "planned_s": L, "actual_s": actual,
                        "log_ratio": math.log(actual / L), "run": run})
    d = Distributions()
    assert d.fit_rides("emt", samples)
    assert d.ride_sigma("emt", "27", None, 600) < 0.05  # what is left is mostly the prior's pull
    monkeypatch.setattr(montecarlo, "TIMING_NOISE_S", {})
    raw = Distributions()
    raw.fit_rides("emt", samples)
    assert raw.ride_sigma("emt", "27", None, 600) > 0.09  # left in, the noise alone looks like ~0.1


def test_too_few_runs_keep_the_default():
    d = Distributions()
    assert not d.fit_rides("metro", _rides("metro", "1", 20, 0.3, 0.0))
    assert d.ride_sd == Distributions().ride_sd


def test_simulate_takes_a_rides_spread_from_its_line():
    d = Distributions(gap_cv={"metro": 0.01}, line_ride_scale={("metro", "1"): 0.0}, ride_sd={"metro": 0.2})

    def spread(line):
        leg = {"type": "ride", "kind": "frequency", "mode": "metro", "line": line, "headway": 1, "ride_seconds": 1200}
        s = simulate([leg], 0.0, d, runs=4000)
        return s["p90"] - s["p10"]

    assert spread("1") < 0.1 and spread("2") > 5


# --- simulate picks the cell from the leg's own time ---

def test_simulate_takes_a_rides_irregularity_from_its_own_cell():
    d = Distributions(ride_sd={"metro": 0.0}, line_gap_cv={("metro", "1"): 0.8},
                      cell_gap_cv={("metro", "1", "weekday", 8): 0.05})
    day = _last_day("weekday")

    def mean_wait(**times):
        leg = {"type": "ride", "kind": "frequency", "mode": "metro", "line": "1", "headway": 600, "ride_seconds": 0, **times}
        return simulate([leg], _at(day, 8, 0), d, runs=20000)["mean"] * 60

    assert mean_wait(ready=_at(day, 8, 30)) == pytest.approx(300 * (1 + 0.05 ** 2), abs=10)  # about H/2
    assert mean_wait(ready=_at(day, 15, 0)) == pytest.approx(300 * (1 + 0.8 ** 2), abs=25)  # the pooled figure
    assert mean_wait() == pytest.approx(300 * (1 + 0.8 ** 2), abs=25)  # a leg without times
    assert mean_wait(depart=_at(day, 8, 30)) == pytest.approx(300, abs=10)  # no `ready`: the boarding time
