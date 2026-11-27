from madridsim.analysis.bus_gaps import (ROWS_SQL, Visit, bus_gaps, classify, find_visits, next_polls, stored_arrivals,
                                       stored_bus_gaps)
from madridsim.logger import store

POLLS = [i * 3.7 for i in range(2000)]  # an unbroken log: a successful poll somewhere every 3.7 s


def _visit(**kw):
    base = dict(stop_id="S1", line="27", destination="PLAZA CASTILLA", bus_id="1", last_seen=100.0, last_estimate=60)
    return Visit(**{**base, **kw})


def _arr(t, stop="S1", line="27", dest="D"):
    return {"stop_id": stop, "line": line, "destination": dest, "bus_id": "b", "arrived_at": t}


def test_find_visits_keeps_the_last_sighting():
    rows = [("S1", "27", "D", "1", 100.0, 300), ("S1", "27", "D", "1", 174.0, 200), ("S1", "27", "D", "1", 250.0, 120)]
    assert find_visits(rows) == [Visit("S1", "27", "D", "1", 250.0, 120)]


def test_a_long_silence_starts_a_new_visit():
    rows = [("S1", "27", "D", "1", 100.0, 30), ("S1", "27", "D", "1", 1301.0, 200)]
    assert [(v.last_seen, v.last_estimate) for v in find_visits(rows)] == [(100.0, 30), (1301.0, 200)]
    rows[1] = ("S1", "27", "D", "1", 1300.0, 200)  # exactly the split: still one visit
    assert len(find_visits(rows)) == 1


def test_find_visits_skips_rows_without_a_bus_or_an_estimate():
    rows = [("S1", "27", "D", None, 100.0, 30), ("S1", "27", "D", "1", 110.0, None), ("S1", "27", "D", "2", 120.0, 30)]
    assert find_visits(rows) == [Visit("S1", "27", "D", "2", 120.0, 30)]


def test_visit_ending_close_to_the_stop_is_an_arrival_timed_from_its_last_estimate():
    arrivals, untimed = classify([_visit()], POLLS, {}, now=1000.0)
    assert [a["arrived_at"] for a in arrivals] == [160.0] and untimed == []


def test_arrival_time_is_capped_at_one_polling_round():
    assert classify([_visit(last_estimate=120)], POLLS, {}, now=1000.0)[0][0]["arrived_at"] == 190.0


def test_visit_ending_with_more_than_120_s_to_go_is_remembered_not_counted():
    arrivals, untimed = classify([_visit(last_estimate=300)], POLLS, {}, now=1000.0)
    assert arrivals == []
    assert untimed == [{"stop_id": "S1", "line": "27", "destination": "PLAZA CASTILLA", "projected_at": 400.0}]


def test_still_approaching_counts_as_neither():
    assert classify([_visit(last_seen=950.0)], POLLS, {}, now=1000.0) == ([], [])


def test_last_bus_of_the_night_is_confirmed_although_the_stop_returned_no_buses_afterwards():
    # No emt row exists after the visit (the stop's next polls were empty); the global poll log carries on.
    assert len(classify([_visit()], POLLS, {}, now=1000.0)[0]) == 1


def test_polling_outage_after_the_last_sighting_means_no_arrival():
    holey = [p for p in POLLS if not 130 < p < 200]
    assert classify([_visit()], holey, {}, now=1000.0) == ([], [])
    assert classify([_visit(last_estimate=300)], holey, {}, now=1000.0) == ([], [])


def test_a_failed_poll_blocks_only_its_own_stop():
    assert classify([_visit()], POLLS, {"S1": [150.0]}, now=1000.0) == ([], [])
    assert len(classify([_visit()], POLLS, {"S2": [150.0]}, now=1000.0)[0]) == 1


def test_gap_is_the_time_between_consecutive_arrivals_of_one_line_towards_one_destination_at_one_stop():
    arrivals = [_arr(100), _arr(700), _arr(400, dest="OTHER"), _arr(1300)]
    gaps, dropped = bus_gaps(arrivals, [], POLLS, {})
    assert [(g["arrived_at"], g["gap_s"]) for g in gaps] == [(700, 600), (1300, 600)]
    assert {k: gaps[0][k] for k in ("stop_id", "line", "destination")} == {"stop_id": "S1", "line": "27", "destination": "D"}
    assert dropped == {"not_positive": 0, "too_long": 0, "outage": 0, "untimed_bus": 0}


def test_gap_over_an_hour_is_dropped():
    gaps, dropped = bus_gaps([_arr(100), _arr(3701)], [], POLLS, {})
    assert gaps == [] and dropped["too_long"] == 1


def test_gap_across_a_polling_outage_is_dropped():
    holey = [p for p in POLLS if not 300 < p < 370]
    gaps, dropped = bus_gaps([_arr(100), _arr(700)], [], holey, {})
    assert gaps == [] and dropped["outage"] == 1
    gaps, dropped = bus_gaps([_arr(100), _arr(700)], [], POLLS, {"S1": [500.0]})  # a failed poll of this stop
    assert gaps == [] and dropped["outage"] == 1


def test_gap_that_may_hide_an_untimed_bus_is_dropped():
    def untimed(at, stop="S1"):
        return [{"stop_id": stop, "line": "27", "destination": "D", "projected_at": at}]
    gaps, dropped = bus_gaps([_arr(100), _arr(700)], untimed(400.0), POLLS, {})
    assert gaps == [] and dropped["untimed_bus"] == 1
    assert len(bus_gaps([_arr(100), _arr(700)], untimed(400.0, stop="S2"), POLLS, {})[0]) == 1  # another stop's bus
    assert len(bus_gaps([_arr(100), _arr(700)], untimed(800.0), POLLS, {})[0]) == 1  # outside the gap


def test_simultaneous_arrivals_are_not_a_gap():
    gaps, dropped = bus_gaps([_arr(100), _arr(100)], [], POLLS, {})
    assert gaps == [] and dropped["not_positive"] == 1


def _log(tmp_path, t0=10_000.0):
    """40 minutes of successful emt polls every 3.7 s, and three line-27 buses at S1 whose last sightings
    (estimate 0) are 600 s apart."""
    conn = store.connect(tmp_path / "t.sqlite")
    for i in range(650):
        store.record_poll(conn, "emt", t0 + i * 3.7, True, 200, 3)
    rows = []
    for k, bus in enumerate(("1", "2", "3")):
        last = t0 + 300 + 600 * k
        rows += [(0, last - 74, "S1", "27", "PLAZA CASTILLA", bus, 74, 300, None, None),
                 (0, last, "S1", "27", "PLAZA CASTILLA", bus, 0, 0, None, None)]
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return conn, t0


def test_stored_bus_gaps_reads_the_logger_tables(tmp_path):
    conn, t0 = _log(tmp_path)
    gaps, dropped = stored_bus_gaps(conn, 0, now=t0 + 5000)
    assert [g["gap_s"] for g in gaps] == [600.0, 600.0]
    assert [g["arrived_at"] for g in gaps] == [t0 + 900, t0 + 1500]
    assert set(dropped.values()) == {0}


def test_the_bus_rows_query_searches_the_time_index_so_a_short_window_stays_cheap(tmp_path):
    # Without the hint SQLite walks the whole (stop, line, time) index to serve the ORDER BY, whatever the window.
    conn = store.connect(tmp_path / "t.sqlite")
    plan = " ".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + ROWS_SQL, (0.0, 1e12)))
    assert "emt_arrivals_time" in plan


def test_stored_bus_gaps_drops_a_gap_over_a_failed_poll_of_that_stop(tmp_path):
    conn, t0 = _log(tmp_path)
    store.record_poll(conn, "emt", t0 + 1200, False, 503, error="stop S1: HTTPStatusError('Server error 503')")
    conn.commit()
    gaps, dropped = stored_bus_gaps(conn, 0, now=t0 + 5000)
    assert [g["gap_s"] for g in gaps] == [600.0] and dropped["outage"] == 1


# --- polling rounds of ~3 min (since 2026-10-23) ---

def test_next_polls_gives_each_visit_the_time_to_its_stops_next_poll():
    stop_polls = {"S1": [0.0, 190.0, 380.0, 570.0, 2000.0]}
    v1, v2 = _visit(last_seen=190.0), _visit(last_seen=570.0)
    rounds = next_polls(stop_polls, [v1, v2])
    assert rounds == {v1: 190.0}  # 570 -> 2000 is far beyond the median round: the stop was polled empty


def test_a_bus_last_seen_within_its_round_is_an_arrival():
    # Polled every 190 s, a bus seen 200 s out is gone by the next poll: it arrived, not vanished.
    v = _visit(last_estimate=200)
    arrivals, untimed = classify([v], POLLS, {}, now=2000.0, rounds={v: 190.0})
    assert [a["arrived_at"] for a in arrivals] == [100.0 + 190.0] and untimed == []  # capped at the round
    assert classify([v], POLLS, {}, now=2000.0)[0] == []  # the fixed 120 s rule calls it untimed
    far = _visit(last_estimate=600)
    assert classify([far], POLLS, {}, now=2000.0, rounds={far: 190.0})[0] == []  # 10 min out: left the list


def _round_log(tmp_path, t0=10_000.0, round_s=190.0, n_bus=6, headway=600.0):
    """EMT polling every 3.7 s (any stop) for 2 h; stop S1 polled every `round_s`, with line 27 buses arriving
    every `headway`, each sighted at every S1 poll in the 15 min before it arrives."""
    conn = store.connect(tmp_path / "t.sqlite")
    for i in range(int(7200 / 3.7)):
        store.record_poll(conn, "emt", t0 + i * 3.7, True, 200, 3)
    rows = []
    polls = [t0 + k * round_s for k in range(int(7200 / round_s))]
    for b in range(n_bus):
        arrive = t0 + 900 + b * headway
        for p in polls:
            if arrive - 900 <= p < arrive:
                rows.append((0, p, "S1", "27", "PLAZA CASTILLA", str(b), int(arrive - p), 500, None, None))
    for p in polls:  # another line keeps the stop's poll times visible
        rows.append((0, p, "S1", "5", "SOL", "x", 900, 3000, None, None))
    conn.executemany("INSERT INTO emt_arrivals (poll_id, polled_at, stop_id, line, destination, bus_id, estimate_s,"
                     " distance_m, lat, lon) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return conn, t0


def test_stored_bus_gaps_with_3_minute_rounds_recovers_every_gap(tmp_path):
    conn, t0 = _round_log(tmp_path)
    gaps, dropped = stored_bus_gaps(conn, 0, now=t0 + 7200)
    mine = [g for g in gaps if g["line"] == "27"]
    assert len(mine) == 5 and dropped["untimed_bus"] == 0
    assert all(abs(g["gap_s"] - 600) <= 190 for g in mine)  # each arrival is good to within one round


def test_stored_arrivals_reads_nothing_at_or_after_now(tmp_path):
    conn, t0 = _round_log(tmp_path)
    arrivals, *_ = stored_arrivals(conn, 0, now=t0 + 2500)
    assert {a["bus_id"] for a in arrivals if a["line"] == "27"} <= {"0", "1", "2"}
