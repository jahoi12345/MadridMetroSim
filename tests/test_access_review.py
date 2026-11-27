"""The 11 Nov 2026 review of CRTM accesses that are no street entrance (network.INTERNAL_BY_STATION) and the
per-section exit times at a terminus two sections of a line share (build_exit_times.section_faces)."""

import importlib
import json
import sys
from pathlib import Path

import pytest

from madridsim.gtfs import network
from madridsim.gtfs.network import INTERNAL_BY_STATION, internal_access, load_exits

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
E = importlib.import_module("build_exit_times")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The exit table as build_exit_times.py builds it now (not the checked-in copy, which is rebuilt separately)."""
    out = tmp_path_factory.mktemp("exit_times") / "exit_times.json"
    E.main(out)
    return json.loads(out.read_text())["stations"]


def test_listed_accesses_are_internal_only_at_their_station_and_level():
    assert internal_access("Autobuses", "PLAZA ELIPTICA")
    assert not internal_access("Autobuses")  # the name alone says nothing
    assert not internal_access("Autobuses", "AVENIDA DE AMERICA")
    # Sol has a "RENFE" at the street (Renfe's entrance on the square) and one at -1 into the Cercanias hall.
    assert internal_access("RENFE", "SOL", -1) and internal_access("RENFE", "SOL", "-1")
    assert not internal_access("RENFE", "SOL", 0) and not internal_access("RENFE", "SOL", "0")
    # Colonia Jardin: the street lift stays, the lift at -2 inside goes.
    assert internal_access("Ascensor", "COLONIA JARDIN", "-2") and not internal_access("Ascensor", "COLONIA JARDIN", "0")
    # The name patterns still apply everywhere.
    assert internal_access("Correspondencia RENFE", "SOL", 0) and internal_access("Ascensor no acceso independiente")


def test_every_listed_access_exists_in_crtm():
    # A renamed or retired CRTM access would leave a dead entry: each one must match an access of its station.
    keys = {st.name: st.key for st in network.load_network().stations.values()}  # rejected rows carry the name
    found = {(keys.get(r["station"]), (r["exit"] or "").strip()) for r in load_exits()[1] if r.get("internal")}
    missing = [(k, n) for k, names in INTERNAL_BY_STATION.items() for n in names if (k, n) not in found]
    assert not missing, missing


def test_reviewed_accesses_are_no_street_exits():
    street = {(e["station_key"], e["name"]) for e in load_exits()[0]}
    for key, names in INTERNAL_BY_STATION.items():
        for name, level in names.items():
            if level is None:
                assert (key, name) not in street, (key, name)
    # Kept: street doors of the same buildings, and accesses whose way from the street a walking graph draws.
    for kept in [("SOL", "RENFE"),  # Renfe's entrance on the square, level 0
                 ("COLONIA JARDIN", "Ascensor"),  # the street lift
                 ("PLAZA ELIPTICA", "Acceso intercambiador"),  # the interchange's own street door
                 ("PLAZA DE CASTILLA", "Intercambiador"),
                 ("PITIS", "RENFE"),  # the Gloria Fuertes stairs into Renfe's free underpass (pitis graph)
                 ("EMBAJADORES", "Acceso RENFE Embajadores"),
                 ("NUEVOS MINISTERIOS", "Centro Comercial"),  # outdoor stairs (OSM, surveyed)
                 ("MIGUEL HERNANDEZ", "Aparcamiento")]:  # level 0, from the footbridge
        assert kept in street, kept
    assert sum(1 for k, n in street if (k, n) == ("SOL", "RENFE")) == 1


def test_exit_table_leaves_out_the_reviewed_accesses(built):
    for key, names in INTERNAL_BY_STATION.items():
        rows = {r["exit"] for rs in built[key]["lines"].values() for r in rs}
        for name, level in names.items():
            if level is None:
                assert name not in rows, (key, name)
    sol = [r for r in built["SOL"]["lines"]["1"] if r["exit"] == "RENFE"]
    assert len(sol) == 1 and sol[0]["source"] == "graph"  # only the street one, on Albert's model
    # Every station and line keeps a street exit.
    assert all(rows for t in built.values() for rows in t["lines"].values())
    # A lift inside (Gran Via's at -4, Colonia Jardin's at -2) is no step-free way in from the street.
    assert built["GRAN VIA"]["crtm_accessible"] == 1 and built["COLONIA JARDIN"]["crtm_accessible"] == 1


def test_carriage_estimates_leave_out_the_reviewed_accesses():
    B = importlib.import_module("build_carriage_hints")
    layout, _ = B.crtm_layout()
    names = {k: {e["name"] for e in v["exits"]} for k, v in layout.items()}
    assert "Museo de Cera" not in names["COLON"] and "Renfe" not in names["VILLAVERDE ALTO"]
    assert "Aparcamiento" not in names["CIUDAD UNIVERSITARIA"] and "Valle de Tobalina" in names["VILLAVERDE ALTO"]


def test_shared_terminus_faces():
    assert E.section_faces("ESTADIO METROPOLITANO") == {"7": {"7a": ["L7-C"], "7b": ["L7B-C"]}}
    assert E.section_faces("PUERTA DE ARGANDA") == {"9": {"9A": ["L9-S", "L9-C"], "9B": ["L9B-C"]}}
    assert E.section_faces("SOL") == {}


def test_estadio_metropolitano_7b_exits_are_timed_from_the_7b_face(built):
    st = built["ESTADIO METROPOLITANO"]
    a = {r["exit"]: r for r in st["sections"]["7"]["7a"]}
    b = {r["exit"]: r for r in st["sections"]["7"]["7b"]}
    line = {r["exit"]: r for r in st["lines"]["7"]}
    assert set(a) == set(b) == set(line) == {"Estadio Metropolitano", "Estocolmo", "Ascensor"}
    assert all(r["source"] == "graph" for r in [*a.values(), *b.values()])
    # Line 7's face is the nearer one: the line's rows (nearest face of either) are its times.
    assert {n: r["seconds"] for n, r in a.items()} == {n: r["seconds"] for n, r in line.items()}
    # 7B's trains stop at the platform's south-west face, along its far half: about 27 s further from each exit.
    for name in a:
        assert 20 <= b[name]["seconds"] - a[name]["seconds"] <= 35, (name, a[name]["seconds"], b[name]["seconds"])
    # The graph's own platform-to-exit routes, rounded.
    g = json.loads((E.LAB / E.GRAPHS["ESTADIO METROPOLITANO"][1]).read_text())
    ent = {e["name"]: e["id"] for e in g["entrances"]}
    route = {(r["from"], r["to"]): r for r in g["routes"]}
    assert b["Estadio Metropolitano"]["seconds"] == round(route[("L7B-C", ent["Estadio Metropolitano"])]["no_lift"]["seconds"])
    # Step-free by the lift, from each face.
    assert a["Ascensor"]["stepfree"]["how"] == b["Ascensor"]["stepfree"]["how"] == "lift"
    assert b["Ascensor"]["stepfree"]["seconds"] > a["Ascensor"]["stepfree"]["seconds"]
    # Only shared termini get sections.
    assert {k for k, t in built.items() if "sections" in t} == {"ESTADIO METROPOLITANO", "PUERTA DE ARGANDA"}
    assert set(built["PUERTA DE ARGANDA"]["sections"]["9"]) == {"9A", "9B"}
