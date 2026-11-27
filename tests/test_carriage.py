import importlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from madridsim.routing import carriage

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
B = importlib.import_module("build_carriage_hints")

KX = 111_320  # metres per degree of longitude at the synthetic origin (0, 0)


def synthetic_station():
    """A 90 m Line 1 platform along x (east), 4 m wide, 10 m down, with one flight of stairs leaving its east end
    up to a street exit; the track runs along it, with a station either side."""
    nodes, kinds = [], []
    plat = []
    for x in range(91):
        for z in range(4):
            plat.append(len(nodes))
            nodes.append([float(x), float(z), -10.0])
            kinds.append("floor")
    for k in range(1, 29):  # stairs every 0.5 m from x = 90.5, rising 10 m over 14 m
        nodes.append([90 + 0.5 * k, 1.5, -10 + 10 * k / 28])
        kinds.append("stairs")
    street = []
    for x in range(105, 110):
        for z in range(1, 3):
            street.append(len(nodes))
            nodes.append([float(x), float(z), 0.0])
            kinds.append("floor")
    g = {"model": "synthetic", "nodes": nodes, "node_kind": kinds, "lifts": [], "routes": [],
         "platforms": [{"id": "P1", "line": "1", "nodes": plat}],
         "entrances": [{"id": "E0", "name": "Street", "lift": False, "nodes": street, "centre": [107.0, 1.5]}]}
    lonlat = lambda x, z: [x / KX, -z / 110_540]  # noqa: E731  (the graph frame: x east, z south)
    west, here, east = lonlat(-900, -2), lonlat(45, -2), lonlat(1000, -2)
    seg_in, seg_out = [west, lonlat(-200, -2), here], [here, lonlat(300, -2), east]
    itins = [
        {"id": "1/1", "branch": "1", "line": "1", "sentido": "1", "circular": False, "gtfs_direction_id": 0,
         "stations": ["WEST", "TEST", "EAST"], "segments": [None, seg_in, seg_out]},
        {"id": "1/2", "branch": "1", "line": "1", "sentido": "2", "circular": False, "gtfs_direction_id": 1,
         "stations": ["EAST", "TEST", "WEST"], "segments": [None, seg_out[::-1], seg_in[::-1]]},
    ]
    exits = [{"name": "Street", "lon": 107 / KX, "lat": -1.5 / 110_540}]
    return g, itins, exits


@pytest.fixture(scope="module")
def synthetic():
    g, itins, exits = synthetic_station()
    lines, checks = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    return lines


def test_stairs_at_the_front_end(synthetic):
    # Heading east: the front of the train is at the east end, where the stairs are.
    row = synthetic["1"]["1/1"]["targets"]["exit:Street"]
    assert row["position"] <= 0.05
    assert row["zone"] == "front" and row["label"] == "car 1 of 6 (front)"
    # From the far end it's the length of the train more: ~88 m at 1.34 m/s.
    assert 60 <= row["saving_s"] <= 70
    assert row["advise"]
    assert row["access"]["kind"] == "stairs" and row["access"]["position"] <= 0.05


def test_direction_flip(synthetic):
    # Same platform, heading west: the stairs are now at the rear.
    row = synthetic["1"]["1/2"]["targets"]["exit:Street"]
    assert row["position"] >= 0.95
    assert row["label"] == "car 6 of 6 (rear)"
    assert row["seconds_best"] == synthetic["1"]["1/1"]["targets"]["exit:Street"]["seconds_best"]


def test_origin_station_has_no_arrival():
    g, itins, exits = synthetic_station()
    itins = [dict(itins[0], stations=["TEST", "EAST"], segments=[None, itins[0]["segments"][2]])]
    lines, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    assert lines == {}  # nobody gets off where the train starts


def test_short_train_gives_zone_only():
    # Line 12: three cars on a long platform; where they stop is assumed, so no car number.
    g, itins, exits = synthetic_station()
    for p in g["platforms"]:
        p["line"] = "12"
    itins = [dict(it, line="12", branch="12", id=it["id"].replace("1/", "12/")) for it in itins]
    lines, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"12"}, itins, {})
    row = lines["12"]["12/1"]["targets"]["exit:Street"]
    assert row["car"] is None and row["label"] == "front"
    assert row["position"] <= 0.05


def test_left_hand_running_picks_the_left_platform():
    north = {"centre": np.array([0.0, -5.0])}
    south = {"centre": np.array([0.0, 5.0])}
    east, west = np.array([1.0, 0.0]), np.array([-1.0, 0.0])
    assert B.side_candidates({"N": north, "S": south}, east, False)[0] == ["N"]
    assert B.side_candidates({"N": north, "S": south}, west, False)[0] == ["S"]
    cands, how, flags = B.side_candidates({"N": north, "S": south}, east, True)
    assert sorted(cands) == ["N", "S"] and how == "mean" and flags
    island = {"centre": np.array([0.0, 0.0])}
    cands, how, _ = B.side_candidates({"N": north, "I": island, "S": south}, east, False)
    assert sorted(cands) == ["I", "N"] and how == "min"


def two_section_terminus():
    """The synthetic station as the end of two sections of Line 1 (like Estadio Metropolitano, the end of 7 and 7B):
    one arrives from the west on P1, the other from the east on a second platform P2 alongside."""
    g, itins, exits = synthetic_station()
    p1 = g["platforms"][0]["nodes"]
    for i in p1:  # P2: a copy of P1 4 m further south, joined to it along its length
        x, z, y = g["nodes"][i]
        g["nodes"].append([x, z + 4.0, y])
        g["node_kind"].append("floor")
    g["platforms"].append({"id": "P2", "line": "1", "nodes": list(range(len(g["nodes"]) - len(p1), len(g["nodes"])))})
    a = dict(itins[0], id="1a/1", branch="1a", stations=["WEST", "TEST"], segments=itins[0]["segments"][:2])
    b = dict(itins[1], id="1b/2", branch="1b", stations=["EAST", "TEST"], segments=itins[1]["segments"][:2])
    return g, [a, b], exits


def test_shared_terminus_unlisted_gets_no_hint():
    # Two sections end here and nothing says which platform each uses: no hint rather than a mixed one.
    g, itins, exits = two_section_terminus()
    lines, checks = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    assert lines == {}
    assert len(checks["skipped"]) == 2 and all("two sections" in s for s in checks["skipped"])


def test_shared_terminus_uses_each_sections_own_platform(monkeypatch):
    g, itins, exits = two_section_terminus()
    monkeypatch.setitem(B.SECTION_PLATFORMS, "TEST", {"1a": ["P1"], "1b": ["P2"]})
    lines, checks = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    a, b = lines["1"]["1a/1"], lines["1"]["1b/2"]
    assert a["platforms"] == ["P1"] and b["platforms"] == ["P2"]
    assert a["platforms_combined"] == b["platforms_combined"] == "min"  # not the terminus "mean"
    assert any("shared terminus" in f for f in a["flags"])
    # From the west the stairs (east end) are at the front; from the east, at the rear.
    assert a["targets"]["exit:Street"]["zone"] == "front" and b["targets"]["exit:Street"]["zone"] == "rear"


@pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")
def test_estadio_metropolitano_per_section_faces():
    # The terminus of Line 7 (CRTM 7a, from Pitis) and 7B (7b, from Hospital del Henares): each section's arrivals
    # use only their own face of the central platform (scripts/authored/estadio-metropolitano.json).
    st = carriage.table()["stations"]["ESTADIO METROPOLITANO"]["7"]
    assert st["7a/2"]["platforms"] == ["L7-C"] and st["7b/1"]["platforms"] == ["L7B-C"]
    assert st["7a/2"]["train"]["cars"] == 6 and st["7b/1"]["train"]["cars"] == 3
    for d in ("7a/2", "7b/1"):
        assert st[d]["platforms_combined"] == "min" and not any("mean over" in f for f in st[d]["flags"])
    assert carriage.hint_for_ride("7", "LAS MUSAS", "ESTADIO METROPOLITANO", "exit:Estadio Metropolitano")["direction"] == "7a/2"
    assert carriage.hint_for_ride("7", "SAN FERNANDO", "ESTADIO METROPOLITANO", "exit:Estadio Metropolitano")["direction"] == "7b/1"
    assert "ESTADIO METROPOLITANO" not in carriage.table()["estimates"]


@pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")
def test_puerta_de_arganda_per_section_faces():
    # The terminus of Line 9 (CRTM 9A, from Paco de Lucia) and the Arganda section (9B, from Arganda del Rey, short
    # trains): 9A's trains use their own terminus track (side platform L9-S and the central platform's north-east face
    # L9-C), 9B's only the central platform's south-west face (scripts/authored/puerta-de-arganda.json).
    assert B.SECTION_PLATFORMS["PUERTA DE ARGANDA"] == {"9A": ["L9-S", "L9-C"], "9B": ["L9B-C"]}
    st = carriage.table()["stations"]["PUERTA DE ARGANDA"]["9"]
    assert set(st) == {"9A/1", "9B/2"}  # the arrivals: from Paco de Lucia, and from Arganda del Rey
    assert st["9A/1"]["platforms"] and set(st["9A/1"]["platforms"]) <= {"L9-S", "L9-C"}
    assert st["9B/2"]["platforms"] == ["L9B-C"]
    assert st["9A/1"]["train"]["cars"] == 6 and st["9B/2"]["train"]["cars"] == 3
    assert all(any("shared terminus" in f for f in st[d]["flags"]) for d in st)
    assert carriage.hint_for_ride("9", "VICALVARO", "PUERTA DE ARGANDA", "exit:Terminal de Autobuses")["direction"] == "9A/1"
    assert carriage.hint_for_ride("9", "RIVAS URBANIZACIONES", "PUERTA DE ARGANDA", "exit:Terminal de Autobuses",
                                  include_weak=True)["direction"] == "9B/2"
    assert "PUERTA DE ARGANDA" not in carriage.table()["estimates"]
    # Both CRTM names of the bus terminal door get the drawing's entrance (build_exit_times.EXIT_ALIASES).
    assert carriage.hint_for_ride("9", "VICALVARO", "PUERTA DE ARGANDA", "exit:Terminal Autobús - RENFE")["direction"] == "9A/1"
    assert not any(t.startswith("exit:Ascensor no acceso") or t.startswith("exit:Correspondencia")
                   for part in ("stations", "estimates") for s in carriage.table()[part].values()
                   for d in s.values() for e in d.values() for t in e["targets"])


def test_no_hints_station_gets_neither_graph_rows_nor_an_estimate(monkeypatch):
    # San Nicasio (Line 12 batch): its drawing's platforms may point the wrong way, so NO_HINTS keeps it out of the
    # table altogether. Without the exclusion its graph would give rows, and without a graph CRTM would give it
    # estimated rows: the exclusion stops both.
    import build_exit_times
    assert "SAN NICASIO" in build_exit_times.GRAPHS and "SAN NICASIO" in B.NO_HINTS
    monkeypatch.setattr(build_exit_times, "GRAPHS", {"SAN NICASIO": build_exit_times.GRAPHS["SAN NICASIO"]})
    table, _ = B.build(quiet=True)
    assert "SAN NICASIO" not in table["stations"] and "SAN NICASIO" not in table["estimates"]
    assert table["checks"]["SAN NICASIO"]["skipped"][0].startswith("no hints:")
    no_graph, _, _ = B.estimates(set(), B.itineraries(), {})
    assert "SAN NICASIO" in no_graph  # what the exclusion stops on the estimate side
    monkeypatch.setattr(B, "NO_HINTS", {})
    monkeypatch.setattr(B, "estimates", lambda *a, **k: ({}, {}, []))
    unexcluded, _ = B.build(quiet=True)
    assert unexcluded["stations"]["SAN NICASIO"]["12"]  # what it stops on the graph side


@pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")
def test_shipped_table_has_no_san_nicasio_hints():
    t = carriage.table()
    assert "SAN NICASIO" not in t["stations"] and "SAN NICASIO" not in t["estimates"]
    assert carriage.hint_for_ride("12", "LEGANES CENTRAL", "SAN NICASIO", "exit:La Encina", include_weak=True) is None


def test_no_graph_fallback(monkeypatch, tmp_path):
    assert carriage.hint("BANCO DE ESPANA", "2", "CUATRO CAMINOS", "line:1") is None  # no walking graph
    assert carriage.hint("NOT A STATION", "1", "X", "exit:Y") is None
    monkeypatch.setattr(carriage, "TABLE", tmp_path / "missing.json")
    carriage.table.cache_clear()
    try:
        assert carriage.hint("MONCLOA", "6", "ARGUELLES", "line:3") is None
    finally:
        carriage.table.cache_clear()


needs_table = pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")


@needs_table
def test_lookup_on_the_real_table():
    h = carriage.hint("MONCLOA", "6", "ARGUELLES", "line:3")
    assert h and h["direction"] == "6-1/1" and h["zone"] == "front" and h["saving_s"] >= carriage.table()["min_saving_s"]
    # Names, accents and case don't matter; any downstream station names the direction.
    assert carriage.hint("Moncloa", "6", "Príncipe Pío", "line:3")["direction"] == "6-1/1"
    assert carriage.hint("MONCLOA", "6", "CIUDAD UNIVERSITARIA", "line:3")["direction"] == "6-2/1"
    assert carriage.hint("MONCLOA", "6", "ARGUELLES", "line:9") is None  # no such change here
    assert carriage.hint("MONCLOA", "4", "ARGUELLES", "line:3") is None  # no such line here
    # Getting off at a terminus: "towards" is the station itself; which platform the train uses is unknown.
    end = carriage.hint("MONCLOA", "3", "MONCLOA", "line:6", include_weak=True)
    assert end["direction"] == "3/1" and end["flags"] and set(end["per_platform_best"]) == {"L3-low", "L3-high"}
    assert carriage.ride_direction("6", "PRINCIPE PIO", "MONCLOA") == "6-2/1"
    assert carriage.hint_for_ride("6", "CUATRO CAMINOS", "MONCLOA", "line:3")["direction"] == "6-1/1"


@needs_table
def test_real_table_is_consistent():
    t = carriage.table()
    rows = [r for s in t["stations"].values() for d in s.values() for e in d.values() for r in e["targets"].values()]
    assert len(rows) > 500
    for r in rows:
        assert 0 <= r["position"] <= 1 and r["good_range"][0] <= r["position"] <= r["good_range"][1]
        assert r["seconds_best"] <= r["seconds_average"] <= r["seconds_worst"]
        assert not r["advise"] or r["saving_s"] >= t["min_saving_s"] - 0.5  # saving_s is rounded
        assert not (r["advise"] and r.get("platforms_agree") is False)


def test_rebuilt_graph_matches_stored_routes():
    # The stored graph keeps points, not links: the rebuilt links must give the stored route times.
    g = json.loads((ROOT / "frontend/lab/sol.graph.json").read_text())
    X, kinds, adj = B.rebuild(g)
    radj = B.reverse(adj)
    plats = {p["id"]: p["nodes"] for p in g["platforms"]}
    checked = 0
    for r in g["routes"]:
        if r["from"] in plats and r["to"] in plats and r["no_lift"]:
            T, _ = B.times_to(radj, plats[r["to"]], lifts=False)
            assert math.isclose(T[plats[r["from"]]].min(), r["no_lift"]["grid_seconds"], abs_tol=1.5)
            checked += 1
    assert checked >= 10


def test_train_sizes_match_the_published_compositions():
    # es.wikipedia "Metro de Madrid" (line table, composition) and en.wikipedia "Madrid Metro" (2026-10-27 audit).
    cars = {line: c for line, (c, _, _) in B.TRAINS.items()}
    assert cars == {"1": 6, "2": 4, "3": 6, "4": 4, "5": 6, "R": 4, "6": 6, "7": 6, "8": 4, "9": 6, "10": 6, "11": 3, "12": 3}
    assert {line for line, (_, _, fills) in B.TRAINS.items() if not fills} == {"8", "11", "12"}


def test_unknown_placement_gives_no_advice():
    # The same platform drawn 150 m long (a corridor taken in), stairs leaving from its middle: a 6-car train
    # (88 m) could stop anywhere along it, so neither the car nor the zone for the stairs is known.
    g, itins, exits = synthetic_station()
    nodes, kinds = g["nodes"], g["node_kind"]
    plat = list(g["platforms"][0]["nodes"])
    for x in range(-30, 0):
        for z in range(4):
            plat.append(len(nodes)); nodes.append([float(x), float(z), -10.0]); kinds.append("floor")
    for x in range(91, 121):
        for z in range(4):
            plat.append(len(nodes)); nodes.append([float(x), float(z), -10.0]); kinds.append("floor")
    g["platforms"][0]["nodes"] = plat
    # Move the stairs and the exit to the middle of the platform, across it (the stairs run south from z = 4).
    first = kinds.index("stairs")
    for k in range(28):
        nodes[first + k] = [45.0, 4 + 0.5 * (k + 1), -10 + 10 * (k + 1) / 28]
    street = g["entrances"][0]["nodes"]
    for j, i in enumerate(street):
        nodes[i] = [44.0 + j % 3, 19.0 + j // 3, 0.0]
    g["entrances"][0]["centre"] = [45.0, 19.5]
    exits = [{"name": "Street", "lon": 45 / KX, "lat": -19.5 / 110_540}]
    lines, _ = B.station_hints("TEST", g, (0.0, 0.0), exits, {"1"}, itins, {})
    row = lines["1"]["1/1"]["targets"]["exit:Street"]
    assert row["placement"]["slide_m"] > 50
    assert not row["placement"]["zone_holds"] and not row["advise"] and row["car"] is None


def test_placement_kept_when_the_end_car_wins_anywhere(synthetic):
    # Stairs beyond the platform's end: whatever the placement, the end car is best, so the car is named.
    row = synthetic["1"]["1/1"]["targets"]["exit:Street"]
    assert row["placement"]["car_holds"] and row["placement"]["zone_holds"]


@needs_table
def test_real_table_names_only_what_holds():
    t = carriage.table()
    for key, lines in t["stations"].items():
        for line, dirs in lines.items():
            for e in dirs.values():
                assert e["geometry_source"] in ("model", "drawing")
                assert e["train"]["cars"] == B.TRAINS[line][0] or e["branch"] in B.BRANCH_TRAINS
                for r in e["targets"].values():
                    assert not r["advise"] or r["placement"]["zone_holds"]
                    assert r["car"] is None or (r["placement"]["car_holds"] and line not in ("8", "11", "12"))
    assert any(f.startswith("layout") for d in t["stations"]["SOL"].values() for e in d.values() for f in e["flags"])
