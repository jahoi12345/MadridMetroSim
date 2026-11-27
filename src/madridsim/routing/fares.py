"""What an itinerary costs: adult single tickets under the CRTM's (and Renfe's) current fares, and which Abono
Transporte zone covers it. The prices live in fares.json (with their sources and the date they were checked), so
updating them is a data change.

Tickets, by how a trip is paid:
- Metro family (Metro, ML1, ML2, ML3): one ticket per entry, i.e. per run of rides joined by changes inside a
  station (a change through the street is a new entry). Its kind depends on what the entry touches:
  only Zone A Metro and ML1: the Zone A single (flat 1.50 from 2026-10-01; before, 1.50 up to 5 stations, +0.10
  per station, 2.00 from 10); only MetroNorte/Este/Sur (Metro outside Zone A): 1.50; only TFM (Line 9 past
  Puerta de Arganda): 2.00; only Metro Ligero Oeste (ML2, ML3): 2.00; any mix: the combined ticket, 3.00. Plus
  the airport supplement (3.00) when an entry starts or ends at an airport Metro station.
- Parla tram (ML4): its own single.
- EMT bus: a single per bus (1.50), or a TransBus (1.80, every change within an hour) when that is cheaper; the
  airport express (203) costs 5.00 and isn't covered by the Abono.
- Cercanías: a Renfe single per entry, by the number of zones travelled. Renfe's zones are counted here from the
  CRTM rings of the stations (A, B1, B2, ...; through central Madrid both sides count), an estimate.

The Abono Transporte for zone Z covers every Metro, Metro Ligero, EMT (bar the airport express) and Cercanías
ride within Z and the zones inside it, with no supplement; `abono_zone` is the smallest one covering the trip.
"""

from __future__ import annotations

import csv
import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from madridsim import config
from madridsim.i18n import tr

DATA = Path(__file__).with_name("fares.json")


@lru_cache(maxsize=1)
def tables() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _ring(zone: str | None) -> int:
    rings = tables()["zone_rings"]
    return rings.index(zone) if zone in rings else 0


@lru_cache(maxsize=1)
def _gtfs_zones() -> tuple[dict, dict]:
    """(Metro station key -> CRTM zone, Metro Ligero model stop id "L:<gtfs id>" -> zone), from the GTFS."""
    from madridsim.gtfs.network import station_key

    metro, ml = {}, {}
    for feed, out in (("metro", metro), ("metro_ligero", ml)):
        path = config.GTFS_DIR / feed / "stops.txt"
        if not path.exists():
            continue
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("location_type", "0") not in ("0", "") or not r.get("zone_id"):
                    continue
                if feed == "metro":
                    out.setdefault(station_key("metro", r["stop_name"]), r["zone_id"])
                else:
                    out[f"L:{r['stop_id']}"] = r["zone_id"]
    return metro, ml


def _metro_key(stop_id: str) -> str:
    return stop_id[2:].split("|", 1)[0] if stop_id.startswith("M:") else stop_id


def stop_zone(leg_mode: str, stop_id: str, stop_name: str | None = None) -> tuple[str, bool]:
    """(CRTM zone, known) of a stop the plan uses; unknown stops are taken as Zone A."""
    metro, ml = _gtfs_zones()
    if leg_mode == "metro":
        z = metro.get(_metro_key(stop_id))
    elif leg_mode == "metro_ligero":
        z = ml.get(stop_id)
    elif leg_mode == "cercanias":
        z = tables()["cercanias"]["station_zones"].get(stop_name or "")
    else:  # EMT: every stop is in the city of Madrid
        return "A", True
    return (z, True) if z else ("A", False)


def metro_zone_a_price(day: date, stations: int) -> float:
    """The Zone A single on `day` for a trip of `stations` stops."""
    for p in tables()["metro_zone_a"]["periods"]:  # newest first
        if day.isoformat() >= p["from"]:
            if "flat" in p:
                return p["flat"]
            return round(min(p["from_10"], p["up_to_5"] + max(0, stations - 5) * p["per_station_6_to_9"]), 2)
    p = tables()["metro_zone_a"]["periods"][-1]
    return p.get("flat") or p["up_to_5"]


def _entries(legs: list[dict]) -> list[list[int]]:
    """Ride indexes grouped into paid entries: rides of one fare family joined by changes inside a station."""
    family = lambda l: ("metro" if l["mode"] == "metro" or (l["mode"] == "metro_ligero" and l["line"] != "ML4")  # noqa: E731
                        else "parla" if l["mode"] == "metro_ligero" else l["mode"])
    out, cur, prev, inside = [], [], None, False
    for i, l in enumerate(legs):
        if l["type"] == "transfer":
            inside = l.get("kind") == "interchange"
            continue
        if l["type"] != "ride":
            inside = False
            continue
        f = family(l)
        if cur and prev == f and inside and f != "emt":
            cur.append(i)
        else:
            if cur:
                out.append(cur)
            cur = [i]
        prev, inside = f, True  # a next ride with no change leg between boards at the same stop
    if cur:
        out.append(cur)
    return out


def _metro_kind(rides: list[dict]) -> str:
    tfm = tables()["tfm_single"]
    tfm_side = set(tfm["stations"]) | {tfm["boundary"]}
    kinds = set()
    for l in rides:
        if l["mode"] == "metro_ligero":
            kinds.add("mlo" if l["line"] in tables()["mlo_single"]["lines"] else "A")
            continue
        ends = {_metro_key(l["from_stop"]), _metro_key(l["to_stop"])}
        if l["line"] == "9" and ends <= tfm_side and ends & set(tfm["stations"]):
            kinds.add("tfm")
            continue
        for sid in (l["from_stop"], l["to_stop"]):
            kinds.add("A" if stop_zone("metro", sid)[0] == "A" else "B")
    return next(iter(kinds)) if len(kinds) == 1 else "combinado"


def _ride_stop_names(model, leg: dict) -> list[str]:
    """The names of the stops a Cercanías ride calls at, board to alight (just the two ends without a model)."""
    if model is not None:
        for ri, pos in model.routes_by_stop.get(leg["from_stop"], ()):
            r = model.routes[ri]
            if r.mode == leg["mode"] and r.line == leg["line"] and leg["to_stop"] in r.stops[pos + 1:]:
                j = r.stops.index(leg["to_stop"], pos + 1)
                return [model.stops[s].name for s in r.stops[pos:j + 1] if s in model.stops]
    return [leg["from"], leg["to"]]


def cercanias_zones(names: list[str]) -> tuple[int, bool]:
    """(zones travelled, all stations known) along a Cercanías trip's stops: the rings from one end to the other,
    through Zone A when it passes there with both ends outside it."""
    known = True
    rings = []
    for n in names:
        z = tables()["cercanias"]["station_zones"].get(n)
        known &= z is not None
        rings.append(_ring(z))
    a, b = rings[0], rings[-1]
    through_a = a > 0 and b > 0 and 0 in rings[1:-1]
    n = a + b + 1 if through_a else abs(a - b) + 1
    return min(n, 7), known


def price(it: dict, model=None) -> dict | None:
    """The itinerary's fare: {total, currency, tickets: [{what, price, rides}], abono_zone, abono_covers,
    abono_price, estimated}; None for a walk."""
    legs = it["legs"]
    rides = [i for i, l in enumerate(legs) if l["type"] == "ride"]
    bikes = [i for i, l in enumerate(legs) if l.get("kind") == "bike"]
    if not rides and not bikes:
        return None
    t = tables()
    day = datetime.fromtimestamp(legs[(rides or bikes)[0]]["depart"]).date()
    tickets, estimated, ring_max, excludes = [], False, 0, []
    for i in bikes:  # BiciMAD (routing/bicimad.py bike legs): its own fare, by 30-minute fractions
        tickets.append({"what": tr("BiciMAD bike (pay per use)", "Bici BiciMAD (pago por uso)"),
                        "price": bike_price(legs[i]), "rides": [i]})
        excludes.append("bicimad")
    emt_singles = []
    for entry in _entries(legs):
        ls = [legs[i] for i in entry]
        mode = ls[0]["mode"]
        if mode == "emt":
            l = ls[0]
            if l["line"] in t["emt"]["free_lines"]["lines"]:
                tickets.append({"what": tr(f"Bus {l['line']} (free, replaces Line 6)", f"Autobús {l['line']} (gratuito, sustituye a la línea 6)"),
                                "price": 0.0, "rides": entry})
            elif l["line"] in t["emt"]["airport_express"]["lines"]:
                excludes.append("airport_express")
                tickets.append({"what": tr(f"Airport express bus {l['line']}", f"Autobús exprés aeropuerto {l['line']}"),
                                "price": t["emt"]["airport_express"]["price"], "rides": entry})
            else:
                emt_singles.append(entry[0])
            continue
        for l in ls:
            for sid, name in ((l["from_stop"], l["from"]), (l["to_stop"], l["to"])):
                z, ok = stop_zone(l["mode"], sid, name)
                estimated |= not ok
                ring_max = max(ring_max, _ring(z))
        if mode == "cercanias":
            names = []
            for l in ls:
                names += _ride_stop_names(model, l)[(1 if names else 0):]
            n, ok = cercanias_zones(names)
            estimated |= not ok
            tickets.append({"what": tr(f"Cercanías single, {n} zone{'s' if n > 1 else ''}",
                                       f"Cercanías sencillo, {n} zona{'s' if n > 1 else ''}"),
                            "price": t["cercanias"]["by_zones"][str(n)], "rides": entry, "zones": n})
        elif ls[0]["line"] in t["parla_tram_single"]["lines"]:
            tickets.append({"what": tr("Parla tram single", "Sencillo Tranvía de Parla"),
                            "price": t["parla_tram_single"]["price"], "rides": entry})
        else:
            kind = _metro_kind(ls)
            if kind == "A":
                stations = sum(l.get("stops", 0) for l in ls)
                p = metro_zone_a_price(day, stations)
                what = tr("Metro Zone A single", "Sencillo Metro Zona A")
            elif kind == "B":
                p, what = t["metro_b_single"]["price"], tr("MetroNorte / Este / Sur single", "Sencillo MetroNorte / Este / Sur")
            elif kind == "tfm":
                p, what = t["tfm_single"]["price"], tr("TFM single (Line 9 to Arganda)", "Sencillo TFM (Línea 9 a Arganda)")
            elif kind == "mlo":
                p, what = t["mlo_single"]["price"], tr("Metro Ligero Oeste single", "Sencillo Metro Ligero Oeste")
            else:
                p, what = t["combinado"]["price"], tr("Metro combined ticket", "Billete combinado Metro")
            tickets.append({"what": what, "price": p, "rides": entry, "kind": kind})
            airport = set(t["airport_supplement"]["stations"])
            if any(_metro_key(s) in airport for l in ls if l["mode"] == "metro" for s in (l["from_stop"], l["to_stop"])):
                tickets.append({"what": tr("Airport supplement", "Suplemento aeropuerto"),
                                "price": t["airport_supplement"]["price"], "rides": entry})
    if emt_singles:
        singles = len(emt_singles) * t["emt"]["single"]
        tb = t["emt"]["transbus"]
        span = legs[emt_singles[-1]]["depart"] - legs[emt_singles[0]]["depart"]
        if len(emt_singles) > 1 and span <= tb["window_min"] * 60 and tb["price"] < singles:
            tickets.append({"what": tr("EMT TransBus (app): bus changes within an hour",
                                       "TransBus EMT (app): transbordos de autobús en una hora"),
                            "price": tb["price"], "rides": emt_singles})
        else:
            tickets += [{"what": tr("EMT bus single", "Sencillo autobús EMT"), "price": t["emt"]["single"], "rides": [i]}
                        for i in emt_singles]
    tickets.sort(key=lambda k: k["rides"][0])
    zone = t["zone_rings"][ring_max] if rides else None
    # abono_excludes: what the Abono Transporte doesn't cover ("bicimad", "airport_express"); abono_covers: all of it
    return {"total": round(sum(k["price"] for k in tickets), 2), "currency": t["currency"], "tickets": tickets,
            "abono_zone": zone, "abono_covers": not excludes, "abono_excludes": sorted(set(excludes)),
            "abono_price": t["abono_30"].get(zone) if zone else None, "estimated": estimated}


def bike_price(leg: dict) -> float:
    """A BiciMAD ride's price for its duration (basic contract: 0.50 per each of the first two half hours, then 3.00)."""
    b = tables()["bicimad"]
    minutes = max(1.0, (leg.get("seconds") or (leg.get("arrive", 0) - leg.get("depart", 0))) / 60)
    n = -(-minutes // b["fractions_min"])  # fractions started
    return round(b["first"] + (b["second"] if n >= 2 else 0) + max(0, n - 2) * b["after"], 2)


def annotate(it: dict, model=None) -> dict:
    """Set it["fare"] (see `price`); a walk-only option costs nothing."""
    f = price(it, model)
    it["fare"] = f if f else {"total": 0.0, "currency": tables()["currency"], "tickets": [], "abono_zone": None,
                              "abono_covers": True, "abono_excludes": [], "abono_price": None, "estimated": False}
    return it


def note() -> str:
    """The plan's assumption about fares."""
    return tr(f"Prices are adult single tickets at the CRTM's 2026 fares (checked {tables()['checked']}); Cercanías "
              "zones are estimated from the CRTM zones, and an Abono Transporte for the zone shown covers the trip",
              f"Los precios son billetes sencillos de adulto con las tarifas 2026 del CRTM (revisadas el "
              f"{tables()['checked']}); las zonas de Cercanías se estiman con las zonas del CRTM, y un Abono "
              "Transporte de la zona indicada cubre el viaje")
