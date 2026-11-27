"""Carriage checks on the platform (api/carriage_checks.py): storing them, what they do to the advice now
(routing/carriage_advice.py), where to check next, and how a rebuild uses them (scripts/build_carriage_hints.py)."""

import importlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from madridsim.api import carriage_checks as cc
from madridsim.routing import carriage, carriage_advice

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
B = importlib.import_module("build_carriage_hints")
sys.path.insert(0, str(ROOT / "tests"))
from test_carriage import synthetic_station  # noqa: E402

needs_table = pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")

# A real hint (Acacias, line 5 from Puerta de Toledo, for the Pº Esperanza exit: car 1 of 6, front).
STATION, LINE, DIR, TARGET = "ACACIAS", "5", "5/1", "exit:Pº Esperanza"
LEGS = [{"type": "ride", "mode": "metro", "line": "5", "from_stop": "M:PUERTA DE TOLEDO|5", "to_stop": "M:ACACIAS|5",
         "to": "Acacias"}, {"type": "walk", "via": "Pº Esperanza"}]


@pytest.fixture(autouse=True)
def checks_db(tmp_path, monkeypatch):
    path = tmp_path / "carriage_checks.sqlite"
    monkeypatch.setenv("MADRIDSIM_CARRIAGE_CHECKS", str(path))
    return path


def check(verdict, car=None, reported=None, zone="front", at=1.0):
    return {"verdict": verdict, "car": car, "zone": zone, "reported_car": reported, "cars": 6, "at": at}


ROW = {"car": 2, "cars": 6, "zone": "front"}


# ---------- judging ----------

def test_zone_of_car():
    assert [cc.zone_of_car(n, 6) for n in range(1, 7)] == ["front", "front", "middle", "middle", "rear", "rear"]
    assert [cc.zone_of_car(n, 4) for n in range(1, 5)] == ["front", "middle", "middle", "rear"]
    assert [cc.zone_of_car(n, 3) for n in range(1, 4)] == ["front", "middle", "rear"]


def test_right_confirms_and_wrong_holds_the_car_back():
    assert cc.judge(ROW, []) is None
    assert cc.judge(ROW, [check("right", car=2)])["status"] == "confirmed"
    assert cc.judge(ROW, [check("car", reported=2)])["status"] == "confirmed"
    # Wrong as often as right: the car is held back, the zone stays.
    j = cc.judge(ROW, [check("right", car=2), check("wrong", car=2, at=2.0)])
    assert j["status"] == "zone" and j["right"] == 1 and j["wrong"] == 1 and j["last_at"] == 2.0
    assert cc.judge(ROW, [check("right", car=2), check("right", car=2), check("wrong", car=2)])["status"] == "confirmed"
    # At car 1: same zone (front), so the zone stays; at car 5: the zone was wrong too, no advice.
    assert cc.judge(ROW, [check("car", reported=1)])["status"] == "zone"
    j = cc.judge(ROW, [check("car", reported=5)])
    assert j["status"] == "none" and j["reported_car"] == 5


def test_zone_only_hints():
    row = {"car": None, "cars": 3, "zone": "middle"}
    assert cc.judge(row, [check("right", zone="middle")])["status"] == "confirmed"
    assert cc.judge(row, [check("wrong", zone="middle")])["status"] == "none"
    assert cc.judge(row, [check("car", reported=2)])["status"] == "confirmed"  # car 2 of 3 is the middle
    assert cc.judge(row, [check("car", reported=3)])["status"] == "none"


def test_checks_on_an_older_table_say_nothing():
    # Shown car 4 (before a rebuild); the table now says car 2: a "wrong" about car 4 doesn't hold back car 2.
    assert cc.judge(ROW, [check("wrong", car=4, zone="middle")]) is None
    assert cc.judge(ROW, [check("right", car=4, zone="middle")]) is None


# ---------- storing ----------

@needs_table
def test_record_validates_against_the_table(checks_db):
    with pytest.raises(ValueError):
        cc.record({"station": STATION, "line": LINE, "direction": "nope", "target": TARGET, "verdict": "right"})
    with pytest.raises(ValueError):
        cc.record({"station": STATION, "line": LINE, "direction": DIR, "target": "exit:Nowhere", "verdict": "right"})
    with pytest.raises(ValueError):
        cc.record({"station": STATION, "line": LINE, "direction": DIR, "target": TARGET, "verdict": "maybe"})
    with pytest.raises(ValueError):
        cc.record({"station": STATION, "line": LINE, "direction": DIR, "target": TARGET, "verdict": "car", "car": 9})
    rec = cc.record({"station": "Acacias", "line": LINE, "direction": DIR, "target": TARGET, "verdict": "car", "car": 3,
                     "shown": {"car": 1, "zone": "front", "position": 0.02, "good_range": [0, 0.1]},
                     "source": "app", "version": "0.1.0"}, now=123.0)
    assert rec["station"] == STATION and rec["reported_car"] == 3 and rec["car"] == 1 and rec["cars"] == 6
    assert rec["table_car"] == 1 and rec["geometry_source"] in ("model", "drawing") and rec["source"] == "app"
    stored = cc.all_checks()
    assert len(stored) == 1 and stored[0]["good_range"] == [0, 0.1] and stored[0]["at"] == 123.0
    assert checks_db.exists() and cc.all_checks(line="1") == []


@needs_table
def test_advice_follows_the_checks():
    base = carriage_advice.for_ride(LEGS, 0)
    assert base["car"] == 1 and base["checked"] is None
    assert (base["station_key"], base["line"], base["direction"], base["target_key"]) == (STATION, LINE, DIR, TARGET)
    assert base["check_targets"][0]["key"] == TARGET and all(x["kind"] in ("exit", "line") for x in base["check_targets"])
    body = {"station": STATION, "line": LINE, "direction": DIR, "target": TARGET}
    cc.record({**body, "verdict": "right", "shown": {"car": 1, "zone": "front"}})
    assert carriage_advice.for_ride(LEGS, 0)["checked"]["status"] == "confirmed"
    cc.record({**body, "verdict": "car", "car": 2})  # still the front: the car is held back, the zone stays
    held = carriage_advice.for_ride(LEGS, 0)
    assert held["checked"]["status"] == "zone" and held["car"] is None and held["label"] == "front"
    assert held["good_range"] == carriage_advice.ZONE_SPAN["front"]
    cc.record({**body, "verdict": "car", "car": 6})
    cc.record({**body, "verdict": "car", "car": 6})  # the rear, twice: no advice until the table is rebuilt
    assert carriage_advice.for_ride(LEGS, 0) is None


def test_a_broken_checks_file_never_stops_a_plan(checks_db):
    checks_db.write_text("not a database")
    assert cc.status({"station": STATION, "line": LINE, "direction": DIR, "target_key": TARGET, "car": 1, "zone": "front"}) is None


# ---------- endpoints ----------

@needs_table
def test_endpoints():
    from madridsim.api import server
    client = TestClient(server.app)
    assert client.get("/api/carriage/checks").json()["checks"] == []
    r = client.post("/api/carriage/checks", json={"station": STATION, "line": LINE, "direction": DIR, "target": TARGET,
                                                  "verdict": "wrong", "shown": {"car": 1, "zone": "front"}})
    assert r.status_code == 200 and r.json()["status"]["status"] == "zone"
    assert client.post("/api/carriage/checks", json={"station": STATION, "verdict": "right"}).status_code == 400
    got = client.get("/api/carriage/checks", params={"line": LINE}).json()
    assert len(got["checks"]) == 1 and got["summary"]["lines"][LINE]["wrong"] == 1
    assert got["summary"]["hints"][0]["judged"]["status"] == "zone"
    todo = client.get("/api/carriage/checks/todo", params={"limit": 5}).json()["todo"]
    assert len(todo) == 5 and todo == sorted(todo, key=lambda x: -x["score"])
    assert all(x["reasons"] and x["look_for"]["target"] for x in todo)


@needs_table
def test_checked_hints_drop_down_the_list():
    before = {(x["station"], x["line"], x["direction"]): x["score"] for x in cc.to_check(0)}
    cc.record({"station": STATION, "line": LINE, "direction": DIR, "target": TARGET, "verdict": "right"})
    after = {(x["station"], x["line"], x["direction"]): x for x in cc.to_check(0)}
    assert after[(STATION, LINE, DIR)]["score"] < before[(STATION, LINE, DIR)]
    assert "checked already" in after[(STATION, LINE, DIR)]["reasons"]


# ---------- the rebuild ----------

def long_platform_station(line="1"):
    """The synthetic station with its platform drawn 30 m longer at the west end (the end the train heading east
    leaves from) and a second exit by stairs from the middle of the platform: where the 6-car train stops isn't
    known to the drawing, so the middle exit's car isn't either."""
    g, itins, exits = synthetic_station()
    nodes, kinds = g["nodes"], g["node_kind"]
    plat = list(g["platforms"][0]["nodes"])
    for x in range(-30, 0):
        for z in range(4):
            plat.append(len(nodes)); nodes.append([float(x), float(z), -10.0]); kinds.append("floor")
    g["platforms"][0]["nodes"] = plat
    street = []
    for k in range(1, 29):  # stairs across the platform at x = 30, rising south
        nodes.append([30.0, 4 + 0.5 * k, -10 + 10 * k / 28]); kinds.append("stairs")
    for x in range(29, 32):
        for z in range(19, 21):
            street.append(len(nodes)); nodes.append([float(x), float(z), 0.0]); kinds.append("floor")
    g["entrances"].append({"id": "E1", "name": "Middle", "lift": False, "nodes": street, "centre": [30.0, 19.5]})
    exits = exits + [{"name": "Middle", "lon": 30 / 111_320, "lat": -19.5 / 110_540}]
    if line != "1":
        for p in g["platforms"]:
            p["line"] = line
        itins = [dict(it, line=line, branch=line, id=it["id"].replace("1/", f"{line}/")) for it in itins]
    return g, itins, exits


def test_claims_and_agreement():
    assert B.check_claim({"verdict": "car", "reported_car": 3}) == ("at", 3)
    assert B.check_claim({"verdict": "right", "car": 2}) == ("at", 2)
    assert B.check_claim({"verdict": "wrong", "car": 2}) == ("not", 2)
    assert B.check_claim({"verdict": "right", "car": None, "zone": "rear"}) == ("zone", "rear")
    assert B.check_claim({"verdict": "wrong", "zone": None}) is None
    times = np.linspace(0, 100, B.N_POS)  # best at the front
    assert B.agrees(times, 6, ("at", 1)) and not B.agrees(times, 6, ("at", 3))
    assert B.agrees(times, 6, ("not", 3)) and B.agrees(times, 6, ("zone", "front"))
    assert B._window({0.0: 1, 2.0: 2, 4.0: 2, 6.0: 1, 8.0: 2}, 2) == [2.0, 4.0]
    assert B._window({0.0: 2, 2.0: 2}, 1) is None  # every set-back agrees: says nothing
    assert B._window({0.0: 0, 2.0: 1}, 2) is None  # not enough agree


def _probe(g, itins, exits, line, did, target):
    probe = {(line, did, target): None}
    B.station_hints("TEST", g, (0.0, 0.0), exits, {line}, itins, {}, probe=probe)
    return probe[(line, did, target)]


def test_a_check_pins_where_the_train_stops():
    g, itins, exits = long_platform_station()
    lines, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    row = lines["1"]["1/1"]["targets"]["exit:Middle"]
    assert row["placement"]["slide_m"] > 30 and not row["placement"]["car_holds"]
    # Where the train really stops: its front 6 m back from the drawn east end. The middle stairs are then at:
    pr = _probe(g, itins, exits, "1", "1/1", "exit:Middle")
    t = pr["times"][pr["backs"].index(6.0)]
    car = min(6, int(np.argmin(t) / (B.N_POS - 1) * 6) + 1)
    c = {"id": 1, "station": "TEST", "line": "1", "direction": "1/1", "target": "exit:Middle", "verdict": "car",
         "reported_car": car}
    stops, report = B.estimate_stops([c], {("TEST", "1", "1/1", "exit:Middle"): pr})
    stop = stops["stations"]["TEST"][("1", "1/1")]
    assert stop["from"] == "station" and stop["window_m"][0] <= 6.0 <= stop["window_m"][1]
    assert any("not enough" in r for r in report)  # one check is not enough for the whole line
    lines2, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {}, stops=stops["stations"]["TEST"])
    row2 = lines2["1"]["1/1"]["targets"]["exit:Middle"]
    assert row2["placement"]["slide_m"] < row["placement"]["slide_m"] and row2["placement"]["stop"]["checks"] == 1
    assert row2["car"] == car


def test_line_stops_need_enough_checks_at_enough_stations():
    g, itins, exits = long_platform_station("12")
    pr = _probe(g, itins, exits, "12", "12/1", "exit:Middle")
    t = pr["times"][pr["backs"].index(0.0)]
    car = min(3, int(np.argmin(t) / (B.N_POS - 1) * 3) + 1)
    # The same station standing in for three: line 12's trains stopping at the drawn head end.
    checks = [{"id": i, "station": s, "line": "12", "direction": "12/1", "target": "exit:Middle", "verdict": "car",
               "reported_car": car} for i, s in enumerate(["A", "B", "C"])]
    probes = {(s, "12", "12/1", "exit:Middle"): pr for s in "ABC"}
    stops, _ = B.estimate_stops(checks[:2], {k: v for k, v in probes.items() if k[0] in "AB"})
    assert "12" not in stops["lines"]  # two checks: not enough
    stops, report = B.estimate_stops(checks, probes)
    assert stops["lines"]["12"]["checks"] == 3 and stops["lines"]["12"]["window_m"][0] <= 0.0 <= stops["lines"]["12"]["window_m"][1]
    # Elsewhere on line 12 the short train's car can now be named (zone only before).
    plain, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"12"}, itins, {})
    assert all(r["car"] is None for r in plain["12"]["12/1"]["targets"].values())
    known, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"12"}, itins, {}, stops=stops["lines"])
    rows = known["12"]["12/1"]["targets"]
    assert rows["exit:Street"]["placement"]["stop"]["from"] == "line" and any(r["car"] for r in rows.values())


@needs_table
def test_no_checks_leaves_the_shipped_table_alone():
    # The shipped table was built without checks (none exist yet): no row says a check moved it.
    t = carriage.table()
    assert "stops_from_checks" not in t
    assert not any("stop" in r["placement"] for s in t["stations"].values() for d in s.values()
                   for e in d.values() for r in e["targets"].values())


def test_load_checks_from_an_export(tmp_path):
    p = tmp_path / "checks.json"
    p.write_text(json.dumps({"checks": [{"station": "X", "verdict": "right"}]}))
    assert B.load_checks(p) == [{"station": "X", "verdict": "right"}]
    db = tmp_path / "c.sqlite"
    conn = cc.connect(db)
    conn.close()
    assert B.load_checks(db) == []
