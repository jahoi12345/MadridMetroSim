import argparse

import pytest

from madridsim import config
from madridsim.gtfs import emt_sample as es

# Stops on a line of latitude, 0.001 deg (~111 m) apart per unit: stop "s5" is ~555 m east of "s0".
LON0 = -3.70


def _gtfs(tmp_path, patterns, monkeypatch):
    """patterns: [(route_id, direction, [stop ids], headway_min)], one trip each -> tmp_path/emt as the GTFS dir."""
    emt = tmp_path / "emt"
    emt.mkdir()
    stops = sorted({s for _, _, ids, _ in patterns for s in ids})
    (emt / "stops.txt").write_text("stop_id,stop_name,stop_lat,stop_lon\n" + "".join(
        f"{s},Stop {s},40.40,{LON0 + 0.001 * (int(s[1:]) if s[1:].isdigit() else 0)}\n" for s in stops))
    (emt / "trips.txt").write_text("route_id,service_id,trip_id,trip_headsign,direction_id\n" + "".join(
        f"{r},LA,t{i},End,{d}\n" for i, (r, d, _, _) in enumerate(patterns)))
    (emt / "frequencies.txt").write_text("trip_id,start_time,end_time,headway_secs\n" + "".join(
        f"t{i},7:00:00,22:00:00,{round(h * 60)}\n" for i, (_, _, _, h) in enumerate(patterns)))
    (emt / "stop_times.txt").write_text("trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
        f"t{i},07:00:00,07:00:00,{s},{k}\n" for i, (_, _, ids, _) in enumerate(patterns) for k, s in enumerate(ids, 1)))
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path)


def test_greedy_takes_the_stop_with_most_new_line_directions_then_what_is_left(tmp_path, monkeypatch):
    _gtfs(tmp_path, [("A", "0", ["s1", "s2"], 10), ("B", "0", ["s1", "s3"], 10), ("C", "0", ["s2", "s3"], 10),
                     ("D", "0", ["s3", "s4"], 10), ("E", "0", ["s3", "s5"], 10)], monkeypatch)
    picks = es.pick_stops(es.load_feed(skip_ends=0))
    assert [(p.stop_id, p.new) for p in picks] == [("s3", 4), ("s1", 1)]  # s3: B, C, D, E; then A
    assert [(p.directions, p.lines) for p in picks] == [(4, 4), (5, 5)]


def test_both_directions_of_a_line_need_a_stop_each(tmp_path, monkeypatch):
    _gtfs(tmp_path, [("A", "0", ["s1", "s2"], 10), ("A", "1", ["s3", "s4"], 10)], monkeypatch)
    picks = es.pick_stops(es.load_feed(skip_ends=0))
    assert len(picks) == 2 and [(p.directions, p.lines) for p in picks] == [(1, 1), (2, 1)]


def test_a_stop_serving_a_line_only_at_its_ends_does_not_measure_it(tmp_path, monkeypatch):
    # Terminus T starts three lines (a hub); the road stop M is a middle stop of all of them.
    _gtfs(tmp_path, [(r, "0", ["T", "a", "b", "M", "c", "d", "e"], 10) for r in "XYZ"], monkeypatch)
    feed = es.load_feed(skip_ends=2)
    (pick,) = es.pick_stops(feed)
    assert pick.stop_id in {"b", "M", "c"} and pick.new == 3  # never T, nor the other end stops
    assert es.measured(feed, ["T"]) == (0, 0)
    assert es.load_feed(skip_ends=0).where[("X", "0")] >= {"T", "M"}


def test_lines_with_long_gaps_are_not_targets(tmp_path, monkeypatch):
    _gtfs(tmp_path, [("A", "0", ["s1", "s2"], 12), ("S", "0", ["s3", "s4"], 60)], monkeypatch)
    feed = es.load_feed(skip_ends=0)
    assert es.targets(feed) == {("A", "0")}
    assert [p.stop_id for p in es.pick_stops(feed)] in (["s1"], ["s2"])
    assert es.targets(feed, max_headway=90) == {("A", "0"), ("S", "0")}


def test_ties_go_to_the_stop_farthest_from_those_already_picked(tmp_path, monkeypatch):
    # s1 serves lines A, B; s2 (a block away) and s9 (far east) each serve one more line.
    _gtfs(tmp_path, [("A", "0", ["s1"], 10), ("B", "0", ["s1"], 10), ("C", "0", ["s2"], 10), ("D", "0", ["s9"], 10)],
          monkeypatch)
    picks = es.pick_stops(es.load_feed(skip_ends=0))
    assert [p.stop_id for p in picks] == ["s1", "s9", "s2"]


def test_n_limits_the_sample_and_is_a_prefix_of_the_full_order(tmp_path, monkeypatch):
    _gtfs(tmp_path, [("A", "0", ["s1", "s2"], 10), ("B", "0", ["s1", "s3"], 10), ("C", "0", ["s4", "s5"], 10)], monkeypatch)
    feed = es.load_feed(skip_ends=0)
    full = es.pick_stops(feed)
    assert [p.stop_id for p in es.pick_stops(feed, 1)] == [full[0].stop_id] == ["s1"]


def test_busiest_stops_can_measure_less_than_the_greedy_pick(tmp_path, monkeypatch):
    # s1 and s2 both serve A, B, C (the busiest stops); s3 and s4 serve D and E, which only they reach.
    _gtfs(tmp_path, [(r, "0", ["s1", "s2"], 10) for r in "ABC"] + [("D", "0", ["s3"], 10), ("E", "0", ["s4"], 10)],
          monkeypatch)
    feed = es.load_feed(skip_ends=0)
    assert es.measured(feed, es.busiest(feed, 2)) == (3, 3)
    assert es.measured(feed, [p.stop_id for p in es.pick_stops(feed, 3)]) == (5, 5)


def test_budget_sets_how_many_stops_fit():
    assert es.stops_for_budget(18000, 3) == 37  # 18,000 / day = 12.5 / min, 3 min per stop
    assert es.stops_for_budget(18000, 1) == 12
    load = es.request_load(37, 3)
    assert round(load["per_min"], 2) == 12.33 and round(load["per_day"]) == 17760


def test_a_long_list_stretches_the_round_past_the_interval():
    assert es.cycle_s(20, 60) == pytest.approx(54 + 20 * es.REQUEST_S)  # today's sample: about 76 s per round, as logged
    assert es.cycle_s(5, 180) == 180


def test_pick_stops_command_prints_stops_and_the_budget(tmp_path, monkeypatch, capsys):
    from madridsim.cli import cmd_emt_pick_stops

    _gtfs(tmp_path, [("A", "0", ["s1", "s2"], 10), ("B", "0", ["s1", "s3"], 10), ("C", "0", ["s2", "s3"], 10)], monkeypatch)
    cmd_emt_pick_stops(argparse.Namespace(budget=2880, every=1, n=None, max_headway=30, skip_ends=0))
    out = capsys.readouterr().out
    assert "\n2 stops, each polled every 1 min\n" in out
    assert "measures 3 of 3 line directions, 3 of 3 lines" in out
    assert "requests: 2.0/min, 2,880/day (100% of the 2,880/day budget)" in out
    assert "EMT_INTERVAL=60\n" in out and out.rstrip().rsplit("EMT_STOPS=", 1)[1].count(",") == 1
