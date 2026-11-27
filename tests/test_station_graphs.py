import json
from pathlib import Path

import pytest

LAB = Path(__file__).resolve().parent.parent / "frontend/lab"
GRAPHS = sorted(LAB.glob("*.graph.json"))


def test_graphs_found():
    assert len(GRAPHS) >= 21


@pytest.mark.parametrize("path", GRAPHS, ids=lambda p: p.name)
def test_every_platform_reachable_without_lifts(path):
    # Gran Vía once had a Line 5 platform reachable only by lift: both stair links snapped to the other one.
    g = json.loads(path.read_text())
    routes = {(r["from"], r["to"]): r for r in g["routes"]}
    stairs_exits = [e["id"] for e in g["entrances"] if not e["lift"]]
    lift_only = [p["id"] for p in g["platforms"]
                 if not any(routes.get((p["id"], e)) and routes[(p["id"], e)]["no_lift"] for e in stairs_exits)]
    assert not lift_only, lift_only


@pytest.mark.parametrize("path", GRAPHS, ids=lambda p: p.name)
def test_every_line_change_possible_without_lifts(path):
    # The router's line-change times (scripts/build_exit_times.py) are walks without lifts.
    g = json.loads(path.read_text())
    line = {p["id"]: p["line"] for p in g["platforms"]}
    walkable = {(line[r["from"]], line[r["to"]]) for r in g["routes"] if r["from"] in line and r["to"] in line and r["no_lift"]}
    lines = sorted(set(line.values()))
    lift_only = [(a, b) for a in lines for b in lines if a != b and (a, b) not in walkable]
    assert not lift_only, lift_only
