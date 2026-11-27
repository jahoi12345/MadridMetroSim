"""Exits whose CRTM point is the street address, not the door (network.EXIT_COORDS): the router's exits and
build_exit_times.py's CRTM exits are moved to the door, and the stations' walking graphs time them from there."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

# The overridden exits and their stations' walking graphs (lab slug).
GRAPH_SLUG = {"RIVAS FUTURA": "rivas-futura", "SAN CIPRIANO": "san-cipriano", "MONTECARMELO": "montecarmelo",
              "MANUEL DE FALLA": "manuel-de-falla",
              "REYES CATOLICOS": "reyes-catolicos"}


def _crtm_point(station: str, name: str) -> tuple[float, float]:
    """CRTM's own (lat, lon) for an access, from the layer."""
    from madridsim import config
    from madridsim.gtfs.network import load_network, station_key
    net = load_network()
    layers = config.LAYERS_DIR
    codes = {f["properties"]["CODIGOESTACION"] for f in json.loads((layers / "metro_estaciones.geojson").read_text())["features"]
             if f["properties"].get("DENOMINACION") and station_key("metro", f["properties"]["DENOMINACION"]) == station}
    assert station in net.stations and codes
    for f in json.loads((layers / "metro_accesos.geojson").read_text())["features"]:
        p = f["properties"]
        if p["CODIGOESTACION"] in codes and p.get("DENOMINACION") == name:
            lon, lat = f["geometry"]["coordinates"][:2]
            return lat, lon
    raise AssertionError(f"{station} {name} not in the CRTM layer")


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot((a[0] - b[0]) * 110_540, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


def test_overrides_name_real_crtm_exits_far_from_crtm_point():
    from madridsim.gtfs.network import EXIT_COORDS
    assert {(k, n) for k, d in EXIT_COORDS.items() for n in d} >= {
        ("RIVAS FUTURA", "Marie Curie"), ("RIVAS FUTURA", "Ascensor exterior"),
        ("SAN CIPRIANO", "San Cipriano, pares"), ("SAN CIPRIANO", "San Cipriano, impares")}
    for key, by_name in EXIT_COORDS.items():
        for name, (lat, lon, source) in by_name.items():
            # else no override is needed (Santiago Bernabéu's Castellana impares: an address point 37 m off its door)
            assert source and _metres((lat, lon), _crtm_point(key, name)) > 25


def test_load_exits_applies_the_override():
    from madridsim.gtfs.network import EXIT_COORDS, load_exits
    exits = load_exits()[0]
    for key, by_name in EXIT_COORDS.items():
        for name, (lat, lon, source) in by_name.items():
            got = [e for e in exits if e["station_key"] == key and e["name"] == name]
            assert len(got) == 1, (key, name)
            assert (got[0]["lat"], got[0]["lon"]) == (lat, lon) and got[0]["coord_source"] == source
    # Everything else keeps CRTM's point.
    other = next(e for e in exits if e["station_key"] == "RIVAS FUTURA" and e["name"] == "Concepción Arenal")
    assert other["coord_source"] == "crtm"
    assert _metres((other["lat"], other["lon"]), _crtm_point("RIVAS FUTURA", "Concepción Arenal")) < 0.01


def test_build_exit_times_uses_the_door_and_the_graph_times_it():
    """build_exit_times.py's CRTM exits are at the doors, and each overridden exit matches its station's walking
    graph entrance, with a plausible door-to-platform time on every platform (the stations are 14-18 m deep)."""
    import build_exit_times as bet
    from madridsim.gtfs.network import EXIT_COORDS
    crtm = bet.crtm_stations()
    for key, by_name in EXIT_COORDS.items():
        slug = GRAPH_SLUG.get(key) or bet.GRAPHS[key][0]
        gf = bet.LAB / f"{slug}.authored.graph.json"
        if not gf.exists():
            pytest.skip(f"no walking graph for {key}")
        g = json.loads(gf.read_text())
        st = json.loads((bet.LAB / f"{slug}.json").read_text())
        xy = bet.local(st["origin"][1], st["origin"][0])
        routes = {(r["from"], r["to"]): r for r in g["routes"]}
        for name, (lat, lon, _) in by_name.items():
            ex = next(e for e in crtm[key]["exits"] if e["name"] == name)
            assert (ex["lat"], ex["lon"]) == (lat, lon)
            ge = bet.graph_entrance(key, ex, g["entrances"], xy)
            assert ge is not None, (key, name)
            mode = "any" if ge["lift"] else "no_lift"
            for p in g["platforms"]:
                r = routes[(p["id"], ge["id"])][mode]
                assert r is not None and 60 <= r["seconds"] <= 240, (key, name, p["id"], r and r["seconds"])
