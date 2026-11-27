"""Travel preferences (routing/prefs.py): walking speed, fewer changes, less walking, modes to avoid, step-free."""

import json
import math
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from madridsim import config
from madridsim.routing import alerts, prefs, transfers
from madridsim.routing.model import FreqBand, FreqRoute, Model, Stop, TransferWalk
from madridsim.routing.montecarlo import Distributions, simulate
from madridsim.routing.prefs import STEP_FREE_NOTE, Prefs

ROOT = Path(__file__).resolve().parent.parent
HAVE_GTFS = (config.GTFS_DIR / "emt" / "trips.txt").exists()
needs_gtfs = pytest.mark.skipif(not HAVE_GTFS, reason="needs downloaded GTFS")
DEPART = datetime(2026, 10, 28, 9, 0).timestamp()
MONCLOA, GOYA = (40.4352, -3.7190), (40.4254, -3.6758)
SOL, NUEVOS = (40.4169, -3.7035), (40.4460, -3.6919)


# ---------- the preferences themselves ----------

def test_params_and_defaults():
    assert Prefs().is_default() and Prefs.from_params().is_default()
    assert Prefs.from_params(walk_speed="normal").is_default() and Prefs.from_params(walk_speed="").is_default()
    p = Prefs.from_params(walk_speed="slow", avoid="bus, Cercanias,unknown", step_free=True)
    assert p.walk_speed == 1.0 and p.avoid == frozenset({"emt", "cercanias"}) and p.step_free
    assert Prefs(walk_speed=9).walk_speed == prefs.MAX_SPEED and math.isclose(Prefs(walk_speed=0.65).walk_factor, 2.0)
    with pytest.raises(ValueError):
        Prefs.from_params(walk_speed="sprint")


def test_dists_override_is_a_copy():
    d = Distributions.default()
    assert Prefs().dists(d) is d  # defaults: the shared object itself, untouched
    slow = Prefs(walk_speed=1.0).dists(d)
    assert slow is not d and slow.walk_speed_mean == 1.0 and math.isclose(slow.walk_speed_sd, 0.18 / 1.3)
    assert d.walk_speed_mean == 1.30 and d.walk_speed_sd == 0.18


def test_walk_speed_changes_the_simulation():
    legs = [{"type": "walk", "metres": 650, "seconds": 500}]
    d = Distributions.default()
    normal = simulate(legs, 0, d, runs=4000)
    assert simulate(legs, 0, Prefs().dists(d), runs=4000) == normal  # the default changes nothing
    slow = simulate(legs, 0, Prefs(walk_speed=1.0).dists(d), runs=4000)
    fast = simulate(legs, 0, Prefs(walk_speed=1.6).dists(d), runs=4000)
    assert fast["p50"] < normal["p50"] < slow["p50"]
    assert abs(slow["p50"] - 650 / 1.0 / 60) < 0.3  # centred on the chosen speed (not clipped at the old bounds)


def test_penalties():
    it = {"vehicles": 3, "legs": [{"type": "walk", "metres": 780, "seconds": 700},
                                  {"type": "transfer", "kind": "walk", "metres": 130, "seconds": 200},
                                  {"type": "transfer", "kind": "interchange", "metres": 50, "seconds": 120}]}
    prefs.penalize(it, Prefs())
    assert "pref_penalty_min" not in it  # defaults leave the option as it was
    prefs.penalize(it, Prefs(fewer_changes=True))
    assert it["pref_penalty_min"] == 2 * prefs.CHANGE_PENALTY_MIN and "2 changes" in it["pref_reason"]
    it.pop("pref_penalty_min")
    prefs.penalize(it, Prefs(less_walking=True))
    assert math.isclose(it["pref_penalty_min"], round(910 / 1.3 / 60, 1))  # street metres at your speed
    # The ranking adds it like an alert's penalty.
    a = {"sim": {"on_time": None, "p90": 20.0, "p50": 15.0}, "pref_penalty_min": 10.0}
    b = {"sim": {"on_time": None, "p90": 25.0, "p50": 20.0}}
    assert sorted([a, b], key=alerts.rank_key) == [b, a]
    assert alerts.rank_key(b) == alerts.rank_key({"sim": b["sim"]})


# ---------- the model view (a toy model) ----------

def _toy():
    """Two Metro lines at station S (stops S1 on line 1, S2 on line 2, S3 on line 3), a bus stop E, and a street
    walk from S1 out of exit 0 or 1 to E."""
    stops = {
        "S1": Stop("S1", "S", 40.0, -3.0, "metro", "1", "S", [(40.0, -3.0, "Stairs"), (40.0001, -3.0, "Ascensor")], [None, None]),
        "S2": Stop("S2", "S", 40.0, -3.0, "metro", "2", "S", [(40.0, -3.0, "Stairs"), (40.0001, -3.0, "Ascensor")], [None, None]),
        "S3": Stop("S3", "S", 40.0, -3.0, "metro", "3", "S", [(40.0, -3.0, "Stairs")], [None]),
        "E": Stop("E", "Bus", 40.001, -3.0, "emt", "27", access=[(40.001, -3.0, "stop")]),
    }
    bus = FreqRoute("b", "emt", "27", "#00f", "#fff", "X", ["E", "S1"], [FreqBand(0, 90000, 600, [0, 60])])
    metro = FreqRoute("m", "metro", "1", "#f00", "#fff", "Y", ["S1", "S2"], [FreqBand(0, 90000, 300, [0, 90])])
    routes = [bus, metro]
    by_stop = {"E": [(0, 0)], "S1": [(0, 1), (1, 0)], "S2": [(1, 1)]}
    walk = TransferWalk([(100 + 130 + 0, 130.0, 0, 0, 100, 230, None, None), (150 + 130 + 0, 130.0, 1, 0, 150, 280, None, None)])
    footpaths = {"S1": [("S2", 200, "interchange", 40.0), ("S3", 240, "interchange", 40.0), ("E", walk, "walk", 130.0)]}
    return Model("2026-10-28", "weekday", stops, routes, by_stop, footpaths, [])


TABLE = {"S": {"modelled": True, "crtm_accessible": 1, "lines": {
    line: [{"exit": "Stairs", "lat": 40.0, "lon": -3.0, "seconds": 100, "source": "graph", "stepfree": None},
           {"exit": "Ascensor", "lat": 40.0001, "lon": -3.0, "seconds": 150, "source": "graph",
            "stepfree": {"seconds": 170, "how": "lift", "platforms": "all", "source": "graph"}}]
    for line in ("1", "2")} | {"3": [{"exit": "Stairs", "lat": 40.0, "lon": -3.0, "seconds": 100, "source": "graph", "stepfree": None}]},
    "changes": {"1": {"2": {"seconds": 200}, "3": {"seconds": 240}}},
    "changes_stepfree": {"1": {"2": {"seconds": 260, "min": 250, "max": 270, "how": "lift", "platforms": "all"}, "3": None}}}}


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setattr(transfers, "_exit_times", lambda: TABLE)
    prefs._views.clear()


def test_default_view_is_the_model_itself():
    m = _toy()
    assert prefs.view(m, None) is m and prefs.view(m, Prefs()) is m
    assert prefs.view(m, Prefs(fewer_changes=True, less_walking=True)) is m


def test_avoid_buses_drops_their_routes():
    m = _toy()
    v = prefs.view(m, Prefs(avoid=frozenset({"emt"})))
    assert all(m.routes[ri].mode != "emt" for rs in v.routes_by_stop.values() for ri, _ in rs)
    assert v.stops["E"].access == [] and m.stops["E"].access  # no walk to a bus stop; the day's model untouched
    assert m.routes_by_stop["S1"] == [(0, 1), (1, 0)]


@pytest.mark.parametrize("mode", ["emt", "metro"])  # the toy's modes; the real network's are in the plan test below
def test_step_free_with_an_avoided_mode(table, mode):
    # The avoided stops get no step-free access entry, so walks to or from them must go (was a KeyError, a 500).
    m = _toy()
    v = prefs.view(m, Prefs(step_free=True, avoid=frozenset({mode})))
    avoided = {sid for sid, s in m.stops.items() if s.mode == mode}
    assert avoided and all(v.stops[sid].access == [] for sid in avoided)
    for a, paths in v.footpaths.items():
        assert a not in avoided and all(b not in avoided for b, *_ in paths)
    if mode == "emt":
        assert "S2" in {b for b, *_ in v.footpaths["S1"]}  # the Metro's step-free change stays


def test_walk_speed_scales_walks_and_changes(table):
    m = _toy()
    v = prefs.view(m, Prefs(walk_speed=1.0))
    f = 1.3 / 1.0
    paths = {b: (sec, kind) for b, sec, kind, _ in v.footpaths["S1"]}
    assert math.isclose(paths["S2"][0], 200 * f)
    assert math.isclose(paths["E"][0].options[0][0], 230 * f) and paths["E"][0].options[0][1] == 130.0
    assert math.isclose(prefs.entry_seconds(v, v.stops["S1"], v.stops["S1"].access[1]), 150 * f)
    assert prefs.entry_seconds(m, m.stops["S1"], m.stops["S1"].access[1]) == 150  # default: unchanged, type too


def test_step_free_view(table):
    m = _toy()
    v = prefs.view(m, Prefs(step_free=True))
    # Only the lift exit is kept, at its step-free time; line 3 has no step-free way in at all.
    assert [a[2] for a in v.stops["S1"].access] == ["Ascensor"] and v.stops["S3"].access == []
    assert prefs.entry_seconds(v, v.stops["S1"], "Ascensor") == 170
    assert v.access_sf["S1"][0]["level"] == "model" and "Lift at exit Ascensor" in v.access_sf["S1"][0]["text"]
    paths = {b: sec for b, sec, _, _ in v.footpaths["S1"]}
    assert paths["S2"] == 260  # by lift, from the station model
    # No lift route on the graph to line 3, but CRTM lists an accessible exit: kept, as not verified.
    assert paths["S3"] == 240 and v.change_sf[("S1", "S3")]["level"] == "unverified"
    # The street walk keeps only the option out through the lift, re-indexed and at the lift's time.
    (opt,) = paths["E"].options
    assert opt[2] == 0 and opt[4] == 170 and opt[0] == 170 + 130


def test_step_free_change_policy(table, monkeypatch):
    s1, s3 = _toy().stops["S1"], _toy().stops["S3"]
    # The graph covers lines 1-3 and finds no step-free route: at a station CRTM flags accessible exits for,
    # it's allowed but not verified (the drawn lifts may be incomplete).
    assert transfers.interchange_stepfree("S", "metro", "1", "metro", "3")[1] == "not_verified"
    inf = prefs.change_info(s1, s3, "interchange")
    assert inf["level"] == "unverified" and "not verified" in inf["text"] and "station model finds no lift" in inf["text"]
    # With no accessible exit at all, the impossible pair is excluded.
    monkeypatch.setitem(TABLE["S"], "crtm_accessible", 0)
    assert transfers.interchange_stepfree("S", "metro", "1", "metro", "3") is None
    assert prefs.change_info(s1, s3, "interchange") is None
    # A station with no walking graph: not verified (CRTM lists accessible exits) or excluded (it doesn't).
    monkeypatch.setitem(TABLE, "N", {"lines": {}, "crtm_accessible": 2})
    assert transfers.interchange_stepfree("N", "metro", "1", "metro", "2")[1] == "not_verified"
    monkeypatch.setitem(TABLE["N"], "crtm_accessible", 0)
    assert transfers.interchange_stepfree("N", "metro", "1", "metro", "2") is None


def test_step_free_test_view_excludes_impossible_change(table, monkeypatch):
    monkeypatch.setitem(TABLE["S"], "crtm_accessible", 0)
    v = prefs.view(_toy(), Prefs(step_free=True))
    assert "S3" not in {b for b, *_ in v.footpaths["S1"]} and "S2" in {b for b, *_ in v.footpaths["S1"]}


def test_bus_and_renfe_are_step_free_by_their_flags(monkeypatch):
    bus = _toy().stops["E"]
    assert prefs.access_info(bus, bus.access[0])["text"].startswith("Bus stop: EMT buses are low-floor")
    monkeypatch.setattr(prefs, "_renfe_accessible", lambda: {"C:1": "1", "C:2": "2"})
    ok = Stop("C:1", "Pinto", 40.0, -3.0, "cercanias", "C3", access=[(40.0, -3.0, "stop")])
    no = Stop("C:2", "Aluche", 40.0, -3.0, "cercanias", "C5", access=[(40.0, -3.0, "stop")])
    assert prefs.access_info(ok, ok.access[0])["text"] == "Renfe marks Pinto accessible"
    assert prefs.access_info(no, no.access[0]) is None
    assert prefs.change_info(ok, ok, "transfer", 120)["level"] == "official" and prefs.change_info(ok, no, "transfer", 120) is None


def test_renfe_flags_come_from_the_cercanias_feed():
    if not (config.GTFS_DIR / "cercanias" / "stops.txt").exists():
        pytest.skip("needs downloaded GTFS")
    flags = prefs._renfe_accessible()
    assert set(flags.values()) <= {"0", "1", "2", ""} and list(flags.values()).count("1") > 50


# ---------- the station data (scripts/build_exit_times.py, exit_times.json) ----------

def _table():
    return json.loads(transfers.EXIT_TIMES.read_text())["stations"]


def test_exit_times_carry_step_free_rows():
    t = _table()
    rows = [r for st in t.values() for rs in st["lines"].values() for r in rs]
    assert all("stepfree" in r for r in rows)
    assert {r["stepfree"]["source"] for r in rows if r["stepfree"]} == {"graph", "crtm"}
    # A CRTM lift exit off the graph keeps the flag; a stairs-only exit at a graph station is not step-free.
    goya = {r["exit"]: r["stepfree"] for r in t["GOYA"]["lines"]["4"]}
    assert goya["Ascensor ext nº4 a A2 L4"]["source"] == "graph" and goya["Ascensor ext nº4 a A2 L4"]["how"] == "lift"
    assert goya["Conde de Peñalver, pares"] is None
    # Stations with no accessible exit and no lift on their graph: no step-free change (Alonso Martinez).
    assert t["ALONSO MARTINEZ"]["crtm_accessible"] == 0 and t["ALONSO MARTINEZ"]["changes_stepfree"]["4"]["5"] is None
    assert transfers.interchange_stepfree("ALONSO MARTINEZ", "metro", "4", "metro", "5") is None
    # Atocha: Line 1 to Cercanias by lift on the station model.
    assert transfers.interchange_stepfree("ATOCHA", "metro", "1", "cercanias", "C1")[1] == "station_model"


def test_step_free_graph_uses_lifts_and_level_floors_only():
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_exit_times as b

    for gf in ("goya.authored.graph.json", "colombia.graph.json"):
        adj, g, ratio = b.stepfree_graph(gf)
        kinds = g["node_kind"]
        assert all(kinds[i] in ("floor", "passage", "street") for i, links in enumerate(adj) if links)
        assert all(kinds[j] not in ("stairs", "escalator") for links in adj for j, *_ in links)
        # Never faster than the graph's own unrestricted search (it's a part of the same graph).
        S = b.stepfree_searches(gf)
        nodes = {e["id"]: e["nodes"] for e in g["entrances"]} | {p["id"]: p["nodes"] for p in g["platforms"]}
        for r in g["routes"]:
            got = b._reach(S[r["from"]], nodes[r["to"]], 1.0) if r["from"] in S and r["any"] else None
            if got:
                assert got[0] >= r["any"]["grid_seconds"] - 1
    # Goya's street lift nº4 goes down to one Line 4 platform: without the lifts, no step-free way at all.
    adj, g, _ = b.stepfree_graph("goya.authored.graph.json")
    ent = next(e for e in g["entrances"] if e["name"] == "Ascensor ext nº4 a A2 L4")
    plat = next(p for p in g["platforms"] if p["id"] == "L4-N")
    dist, lifted = b._dijkstra(adj, plat["nodes"])
    assert ent["nodes"][0] in dist and lifted[ent["nodes"][0]]
    no_lifts = [[x for x in links if not x[2]] for links in adj]
    assert ent["nodes"][0] not in b._dijkstra(no_lifts, plat["nodes"])[0]


# ---------- planning with real data ----------

def _summary(r):
    return [(it["summary"], it["planned"], it["sim"], it["walk_m"], [{k: v for k, v in l.items() if k != "path"} for l in it["legs"]])
            for it in r["itineraries"]]


@needs_gtfs
def test_defaults_plan_exactly_as_before():
    from madridsim.routing.planner import plan

    a = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default())
    b = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default(), prefs=Prefs())
    assert _summary(a) == _summary(b) and "prefs" not in b
    assert all("pref_penalty_min" not in it and "step_free" not in it for it in b["itineraries"])


@needs_gtfs
def test_avoid_buses():
    from madridsim.routing.planner import plan

    base = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default())
    assert any(l.get("mode") == "emt" for it in base["itineraries"] for l in it["legs"])  # the 133 is an option
    r = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default(), prefs=Prefs(avoid=frozenset({"emt"})))
    assert r["itineraries"] and not any(l.get("mode") == "emt" for it in r["itineraries"] for l in it["legs"])
    assert r["prefs"]["avoid"] == ["emt"]


@needs_gtfs
def test_fewer_changes_ranks_the_direct_option_first():
    from madridsim.routing.planner import plan

    base = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default())
    r = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default(), prefs=Prefs(fewer_changes=True))
    assert base["itineraries"][0]["vehicles"] > 1  # Metro 3 -> Metro 4 by default
    assert r["itineraries"][0]["vehicles"] == min(it["vehicles"] for it in r["itineraries"]) == 1
    assert all(it.get("pref_penalty_min", 0) == prefs.CHANGE_PENALTY_MIN * (it["vehicles"] - 1) for it in r["itineraries"])


@needs_gtfs
def test_walk_speed_changes_times_and_simulation():
    from madridsim.routing.planner import plan

    base = plan(*SOL, *NUEVOS, DEPART, runs=300, dists=Distributions.default())
    slow = plan(*SOL, *NUEVOS, DEPART, runs=300, dists=Distributions.default(), prefs=Prefs(walk_speed=1.0))
    b = next(it for it in base["itineraries"] if it["summary"] == "Metro 1 → Metro 10")
    s = next(it for it in slow["itineraries"] if it["summary"] == "Metro 1 → Metro 10")
    for lb, ls in zip(b["legs"], s["legs"]):
        if lb["type"] == "walk" and lb["metres"] == ls["metres"]:
            assert math.isclose(ls["seconds"], round(lb["seconds"] * 1.3), abs_tol=1)
        if lb["type"] == "transfer":
            assert ls["seconds"] > lb["seconds"]
    assert s["sim"]["p50"] > b["sim"]["p50"] and s["planned"]["minutes"] > b["planned"]["minutes"]
    assert any("walking speed, 1.00 m/s" in n for n in slow["assumptions"])


@needs_gtfs
def test_step_free_plan(monkeypatch):
    from madridsim.routing import planner
    from madridsim.routing.model import get_model
    from madridsim.routing.planner import plan, service_time

    # Room for one more option than the app shows: the verified bus below (21) ranks 5th-6th, within a fraction of a
    # minute of the 5th Metro option, so which of the two the top 5 keeps turns on small station-time changes (Goya's
    # Line 4 depth fix, 2026-11-12, made Moncloa -> Line 3 -> Line 2 -> Goya fully step-free at the Goya end).
    monkeypatch.setattr(planner, "MAX_ITINERARIES", planner.MAX_ITINERARIES + 1)

    r = plan(*MONCLOA, *GOYA, DEPART, runs=200, dists=Distributions.default(), prefs=Prefs(step_free=True))
    assert r["itineraries"] and STEP_FREE_NOTE in r["assumptions"]
    assert not any("Lift outages" in n for n in r["assumptions"])  # no lift-outage disclaimer (removed on request)
    model = get_model(service_time(DEPART)[0].date())
    for it in r["itineraries"]:
        assert "step_free" in it or it["summary"] == "Walk"
        for k, l in enumerate(it["legs"]):
            if l["type"] == "ride" or it["summary"] == "Walk":
                continue
            assert l["step_free"]["level"] != "no", l
            if l["type"] == "walk" and l.get("via"):  # through an exit: one the data says is step-free
                ride = next(x for x in (it["legs"][k + 1:] if k == 0 else reversed(it["legs"][:k])) if x["type"] == "ride")
                stop = model.stops[ride["from_stop"] if k == 0 else ride["to_stop"]]
                acc = next(a for a in stop.access if a[2] == l["via"])
                assert prefs.access_info(stop, acc) is not None
        if it.get("step_free") and not it["step_free"]["verified"]:
            assert it["pref_penalty_min"] >= prefs.PARTIAL_PENALTY_MIN
    # Unverified steps rank after verified ones of similar time: a step-free bus (low-floor) is among the options.
    assert any(it["step_free"]["verified"] for it in r["itineraries"] if it.get("step_free"))


@needs_gtfs
def test_step_free_plans_with_each_avoided_mode():
    from madridsim.routing.planner import plan

    for mode in prefs.MODES:
        r = plan(*SOL, *NUEVOS, DEPART, runs=100, dists=Distributions.default(),
                 prefs=Prefs(step_free=True, avoid=frozenset({mode})))
        assert r["itineraries"], mode
        assert all(l.get("mode") != mode for it in r["itineraries"] for l in it["legs"] if l["type"] == "ride"), mode


@needs_gtfs
def test_step_free_excludes_a_stairs_only_entrance():
    from madridsim.routing.model import get_model
    from madridsim.routing.planner import service_time

    m = get_model(service_time(DEPART)[0].date())
    v = prefs.view(m, Prefs(step_free=True))
    goya = next(s for s in m.stops.values() if s.station_key == "GOYA" and s.mode == "metro" and s.line == "4")
    names = [a[2] for a in v.stops[goya.id].access]
    assert "Conde de Peñalver, pares" in [a[2] for a in goya.access] and "Conde de Peñalver, pares" not in names
    assert "Ascensor ext nº4 a A2 L4" in names
    # Alonso Martinez: no accessible exit, no step-free change.
    am = [s for s in m.stops.values() if s.station_key == "ALONSO MARTINEZ" and s.mode == "metro"]
    assert all(v.stops[s.id].access == [] for s in am)
    assert all(b not in {x.id for x in am} for s in am for b, *_ in v.footpaths.get(s.id, ()))
    assert any(b in {x.id for x in am} for s in am for b, *_ in m.footpaths.get(s.id, ()))


@needs_gtfs
def test_evaluate_with_step_free_labels_and_warns():
    from madridsim.routing.planner import evaluate, line_stops, service_time

    day = service_time(DEPART)[0].date()
    am4 = next(s["id"] for s in line_stops(day, "metro", "4") if s["id"].startswith("M:ALONSO MARTINEZ"))
    goya4 = next(s["id"] for s in line_stops(day, "metro", "4") if s["id"].startswith("M:GOYA"))
    r = evaluate(40.4277, -3.6953, *GOYA, DEPART, [{"mode": "metro", "line": "4", "from_stop": am4, "to_stop": goya4}],
                 runs=200, dists=Distributions.default(), prefs=Prefs(step_free=True, walk_speed=1.0))
    it = r["itinerary"]
    assert it["legs"][0]["step_free"]["level"] == "no"  # Alonso Martinez: no accessible entrance
    assert it["legs"][-1]["via"].startswith("Ascensor") and it["legs"][-1]["step_free"]["level"] != "no"  # Goya's lift
    assert any(w.startswith("Not known to be step-free") for w in it["warnings"])
    plain = evaluate(40.4277, -3.6953, *GOYA, DEPART, [{"mode": "metro", "line": "4", "from_stop": am4, "to_stop": goya4}],
                     runs=200, dists=Distributions.default())
    assert it["sim"]["p50"] > plain["itinerary"]["sim"]["p50"] and "step_free" not in plain["itinerary"]
