from datetime import datetime

import pytest

from madridsim import config
from madridsim.routing import fares

needs_gtfs = pytest.mark.skipif(not (config.GTFS_DIR / "metro" / "stops.txt").exists(), reason="needs downloaded GTFS")

NOV = datetime(2026, 11, 12, 10).timestamp()
SEP = datetime(2026, 9, 15, 10).timestamp()


def ride(mode, line, a, b, stops=3, t=NOV, fa=None, fb=None):
    return {"type": "ride", "mode": mode, "line": line, "from_stop": a, "to_stop": b, "from": fa or a, "to": fb or b,
            "stops": stops, "depart": t, "arrive": t + 600}


def walk(m=200):
    return {"type": "walk", "metres": m}


def change(kind="interchange"):
    return {"type": "transfer", "kind": kind}


def it(*legs):
    return {"legs": [walk(), *legs, walk()]}


def test_zone_a_single_is_flat_from_october_2026_and_by_stations_before():
    assert fares.metro_zone_a_price(datetime(2026, 11, 1).date(), 14) == 1.50
    before = datetime(2026, 9, 15).date()
    assert [fares.metro_zone_a_price(before, n) for n in (3, 5, 6, 7, 9, 10, 20)] == [1.5, 1.5, 1.6, 1.7, 1.9, 2.0, 2.0]


@needs_gtfs
def test_metro_changes_inside_a_station_are_one_ticket_a_street_walk_is_two():
    one = fares.price(it(ride("metro", "1", "M:SOL|1", "M:TRIBUNAL|1", 3), change(),
                         ride("metro", "10", "M:TRIBUNAL|10", "M:PLAZA DE CASTILLA|10", 5)))
    assert one["total"] == 1.50 and len(one["tickets"]) == 1 and one["abono_zone"] == "A"
    two = fares.price(it(ride("metro", "1", "M:SOL|1", "M:TRIBUNAL|1"), change("walk"),
                         ride("metro", "10", "M:TRIBUNAL|10", "M:PLAZA DE CASTILLA|10")))
    assert two["total"] == 3.00 and len(two["tickets"]) == 2
    # before the flat fare, 8 stations in one entry: 1.80
    old = fares.price(it(ride("metro", "1", "M:SOL|1", "M:TRIBUNAL|1", 3, SEP), change(),
                         ride("metro", "10", "M:TRIBUNAL|10", "M:PLAZA DE CASTILLA|10", 5, SEP)))
    assert old["total"] == 1.80


@needs_gtfs
def test_metrosur_combined_tfm_and_airport():
    sur = fares.price(it(ride("metro", "12", "M:GETAFE CENTRAL|12", "M:PUERTA DEL SUR|12")))
    assert sur["total"] == 1.50 and sur["abono_zone"] == "B1" and sur["tickets"][0]["kind"] == "B"
    mixed = fares.price(it(ride("metro", "12", "M:GETAFE CENTRAL|12", "M:PUERTA DEL SUR|12"), change(),
                           ride("metro", "10", "M:PUERTA DEL SUR|10", "M:PRINCIPE PIO|10")))
    assert mixed["total"] == 3.00 and mixed["tickets"][0]["kind"] == "combinado"
    tfm = fares.price(it(ride("metro", "9", "M:ARGANDA DEL REY|9", "M:PUERTA DE ARGANDA|9")))
    assert tfm["total"] == 2.00 and tfm["tickets"][0]["kind"] == "tfm" and tfm["abono_zone"] == "B3"
    tfm_on = fares.price(it(ride("metro", "9", "M:ARGANDA DEL REY|9", "M:PUERTA DE ARGANDA|9"), change(),
                            ride("metro", "9", "M:PUERTA DE ARGANDA|9", "M:VICALVARO|9")))
    assert tfm_on["total"] == 3.00
    air = fares.price(it(ride("metro", "8", "M:NUEVOS MINISTERIOS|8", "M:AEROPUERTO T 4|8")))
    assert air["total"] == 4.50 and [k["price"] for k in air["tickets"]] == [1.5, 3.0] and air["abono_covers"]


@needs_gtfs
def test_metro_ligero_lines():
    ml1 = fares.price(it(ride("metro", "1", "M:SOL|1", "M:PINAR DE CHAMARTIN|1"), change(),
                         ride("metro_ligero", "ML1", "L:par_10_1", "L:par_10_9")))
    assert ml1["total"] == 1.50 and not ml1["estimated"]
    mlo = fares.price(it(ride("metro_ligero", "ML3", "L:par_10_33", "L:par_10_24")))
    assert mlo["total"] == 2.00 and mlo["abono_zone"] == "B2"
    parla = fares.price(it(ride("metro_ligero", "ML4", "L:par_10_50", "L:par_10_60")))
    assert parla["total"] == 1.30


def test_buses_transbus_and_airport_express():
    two = fares.price(it(ride("emt", "27", "E:1", "E:2", t=NOV), change("walk"), ride("emt", "1", "E:3", "E:4", t=NOV + 1200)))
    assert two["total"] == 1.80 and "TransBus" in two["tickets"][0]["what"]
    apart = fares.price(it(ride("emt", "27", "E:1", "E:2", t=NOV), change("walk"), ride("emt", "1", "E:3", "E:4", t=NOV + 5400)))
    assert apart["total"] == 3.00
    night = fares.price(it(ride("emt", "N26", "E:1", "E:2")))
    assert night["total"] == 1.50 and night["abono_covers"]
    express = fares.price(it(ride("emt", "203", "E:1", "E:2")))
    assert express["total"] == 5.00 and not express["abono_covers"]


def test_cercanias_zones_from_the_crtm_rings():
    assert fares.cercanias_zones(["Madrid-Atocha Cercanías", "Alcalá de Henares"]) == (4, True)
    assert fares.cercanias_zones(["Getafe-Centro", "Madrid-Atocha Cercanías", "Alcobendas-San Sebastián de los Reyes"]) == (3, True)
    assert fares.cercanias_zones(["Getafe-Centro", "Getafe-Sector 3"]) == (1, True)
    assert fares.cercanias_zones(["Madrid-Atocha Cercanías", "Guadalajara"]) == (7, True)
    c = fares.price(it(ride("cercanias", "C2", "C:1", "C:2", fa="Madrid-Atocha Cercanías", fb="Alcalá de Henares")))
    assert c["total"] == 2.60 and c["abono_zone"] == "B3"
    # two Cercanías rides changing at the same stop are one ticket
    two = fares.price(it(ride("cercanias", "C4b", "C:1", "C:2", fa="Sol", fb="Madrid-Chamartín-Clara Campoamor"),
                         ride("cercanias", "C1", "C:2", "C:3", fa="Madrid-Chamartín-Clara Campoamor", fb="Madrid-Aeropuerto T4")))
    assert two["total"] == 1.70 and len(two["tickets"]) == 1


def test_walk_only_costs_nothing():
    w = fares.annotate({"legs": [walk(900)]})
    assert w["fare"]["total"] == 0 and w["fare"]["tickets"] == []


def test_the_data_file_names_its_sources():
    t = fares.tables()
    assert t["checked"] and all(v.startswith(("BOCM", "CRTM", "Renfe", "Cercan")) for v in t["sources"].values())
    for k in ("metro_zone_a", "combinado", "tfm_single", "mlo_single", "emt", "cercanias", "abono_30"):
        assert "_source" in t[k]


def test_bicimad_legs_are_priced_and_not_covered_by_the_abono():
    bike = {"type": "transfer", "kind": "bike", "mode": "bicimad", "seconds": 14 * 60, "depart": NOV, "arrive": NOV + 840}
    only = fares.price({"legs": [walk(), bike, walk()]})
    assert only["total"] == 0.50 and not only["abono_covers"] and only["abono_excludes"] == ["bicimad"]
    assert fares.bike_price({**bike, "seconds": 45 * 60}) == 1.00 and fares.bike_price({**bike, "seconds": 75 * 60}) == 4.00
    mixed = fares.price(it(ride("emt", "27", "E:1", "E:2"), bike))
    assert mixed["total"] == 2.00 and mixed["abono_zone"] == "A" and not mixed["abono_covers"]
