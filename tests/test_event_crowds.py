import sqlite3
from datetime import datetime

import pytest

from madridsim import config
from madridsim.routing import event_crowds
from madridsim.routing.conditions import Conditions
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")

KICKOFF = datetime(2026, 11, 21, 21, 0).timestamp()
MATCH = {"source": "laliga", "name": "Real Madrid vs Celta", "venue": "bernabeu", "venue_name": "Estadio Santiago Bernabéu",
         "start_ts": KICKOFF, "end_ts": KICKOFF + 2 * 3600, "time_known": 1, "end_estimated": 1}
FAIR = {"source": "ifema", "name": "Look", "venue": "ifema", "venue_name": "IFEMA", "start_ts": datetime(2026, 11, 13).timestamp(),
        "end_ts": datetime(2026, 11, 16).timestamp(), "time_known": 0, "end_estimated": 0}


def _model():
    keys = ["GREGORIO MARANON", "NUEVOS MINISTERIOS", "SANTIAGO BERNABEU", "CUZCO", "PLAZA DE CASTILLA"]
    stops = {f"M:{k}|10": Stop(f"M:{k}|10", k.title(), 40.45, -3.69, "metro", "10", k) for k in keys}
    r = FreqRoute("m10", "metro", "10", "#00f", "#fff", "Plaza de Castilla", list(stops),
                  [FreqBand(6 * 3600, 26 * 3600, 300, [0, 90, 180, 300, 400])])
    by_stop = {s: [(0, i)] for i, s in enumerate(stops)}
    return Model("2026-11-21", "saturday", stops, [r], by_stop, {}, [])


def _it(a, b, depart):
    return {"legs": [{"type": "walk"}, {"type": "ride", "mode": "metro", "line": "10", "from_stop": f"M:{a}|10",
                                        "to_stop": f"M:{b}|10", "depart": depart, "arrive": depart + 300}, {"type": "walk"}]}


def test_rush_windows():
    (p1, a, b, at), (p2, c, d, at2) = event_crowds.windows(MATCH)
    assert (p1, a, b, at) == ("in", KICKOFF - 5400, KICKOFF + 900, KICKOFF)
    assert (p2, c, d) == ("out", KICKOFF + 7200 - 600, KICKOFF + 7200 + 3600)
    fair = event_crowds.windows(FAIR)
    assert len(fair) == 6 and fair[0][0] == "in" and datetime.fromtimestamp(fair[0][1]).hour == 9  # three days


def test_options_through_the_stadium_station_rank_lower_around_kickoff():
    m = _model()
    to = event_crowds.annotate(_it("NUEVOS MINISTERIOS", "SANTIAGO BERNABEU", KICKOFF - 1800), [MATCH], m)
    assert to["events"][0]["role"] == "main" and to["events"][0]["phase"] == "in" and to["context_penalty_min"] == 8
    past = event_crowds.annotate(_it("GREGORIO MARANON", "PLAZA DE CASTILLA", KICKOFF - 1800), [MATCH], m)
    assert past["events"][0]["role"] == "through" and past["context_penalty_min"] == 2
    after = event_crowds.annotate(_it("SANTIAGO BERNABEU", "PLAZA DE CASTILLA", KICKOFF + 2 * 3600 + 600), [MATCH], m)
    assert after["events"][0]["phase"] == "out" and after["context_penalty_min"] == 8
    morning = event_crowds.annotate(_it("NUEVOS MINISTERIOS", "SANTIAGO BERNABEU", KICKOFF - 8 * 3600), [MATCH], m)
    assert "events" not in morning and "context_penalty_min" not in morning
    notes = event_crowds.service_notes([to], [MATCH])
    assert notes[0]["kind"] == "event" and "Real Madrid vs Celta" in notes[0]["text"] and "21:00" in notes[0]["text"]


def test_load_reads_the_logger_table():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE events (source, external_id, name, url, venue, venue_name, lat, lon, start_ts, start_local, "
                 "time_known, end_ts, end_local, end_estimated, extra, first_seen, last_seen)")
    rows = [("laliga", "1", "Real Madrid vs Celta", None, "bernabeu", "SB", 0, 0, KICKOFF, "", 1, KICKOFF + 7200, "", 1, None, KICKOFF - 9e5, KICKOFF - 3600),
            ("laliga", "2", "Elsewhere", None, "other", "X", 0, 0, KICKOFF, "", 1, KICKOFF + 7200, "", 1, None, KICKOFF - 9e5, KICKOFF - 3600),
            ("laliga", "3", "Next week", None, "bernabeu", "SB", 0, 0, KICKOFF + 7 * 86400, "", 1, KICKOFF + 7 * 86400 + 7200, "", 1, None, KICKOFF - 9e5, KICKOFF - 3600)]
    conn.executemany("INSERT INTO events VALUES (%s)" % ",".join("?" * 17), rows)
    got = event_crowds.load(conn, KICKOFF - 3600)
    assert [e["name"] for e in got] == ["Real Madrid vs Celta"]
    assert event_crowds.load(None, KICKOFF) == []
    # planned a week ahead: the row was last seen today, which is fine
    assert [e["name"] for e in event_crowds.load(conn, KICKOFF - 3600, now=KICKOFF - 7 * 86400 + 3600)] == ["Real Madrid vs Celta"]


@needs_gtfs
def test_plan_to_the_bernabeu_before_kickoff():
    from madridsim.routing.planner import plan
    r = plan(40.4169, -3.7035, 40.4530, -3.6882, KICKOFF - 3600, runs=200, conditions=Conditions(events=[MATCH]))
    hit = [it for it in r["itineraries"] if it.get("events")]
    assert hit and any(n["kind"] == "event" for n in r["service_notes"])
    assert all(it["context_penalty_min"] >= 1 for it in hit)
