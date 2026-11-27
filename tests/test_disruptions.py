import sqlite3
from datetime import datetime

from madridsim.routing import disruptions as dz
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop

NOW = datetime(2026, 11, 2, 8, 30).timestamp()
STATIONS = ["Oporto", "Vista Alegre", "Pueblo Nuevo", "Ventas"]


def board(name, t, minutes, code=None, line="5", dest="Alameda de Osuna", plat="1"):
    return {"line": line, "station_code": code or name, "station_name": name, "platform": plat, "destination": dest,
            "next_min": minutes, "following_min": None, "issued_at": t, "polled_at": t, "expired": 0}


def base_for(names, hw=240.0):
    h = datetime.fromtimestamp(NOW).hour
    return {("5", n, "1", "wk", hh): hw for n in names for hh in (h - 1, h, h + 1)}


def readings(names, minutes, times):
    return [board(n, NOW - dt, minutes) for n in names for dt in times]


def test_a_line_with_long_waits_at_three_stations_for_two_checks_is_flagged():
    base = base_for(STATIONS)
    rows = readings(STATIONS[:3], 14, (0, 60, 120))
    got = dz.detect(rows, NOW, base)
    assert len(got) == 1 and got[0]["line"] == "5" and got[0]["destination"] == "Alameda de Osuna"
    assert got[0]["worst_wait_min"] == 14 and got[0]["usual_min"] == 4
    # two stations only: noise
    assert dz.detect(readings(STATIONS[:2], 14, (0, 60, 120)), NOW, base) == []
    # a normal wait (4 min every 4) is not a gap; nor is 9 min (threshold max(2 x 4, 4 + 4) = 8 min) for one check only
    assert dz.detect(readings(STATIONS, 4, (0, 60, 120)), NOW, base) == []
    assert dz.detect(readings(STATIONS[:3], 9, (0,)), NOW, base) == []


def test_stuck_countdown():
    hist = [board("Oporto", NOW - 300 + k * 60, 3) for k in range(6)]
    assert dz._stuck(hist)
    assert not dz._stuck([board("Oporto", NOW - 300 + k * 60, 5 - k) for k in range(6)])


def _model():
    names = ["Carabanchel", *STATIONS, "Alameda de Osuna"]
    stops = {f"M:{n.upper()}|5": Stop(f"M:{n.upper()}|5", n, 40.4, -3.7, "metro", "5", n.upper()) for n in names}
    r = FreqRoute("m5", "metro", "5", "#0f0", "#fff", "Alameda de Osuna", list(stops),
                  [FreqBand(6 * 3600, 25 * 3600, 240, [k * 120 for k in range(len(stops))])])
    return Model("2026-11-02", "weekday", stops, [r], {s: [(0, i)] for i, s in enumerate(stops)}, {}, [])


def _it(a, b, headsign="Alameda de Osuna"):
    return {"legs": [{"type": "ride", "mode": "metro", "line": "5", "headsign": headsign, "from": a, "to": b,
                      "from_stop": f"M:{a.upper()}|5", "to_stop": f"M:{b.upper()}|5"}]}


def test_plans_through_a_flagged_station_rank_lower():
    d = [{"line": "5", "destination": "Alameda de Osuna", "stations": ["Oporto", "Vista Alegre"], "worst_wait_min": 14.0,
          "usual_min": 4.0, "at": NOW}]
    m = _model()
    hit = dz.annotate(_it("Carabanchel", "Ventas"), d, m)
    assert hit["disruption"]["stations"] == ["Oporto", "Vista Alegre"] and hit["context_penalty_min"] == 12.0
    # boarding just after them: the gap reaches you too (UPSTREAM_STOPS)
    assert dz.annotate(_it("Pueblo Nuevo", "Ventas"), d, m)["disruption"]["stations"] == ["Oporto", "Vista Alegre"]
    assert "disruption" not in dz.annotate(_it("Carabanchel", "Oporto"), [{**d[0], "stations": ["Ventas"]}], m)  # downstream only
    assert "disruption" not in dz.annotate(_it("Carabanchel", "Ventas", "Casa de Campo"), d, m)  # other direction
    note = dz.service_notes([hit], d)[0]
    assert note["kind"] == "disruption" and "14 min" in note["text"] and "Line 5 towards Alameda de Osuna" in note["text"]


def test_backtest_judges_flags_against_logged_arrivals():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE metro_boards (poll_id, polled_at, issued_at, line, station_code, station_name, platform, "
                 "destination, next_min, following_min, expired)")
    conn.execute("CREATE TABLE metro_arrivals (line, station_code, station_name, platform, destination, arrived_at, headway_s)")
    for b in readings(STATIONS[:3], 14, (0, 60, 120)):
        conn.execute("INSERT INTO metro_boards VALUES (0,?,?,?,?,?,?,?,?,?,?)", (b["polled_at"], b["issued_at"], b["line"],
                     b["station_code"], b["station_name"], b["platform"], b["destination"], b["next_min"], None, 0))
    for n in STATIONS:  # a usual history: a train every 4 min for the past day
        for k in range(1, 300):
            conn.execute("INSERT INTO metro_arrivals VALUES ('5',?,?,'1','Alameda de Osuna',?,240)", (n, n, NOW - 3600 - k * 240))
    for n in STATIONS[:3]:  # ... and after the check, the next train 13 min later: confirmed
        conn.execute("INSERT INTO metro_arrivals VALUES ('5',?,?,'1','Alameda de Osuna',?,780)", (n, n, NOW + 780))
    r = dz.backtest(conn, NOW, NOW + 1, step_s=600, hours=(0, 24))
    assert r["flags"] == 1 and r["confirmed"] == 1 and r["false_alarm_rate"] == 0.0
    conn.execute("UPDATE metro_arrivals SET arrived_at = ? WHERE arrived_at = ?", (NOW + 60, NOW + 780))
    r = dz.backtest(conn, NOW, NOW + 1, step_s=600, hours=(0, 24))
    assert r["false_alarms"] == 1 and r["false_alarm_rate"] == 1.0


def test_only_plans_leaving_now():
    assert dz.load(sqlite3.connect(":memory:"), NOW + 3 * 3600, now=NOW) == []
