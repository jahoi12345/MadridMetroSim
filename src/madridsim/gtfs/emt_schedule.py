"""Scheduled gaps for EMT bus lines, from the EMT GTFS frequencies (data/gtfs/emt).

A frequency band's `headway_secs` is the line's gap in that direction. Many trips share one band and repeat
the same headway, so they are never added up: line 27 towards Plaza Castilla has over a hundred trips in a
midday band, all at 6 minutes, and buses there really do run about 6 minutes apart.

The API's `line` is the GTFS `route_short_name`, not the `route_id` (route 001 is line 1; the line called
001, Atocha-Moncloa, is route 361). A direction is the trip headsign, compared without case or accents.
"""

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache

from madridsim import config
from madridsim.gtfs.network import _hms, normalize

DEFAULT_COLOR, DEFAULT_TEXT_COLOR = "#0178BC", "#FFFFFF"  # EMT's blue, for lines not in routes.txt


def _rows(name: str):
    with open(config.GTFS_DIR / "emt" / name, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


@lru_cache(maxsize=1)
def load_bands() -> dict[str, dict[tuple[str, str], list[tuple[int, int, int]]]]:
    """service_id -> (route short name, normalized headsign) -> sorted [(start_s, end_s, headway_s)]."""
    if not (config.GTFS_DIR / "emt" / "frequencies.txt").exists():
        return {}
    short = {r["route_id"]: r["route_short_name"] for r in _rows("routes.txt")}
    trips = {t["trip_id"]: (t["service_id"], short.get(t["route_id"]), normalize(t["trip_headsign"]))
             for t in _rows("trips.txt")}
    bands: dict[str, dict[tuple[str, str], set]] = defaultdict(lambda: defaultdict(set))
    for f in _rows("frequencies.txt"):
        service, line, headsign = trips.get(f["trip_id"], (None, None, None))
        if line is not None:
            bands[service][(line, headsign)].add((_hms(f["start_time"]), _hms(f["end_time"]), int(f["headway_secs"])))
    return {service: {key: sorted(b) for key, b in by_key.items()} for service, by_key in bands.items()}


# EMT's API and its GTFS spell some headsigns differently ("ESTACION DE ATOCHA" / "Estacion Atocha", "BARRIO
# PEÑAGRANDE" / "Bo Penagrande"), so a destination that is not a headsign is matched by the words they share.
# Connectors are ignored, and so are words that only say what kind of place it is: sharing just "PLAZA" does not
# make "PLAZA ELIPTICA" the "PLAZA CASTILLA" direction.
_CONNECTORS = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "Y"}
_GENERIC = {"PLAZA", "PZA", "AVENIDA", "AVDA", "CALLE", "PASEO", "BARRIO", "BO", "ESTACION", "EST", "HOSPITAL", "H",
            "COLONIA", "COL", "PUERTA", "URB", "CENTRO", "METRO"}


def _words(text: str) -> set[str]:
    return {w for w in normalize(text).split() if w not in _CONNECTORS}


@lru_cache(maxsize=1)
def _headsigns() -> dict[str, set[str]]:
    """Line -> its normalized headsigns, from the bands."""
    out: dict[str, set[str]] = defaultdict(set)
    for by_key in load_bands().values():
        for line, headsign in by_key:
            out[line].add(headsign)
    return out


@lru_cache(maxsize=4096)
def _direction(line: str, destination: str) -> str | None:
    """The line's headsign that EMT's `destination` names: the same text, else the one sharing the most
    distinctive words, if one wins outright. None when nothing fits or two fit equally."""
    headsigns = _headsigns().get(line, set())
    key = normalize(destination)
    if key in headsigns:
        return key
    want = _words(key)
    scored = sorted(((len((want & _words(h)) - _GENERIC), h) for h in headsigns), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


@lru_cache(maxsize=64)
def _services_on(day: date) -> frozenset[str]:
    from madridsim.routing.model import active_services  # imported here: the router imports the GTFS layer

    return frozenset(active_services(config.GTFS_DIR / "emt", day))


def bus_scheduled_headway(line: str, destination: str | None, ts: float) -> int | None:
    """The scheduled gap in seconds for EMT `line` towards `destination` at local timestamp `ts`, or None.
    Before 04:00 it is still the previous service day, whose bands run past 24:00."""
    dt = datetime.fromtimestamp(ts)
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    day = dt.date()
    if dt.hour < 4:
        day -= timedelta(days=1)
        secs += 86400
    headsign = _direction(line, destination or "")
    if headsign is None:
        return None
    key = (line, headsign)
    bands = load_bands()
    for service in sorted(_services_on(day)):
        for start, end, headway in bands.get(service, {}).get(key, ()):
            if start <= secs < end + 1:  # a band ending 07:59:59 covers up to 08:00:00
                return headway
    return None


@lru_cache(maxsize=1)
def bus_line_info() -> dict[str, dict[str, str]]:
    """Line short name -> {"long_name", "color", "text_color"}, colours '#'-prefixed."""
    if not (config.GTFS_DIR / "emt" / "routes.txt").exists():
        return {}
    return {r["route_short_name"]: {"long_name": r["route_long_name"],
                                    "color": "#" + r["route_color"] if r["route_color"] else DEFAULT_COLOR,
                                    "text_color": "#" + r["route_text_color"] if r["route_text_color"] else DEFAULT_TEXT_COLOR}
            for r in _rows("routes.txt")}
