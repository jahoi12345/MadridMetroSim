"""Estimated carriage advice for Metro stations without a walking graph (scripts/build_carriage_hints.py, section 8;
routing/carriage.py, routing/carriage_advice.py): zones from CRTM's exits and halls, never a car, none for short
trains, gone once the station has a graph, and held back by checks on the platform."""

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from madridsim.api import carriage_checks as cc
from madridsim.routing import carriage, carriage_advice

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
B = importlib.import_module("build_carriage_hints")
sys.path.insert(0, str(ROOT / "tests"))
from test_carriage import KX, synthetic_station  # noqa: E402

needs_table = pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")
EST_KEYS = ("estimates_about", "estimate_counts", "estimates")


@pytest.fixture(autouse=True)
def checks_db(tmp_path, monkeypatch):
    path = tmp_path / "carriage_checks.sqlite"
    monkeypatch.setenv("MADRIDSIM_CARRIAGE_CHECKS", str(path))
    return path


def ll(x, z):
    """Graph frame (x east, z south, metres) to lon/lat around (0, 0), as test_carriage's synthetic station."""
    return (x / KX, -z / 110_540)


def synthetic(exits, halls, lines=("1",), line="1"):
    """The synthetic station's track (heading east into TEST for 1/1, west for 1/2), CRTM's platform point at x =
    45 m for both, and the given exits [(name, x, hall id)] and halls {id: x} (all 20 m north of the track)."""
    _g, itins, _e = synthetic_station()
    itins = [dict(it, andenes=[None, 100 + k, 200 + k], line=line, branch=line, id=it["id"].replace("1/", f"{line}/"))
             for k, it in enumerate(itins)]
    pts = {100: ll(45, -2), 101: ll(45, 2)}
    lay = {"origin": (0.0, 0.0), "halls": {h: ll(x, -20) for h, x in halls.items()},
           "exits": [{"name": n, "lon": ll(x, -25)[0], "lat": ll(x, -25)[1], "hall": h,
                      "hall_ll": ll(halls[h], -20) if h in halls else None, "lift": False} for n, x, h in exits]}
    out, _ = B.estimate_station("TEST", lay, pts, itins, set(lines), {})
    return out


# ---------- the rules ----------

def test_zone_from_exit_and_hall_along_the_track():
    est = synthetic([("East", 140, 1), ("West", -40, 2), ("Mid", 50, 3)], {1: 120, 2: -30, 3: 50})
    east, west = est["1"]["1/1"]["targets"], est["1"]["1/2"]["targets"]
    assert east["exit:East"]["zone"] == "front" and east["exit:East"]["advise"]
    assert west["exit:East"]["zone"] == "rear" and west["exit:East"]["advise"]  # heading west: behind the train
    assert east["exit:West"]["zone"] == "rear" and east["exit:West"]["advise"]
    assert not east["exit:Mid"]["advise"] and east["exit:Mid"]["estimate"]["held"] == "near_middle"
    for r in list(east.values()) + list(west.values()):
        assert r["car"] is None and r["label"] == r["zone"] and r["estimated"]
        assert r["good_range"] == [round(a, 2) for a in B.ZONES[r["zone"]]]
    e = est["1"]["1/1"]
    assert e["geometry_source"] == "estimate" and e["estimated"] and e["towards"] == "EAST" and not e["flags"]


def test_extra_safety_rules():
    # Exit and hall disagree: held. 25 m ahead at a one-hall station: advised; with more halls: held (30 m there).
    est = synthetic([("Split", 80, 1)], {1: -40})
    assert est["1"]["1/1"]["targets"]["exit:Split"]["estimate"]["held"] == "disagree"
    one = synthetic([("Near", 70, 1)], {1: 70})  # 25 m ahead of the platform point (x = 45)
    assert one["1"]["1/1"]["targets"]["exit:Near"]["advise"]
    two = synthetic([("Near", 70, 1), ("Far", -60, 2)], {1: 70, 2: -60})
    assert two["1"]["1/1"]["targets"]["exit:Near"]["estimate"]["held"] == "multi_hall_close"
    assert two["1"]["1/1"]["targets"]["exit:Far"]["advise"]
    # Two exits of one name on opposite sides: held.
    clash = synthetic([("Twin", 140, 1), ("Twin", -60, 2)], {1: 120, 2: -60})
    assert clash["1"]["1/1"]["targets"]["exit:Twin"]["estimate"]["held"] == "name_clash"
    # No hall known: held.
    assert synthetic([("Lost", 140, 9)], {})["1"]["1/1"]["targets"]["exit:Lost"]["estimate"]["held"] == "no_hall"


def test_interchange_terminus_is_held():
    _g, itins, _e = synthetic_station()
    it = dict(itins[0], stations=["WEST", "TEST"], segments=itins[0]["segments"][:2], andenes=[None, 100])
    lay = {"origin": (0.0, 0.0), "halls": {1: ll(140, -20)},
           "exits": [{"name": "East", "lon": ll(140, -25)[0], "lat": ll(140, -25)[1], "hall": 1, "hall_ll": ll(140, -20), "lift": False}]}
    alone, _ = B.estimate_station("TEST", lay, {100: ll(45, -2)}, [it], {"1"}, {})
    row = alone["1"]["1/1"]["targets"]["exit:East"]
    assert row["advise"] and alone["1"]["1/1"]["flags"]  # a plain terminus: advised, flagged (weak on the card)
    inter, _ = B.estimate_station("TEST", lay, {100: ll(45, -2)}, [it], {"1", "6"}, {})
    assert inter["1"]["1/1"]["targets"]["exit:East"]["estimate"]["held"] == "interchange_terminus"


@pytest.mark.parametrize("line", ["8", "11", "12"])
def test_no_estimates_for_short_trains(line):
    est = synthetic([("East", 140, 1)], {1: 120}, lines=(line,), line=line)
    for e in est[line].values():
        for r in e["targets"].values():
            assert not r["advise"] and r["estimate"]["held"] == "short_train" and r["car"] is None


# ---------- checks on the platform feed the rebuild ----------

def _est_with_checks(checks, line="1"):
    est = {"TEST": synthetic([("A", 140, 1), ("B", 150, 1), ("C", -60, 2)], {1: 120, 2: -60}, lines=(line,), line=line)}
    report = B.apply_estimate_checks(est, checks)
    return est["TEST"][line], report


def _c(verdict, target="exit:A", car=None, zone=None, line="1", did="1/1"):
    return {"station": "TEST", "line": line, "direction": did, "target": target, "verdict": verdict,
            "reported_car": car if verdict == "car" else None, "car": None, "zone": zone}


def test_a_car_check_sets_the_zone_for_its_hall():
    dirs, report = _est_with_checks([_c("car", car=4)])  # estimate: front; the way off is at car 4 of 6 (middle)
    t = dirs["1/1"]["targets"]
    assert t["exit:A"]["zone"] == "middle" and t["exit:A"]["advise"] and t["exit:A"]["car"] is None
    assert t["exit:B"]["zone"] == "middle" and t["exit:B"]["estimate"]["checks"]["via"] == "hall"  # same hall
    assert t["exit:C"]["zone"] == "rear" and "checks" not in t["exit:C"]["estimate"]  # another hall: untouched
    assert dirs["1/2"]["targets"]["exit:A"]["zone"] == "rear"  # the other direction: untouched
    assert report


def test_a_wrong_check_holds_the_hall_back():
    dirs, _ = _est_with_checks([_c("wrong", zone="front")])
    assert dirs["1/1"]["targets"]["exit:A"]["estimate"]["held"] == "checks_wrong"
    assert not dirs["1/1"]["targets"]["exit:B"]["advise"]
    # Checks that disagree: held too.
    dirs, _ = _est_with_checks([_c("car", car=1), _c("car", car=6)])
    assert dirs["1/1"]["targets"]["exit:A"]["estimate"]["held"] == "checks_disagree"


def test_checks_establish_short_train_advice():
    dirs, _ = _est_with_checks([_c("car", car=1, line="12", did="12/1")], line="12")
    a = dirs["12/1"]["targets"]["exit:A"]
    assert a["advise"] and a["zone"] == "front" and a["car"] is None
    assert not dirs["12/1"]["targets"]["exit:C"]["advise"]  # no check through that hall: still no advice


# ---------- graphs win ----------

def test_estimates_vanish_when_a_station_gets_a_graph():
    itins = B.itineraries()
    lay = B.crtm_layout()
    before, counts, _ = B.estimates(set(B.graph_stations()), itins, {}, layout=lay)
    assert "LAVAPIES" in before and counts["rows"] > 0
    assert not set(before) & set(B.graph_stations())
    # Registering a graph for Lavapiés (simulated: it joins the stations the build skips) drops its estimates.
    after, _, _ = B.estimates(set(B.graph_stations()) | {"LAVAPIES"}, itins, {}, layout=lay)
    assert "LAVAPIES" not in after
    assert {k: v for k, v in before.items() if k != "LAVAPIES"} == after


def test_graph_rows_unchanged_by_estimates(monkeypatch):
    # The build with two graph stations, the second standing in for a newly registered Line 7 station (Lavapiés
    # here, pointed at Tribunal's files): its estimates are gone, and the graph part of the table is the same
    # byte for byte with or without estimates, and the same as the shipped table's rows for those stations.
    import build_exit_times
    graphs = {"TRIBUNAL": build_exit_times.GRAPHS["TRIBUNAL"], "LAVAPIES": build_exit_times.GRAPHS["TRIBUNAL"]}
    monkeypatch.setattr(build_exit_times, "GRAPHS", graphs)
    with_est, _ = B.build(quiet=True)
    assert "LAVAPIES" not in with_est["estimates"] and "TRIBUNAL" not in with_est["estimates"]
    assert "BANCO DE ESPANA" in with_est["estimates"]
    monkeypatch.setattr(B, "estimates", lambda *a, **k: ({}, {}, []))
    without, _ = B.build(quiet=True)
    dump = lambda t: json.dumps({k: v for k, v in t.items() if k not in EST_KEYS}, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    assert dump(with_est) == dump(without)
    if carriage.TABLE.exists():
        shipped = json.loads(carriage.TABLE.read_text())["stations"]["TRIBUNAL"]
        assert json.dumps(with_est["stations"]["TRIBUNAL"], ensure_ascii=False) == json.dumps(shipped, ensure_ascii=False)


def test_runtime_prefers_the_graph(monkeypatch):
    t = {"stations": {"TEST": {"1": {"1/1": {"targets": {}}}}}, "itineraries": {},
         "estimates": {"TEST": {"1": {"1/1": {"targets": {"exit:A": {}}}}, "2": {"2/1": {"targets": {}}}},
                       "OTHER": {"1": {"1/1": {"targets": {"exit:A": {}}}}}}}
    monkeypatch.setattr(carriage, "table", lambda: t)
    assert carriage.directions("TEST", "1") == {"1/1": {"targets": {}}}
    assert carriage.directions("TEST", "2") == {}  # a graph station never falls back, even for a line it lacks
    assert "exit:A" in carriage.directions("OTHER", "1")["1/1"]["targets"]


# ---------- the shipped table and the route card ----------

@needs_table
def test_shipped_estimates_are_zones_only():
    t = carriage.table()
    est = t["estimates"]
    assert est and not set(est) & set(t["stations"])
    n = 0
    for station, lines in est.items():
        for line, dirs in lines.items():
            for e in dirs.values():
                assert e["geometry_source"] == "estimate" and e["estimated"]
                for key, r in e["targets"].items():
                    assert key.startswith("exit:")
                    assert r["car"] is None and r["label"] == r["zone"] and r["estimated"]
                    # Advised: the front or the rear ("middle" only from checks); held back: why.
                    assert not r["advise"] or r["zone"] in ("front", "rear") or "checks" in r["estimate"]
                    assert r["advise"] == (r["estimate"]["held"] is None)
                    if line in ("8", "11", "12") or not e["train"]["fills_platform"]:
                        assert not r["advise"] or "checks" in r["estimate"]
                    n += r["advise"]
    assert n == t["estimate_counts"]["rows"] > 100


LEGS = [{"type": "ride", "mode": "metro", "line": "3", "from_stop": "M:EMBAJADORES|3", "to_stop": "M:LAVAPIES|3",
         "to": "Lavapiés"}, {"type": "walk", "via": "Argumosa"}]


@needs_table
def test_route_card_estimate_and_checks():
    h = carriage_advice.for_ride(LEGS, 0)
    assert h["estimated"] and h["geometry_source"] == "estimate" and h["car"] is None and h["saving_s"] is None
    assert h["zone"] in ("front", "rear") and h["good_range"] == carriage_advice.ZONE_SPAN[h["zone"]]
    assert (h["station_key"], h["line"], h["direction"], h["target_key"]) == ("LAVAPIES", "3", "3/1", "exit:Argumosa")
    assert h["check_targets"][0]["key"] == "exit:Argumosa"
    body = {"station": "LAVAPIES", "line": "3", "direction": "3/1", "target": "exit:Argumosa"}
    rec = cc.record({**body, "verdict": "right", "shown": {"zone": h["zone"]}})
    assert rec["geometry_source"] == "estimate" and rec["table_car"] is None and rec["table_zone"] == h["zone"]
    assert carriage_advice.for_ride(LEGS, 0)["checked"]["status"] == "confirmed"
    cc.record({**body, "verdict": "wrong", "shown": {"zone": h["zone"]}})  # as often wrong as right: held back
    assert carriage_advice.for_ride(LEGS, 0) is None


@needs_table
def test_a_car_check_in_another_zone_holds_an_estimate_back():
    h = carriage_advice.for_ride(LEGS, 0)
    other = 1 if h["zone"] == "rear" else 6
    cc.record({"station": "LAVAPIES", "line": "3", "direction": "3/1", "target": "exit:Argumosa",
               "verdict": "car", "car": other})
    assert carriage_advice.for_ride(LEGS, 0) is None


@needs_table
def test_held_estimates_are_not_shown():
    # A line 11 station (short trains): the row is there for checks to be filed under, but the card shows nothing.
    # (Line 11, since every line 12 station has a walking graph from 2026-10-28.)
    t = carriage.table()
    station, did, key = next((s, d, k) for s, ls in t["estimates"].items() for d, e in ls.get("11", {}).items()
                             for k, r in e["targets"].items() if not r["advise"]
                             and t["itineraries"]["11"][d]["stations"].index(s) > 0)
    stations = t["itineraries"]["11"][did]["stations"]
    prev = stations[stations.index(station) - 1]
    assert carriage.hint_for_ride("11", prev, station, key, include_weak=True)["estimate"]["held"] == "short_train"
    legs = [{"type": "ride", "mode": "metro", "line": "11", "from_stop": f"M:{prev}|11", "to_stop": f"M:{station}|11",
             "to": station.title()}, {"type": "walk", "via": key[5:]}]
    assert carriage_advice.for_ride(legs, 0) is None


LABELS = ROOT / "web" / "src" / "route" / "backupLabels.js"
I18N = ROOT / "web" / "src" / "lib" / "i18n.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_estimate_texts():
    script = f"""
import {{ carriageText, carriageDetail }} from {str(LABELS)!r};
import {{ setLang }} from {str(I18N)!r};
const c = {{ zone: "front", car: null, cars: 6, saving_s: null, station: "Tirso de Molina", target: "exit",
            target_name: "Conde de Romanones", weak: false, estimated: true }};
const en = {{ text: carriageText(c), detail: carriageDetail(c), checked: carriageDetail({{ ...c, checked: {{ status: "confirmed" }} }}) }};
setLang("es");
const es = {{ text: carriageText(c), detail: carriageDetail(c) }};
console.log(JSON.stringify({{ en, es }}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["en"]["text"] == "Probably near the front (estimated) · at Tirso de Molina"
    assert "street exits" in out["en"]["detail"] and "not checked on the platform" in out["en"]["detail"]
    assert "Check this on the platform" in out["en"]["detail"] and "not checked" not in out["en"]["checked"]
    assert out["es"]["text"] == "Probablemente cerca de la cabeza (estimado) · en Tirso de Molina"
    assert "Compruébalo en el andén" in out["es"]["detail"] and "salidas" in out["es"]["detail"]
