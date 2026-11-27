"""Metro + Metro Ligero network model: stations, line geometry, scheduled headways.

Sources:
- CRTM network layers (data/layers): current stations, platforms (with depth level) and track
  segments. Used for everything spatial, because the Metro GTFS lags behind (the May 2025 feed
  has no Line 3 at all).
- CRTM GTFS (data/gtfs): line colours and scheduled headways. The Metro feed is frequency-based,
  so a "scheduled headway" is the published gap between trains for a time band. The Metro Ligero
  feed lists every trip instead, so its bands are read off the departures at each line's terminus.
"""

import csv
import json
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from madridsim import config

# Live teleindicadores line codes that differ from our line names.
LIVE_LINE_TO_GTFS = {"0": "R", "51": "ML1"}

# Normalized live/layer names -> canonical normalized name, where sources spell a station differently.
STATION_ALIASES = {
    "ARROYOFRESNO": "ARROYO FRESNO",
    "PALAS DE REY": "PALAS DEL REY",
    "PARQUE LISBOA": "PARQUE DE LISBOA",
}


def normalize(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", " ", s).strip().upper()
    return STATION_ALIASES.get(s, s)


_LOWER_WORDS = {"de", "del", "la", "las", "los", "el", "y", "e", "a"}


def nice_name(upper: str) -> str:
    """'PUERTA DEL SUR' -> 'Puerta del Sur' (fallback when no properly spelled name is known)."""
    words = upper.title().split(" ")
    return " ".join(w.lower() if i and w.lower() in _LOWER_WORDS else w for i, w in enumerate(words))


def _live_names() -> dict[str, str]:
    """Properly spelled station names (accents, casing) as the live feed writes them, from the logger DB."""
    db = config.DB_PATH
    if not db.exists():
        return {}
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        names = {normalize(n): n for (n,) in conn.execute("SELECT DISTINCT station_name FROM metro_latest")}
        conn.close()
        return names
    except sqlite3.Error:
        return {}


def gtfs_line(live_line: str) -> str:
    return LIVE_LINE_TO_GTFS.get(live_line, live_line)


def layer_line(mode: str, user_line: str) -> str:
    """CRTM branch codes ('10a', '12-1', '9B') -> line name ('10', '12', '9'); Metro Ligero gets 'ML'."""
    m = re.match(r"(\d+|R)", user_line.strip(), re.I)
    base = m.group(1).upper() if m else user_line.strip()
    return f"ML{base}" if mode == "metro_ligero" else base


def _rows(path: Path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _hms(value: str) -> int:
    h, m, s = (int(x) for x in value.split(":"))
    return h * 3600 + m * 60 + s


@dataclass
class Platform:
    lat: float
    lon: float
    level: int | None
    direction: str


@dataclass
class Station:
    key: str  # normalized name: the join key with live data
    name: str
    lat: float
    lon: float
    lines: set[str] = field(default_factory=set)
    platforms: list[Platform] = field(default_factory=list)
    mode: str = "metro"


@dataclass
class Line:
    name: str
    long_name: str
    color: str
    text_color: str
    paths: list[list[tuple[float, float]]] = field(default_factory=list)


@dataclass
class Network:
    stations: dict[str, Station]
    lines: dict[str, Line]
    # line -> day type ("weekday"/"friday"/"saturday"/"sunday") -> [(start_s, end_s, headway_s)]
    scheduled_headways: dict[str, dict[str, list[tuple[int, int, int]]]]
    sources: dict[str, str]
    # (mode, normalized name) -> station key, where a name is shared by two different stations
    # (Reyes Católicos is on Line 10 in Alcobendas and on Metro Ligero 4 in Parla, 38 km apart).
    aliases: dict[tuple[str, str], str] = field(default_factory=dict)


SAME_STATION_MAX_M = 1000


def station_key(mode: str, name: str) -> str:
    """Station key for a name as used by `mode`'s CRTM layers (handles same-name, different stations)."""
    k = normalize(name)
    return load_network().aliases.get((mode, k), k)


def _day_type(cal: dict) -> str:
    if cal["saturday"] == "1":
        return "saturday"
    if cal["sunday"] == "1":
        return "sunday"
    if cal["friday"] == "1" and cal["monday"] == "0":
        return "friday"
    return "weekday"


# Between two timetable bands there is a one-off changeover gap (240 s between a 330 s and a 540 s
# spacing); a spacing has to hold for this many gaps in a row to count as a band of its own.
MIN_BAND_GAPS = 2


def _bands_from_departures(times: list[int]) -> list[tuple[int, int, int]]:
    """Departure times at a terminus -> (start_s, end_s, headway_s) bands, as a frequencies.txt would give them:
    the last band ends one headway after the last departure, so that departure falls inside it."""
    times = sorted(set(times))
    runs: list[list[int]] = []  # [first departure, gap, number of gaps]
    for a, b in zip(times, times[1:]):
        if runs and runs[-1][1] == b - a:
            runs[-1][2] += 1
        else:
            runs.append([a, b - a, 1])
    starts: list[tuple[int, int]] = []  # (start_s, headway_s); a band runs until the next one starts
    for start, gap, n in runs:
        if starts and (n < MIN_BAND_GAPS or starts[-1][1] == gap):
            continue  # a changeover gap, or the same spacing again: the band before carries on
        starts.append((start, gap))
    if not starts:
        return []
    ends = [s for s, _ in starts[1:]] + [times[-1] + starts[-1][1]]
    return [(s, e, hw) for (s, hw), e in zip(starts, ends)]


def _timetable_headways(feed_dir: Path, routes: dict, trips: dict, calendar: dict, headways: dict) -> None:
    """Scheduled headways for routes the feed gives only as timetabled trips (no frequencies.txt rows)."""
    name = lambda t: routes[t["route_id"]]["route_short_name"]  # noqa: E731
    wanted = {tid: t for tid, t in trips.items() if t["service_id"] in calendar and name(t) not in headways}
    if not wanted:
        return
    first: dict[str, tuple[int, str, int]] = {}  # trip -> (stop_sequence, stop_id, departure_s) at its first stop
    for st in _rows(feed_dir / "stop_times.txt"):
        tid = st["trip_id"]
        if tid in wanted and (tid not in first or int(st["stop_sequence"]) < first[tid][0]):
            first[tid] = (int(st["stop_sequence"]), st["stop_id"], _hms(st["departure_time"]))
    streams: dict[tuple, list[int]] = defaultdict(list)
    for tid, (_, stop, departure) in first.items():
        t = wanted[tid]
        streams[(name(t), _day_type(calendar[t["service_id"]]), t["service_id"], t.get("direction_id", ""), stop)].append(departure)
    # Each direction leaves its terminus on the same spacing, so the busiest stream stands for the line.
    busiest: dict[tuple[str, str], list[int]] = {}
    for key in sorted(streams):
        if key[:2] not in busiest or len(streams[key]) > len(busiest[key[:2]]):
            busiest[key[:2]] = streams[key]
    for (line, day), times in busiest.items():
        if bands := _bands_from_departures(times):
            headways.setdefault(line, {})[day] = bands


def _load_gtfs(feed_dir: Path, lines: dict, headways: dict) -> str:
    routes = {r["route_id"]: r for r in _rows(feed_dir / "routes.txt")}
    for r in routes.values():
        lines.setdefault(r["route_short_name"], Line(
            r["route_short_name"], r["route_long_name"],
            "#" + (r["route_color"] or "888888"), "#" + (r["route_text_color"] or "FFFFFF"),
        ))
    trips = {t["trip_id"]: t for t in _rows(feed_dir / "trips.txt")}
    calendar = {c["service_id"]: c for c in _rows(feed_dir / "calendar.txt")}
    seen = set()
    if (feed_dir / "frequencies.txt").exists():
        for f in _rows(feed_dir / "frequencies.txt"):
            trip = trips.get(f["trip_id"])
            if not trip or trip["service_id"] not in calendar:
                continue
            line = routes[trip["route_id"]]["route_short_name"]
            day = _day_type(calendar[trip["service_id"]])
            band = (_hms(f["start_time"]), _hms(f["end_time"]), int(f["headway_secs"]))
            if (line, day, band) not in seen:
                seen.add((line, day, band))
                headways.setdefault(line, {}).setdefault(day, []).append(band)
    _timetable_headways(feed_dir, routes, trips, calendar, headways)
    for days in headways.values():
        for bands in days.values():
            bands.sort()
    end_dates = [c["end_date"] for c in calendar.values()]
    return f"GTFS service until {max(end_dates) if end_dates else '?'}"


def _features(mode: str, layer: str) -> list[dict]:
    path = config.LAYERS_DIR / f"{mode}_{layer}.geojson"
    return json.loads(path.read_text())["features"] if path.exists() else []


def _load_layers(mode: str, stations: dict, lines: dict, aliases: dict) -> str:
    andenes = _features(mode, "andenes")
    tramos = _features(mode, "tramos")
    if not andenes:
        return "no layers"

    by_station: dict[str, list[dict]] = defaultdict(list)
    for f in andenes:
        if f.get("geometry"):
            by_station[normalize(f["properties"]["DENOMINACIONESTACION"])].append(f)
    for key, feats in by_station.items():
        plats = []
        for f in feats:
            lon, lat = f["geometry"]["coordinates"][:2]
            level = f["properties"].get("NIVEL")
            plats.append(Platform(lat, lon, int(level) if str(level).lstrip("-").isdigit() else None,
                                  f["properties"].get("DENOMINACION") or ""))
        st = stations.get(key)
        if st is not None and st.mode != mode:
            plat = sum(p.lat for p in plats) / len(plats), sum(p.lon for p in plats) / len(plats)
            dist = math.hypot((plat[0] - st.lat) * 111_320, (plat[1] - st.lon) * 111_320 * math.cos(math.radians(st.lat)))
            if dist > SAME_STATION_MAX_M:  # same name, different station
                aliases[(mode, key)] = key = f"{key} ({'ML' if mode == 'metro_ligero' else 'METRO'})"
                st = stations.get(key)
        if st is None:
            name = nice_name(feats[0]["properties"]["DENOMINACIONESTACION"])
            st = stations[key] = Station(key, name, 0, 0, mode=mode)
        st.platforms += plats
        st.lat = sum(p.lat for p in st.platforms) / len(st.platforms)
        st.lon = sum(p.lon for p in st.platforms) / len(st.platforms)

    for f in tramos:
        p = f["properties"]
        line = layer_line(mode, str(p.get("NUMEROLINEAUSUARIO") or ""))
        key = normalize(p.get("DENOMINACION") or "")
        key = aliases.get((mode, key), key)
        if key in stations:
            stations[key].lines.add(line)
        geom = f.get("geometry") or {}
        parts = [geom["coordinates"]] if geom.get("type") == "LineString" else geom.get("coordinates", [])
        # Draw one direction only (sentido 1); the two directions overlap.
        if str(p.get("SENTIDO")) == "1":
            ln = lines.setdefault(line, Line(line, line, "#888888", "#FFFFFF"))
            for part in parts:
                ln.paths.append([(lat, lon) for lon, lat, *_ in part])
    return f"layers: {len(by_station)} stations, {len(tramos)} segments"


@lru_cache(maxsize=1)
def load_network() -> Network:
    stations: dict[str, Station] = {}
    lines: dict[str, Line] = {}
    headways: dict = {}
    sources = {}
    aliases: dict[tuple[str, str], str] = {}
    for mode in ("metro", "metro_ligero"):
        feed_dir = config.GTFS_DIR / mode
        if (feed_dir / "routes.txt").exists():
            sources[f"{mode}_gtfs"] = _load_gtfs(feed_dir, lines, headways)
        sources[f"{mode}_layers"] = _load_layers(mode, stations, lines, aliases)
    if not stations:
        raise FileNotFoundError(f"No network layers in {config.LAYERS_DIR}. Run: uv run madridsim download")
    for key, name in _live_names().items():
        if key in stations:
            stations[key].name = nice_name(name) if name.isupper() else name
    return Network(stations, {k: v for k, v in lines.items() if v.paths}, headways, sources, aliases)


def scheduled_headway(net: Network, line: str, day: str, seconds_of_day: int) -> int | None:
    for start, end, hw in net.scheduled_headways.get(line, {}).get(day, []):
        if start <= seconds_of_day < end:
            return hw
    return None


# CRTM's ACCESOMINUSVALIDOS codes aren't documented; S/A are taken as accessible (A appears on lift
# entrances), N as not, R as restricted. Shown with the raw code so it can be checked on the ground.
ACCESS_LABELS = {"S": "step-free", "A": "step-free (lift)", "R": "restricted access", "N": "not step-free"}
EXIT_MAX_DISTANCE_M = 400  # exits further than this from their station have bad coordinates
# CRTM lists an underground passage between two stations as a fictitious "exit" of one, placed at the
# other ("FICTICIO NOVICIADO-PZA ESPAÑA, UTMS DE LA IDSTCTM 50" is Noviciado's, at Plaza de España).
# They aren't street entrances; `station_links` turns them into interchanges.
LINK_MARKERS = ("ficticio", "utm")
# CRTM also lists accesses that aren't street entrances: passages into the Renfe station or a bus interchange
# ("Correspondencia RENFE", "Correspondencia L8-RENFE", "Correspondencia Autobuses") and a lift you reach from
# inside another building ("Ascensor no acceso independiente": a lift, not an entrance of its own). No field
# marks them: INDICADORPERTENENCIAEMPRESA only says who owns an access (REN Renfe, INT an interchange, CC a
# shopping centre), on street doors and passages alike, and NIVEL is 0 on some passages (Coslada Central,
# Principe Pio) and below 0 on some street doors. So it goes by name. They are no way in from the street: the
# router doesn't walk to or from them (load_exits rejects them; scripts/build_exit_times.py leaves them out).
# Metro to Cercanias changes are timed on the walking graphs, platform to platform, without them.
INTERNAL_ACCESS = re.compile(r"^\s*correspondencia\b|no acceso independiente", re.IGNORECASE)
# A lift of that kind is reached through the station's street door next to it: its step-free route is that
# door's (scripts/build_exit_times.py).
THROUGH_DOOR_ACCESS = re.compile(r"no acceso independiente", re.IGNORECASE)
# More accesses that are no street entrance, which no name pattern catches: doors from the Metro into another
# building (an underground bus station, a Renfe concourse, a shop, a car park, a museum) and the lower ends of
# passages and stairs whose street end CRTM lists too. Reviewed one by one on 11 Nov 2026 against the CRTM
# fields (NIVEL, street and corner text, OBSERVACIONES), OSM (railway=subway_entrance, level, indoor) and the
# walking graphs. The rule: an access is a way in from the street only if the walk from the street to it is
# timed somewhere. The router walks the streets to an access's point and adds its exit_times.json time from
# there; through another building, the walk from that building's own street doors to the Metro's door is
# timed nowhere (the CRTM estimate starts at the door; no walking graph draws those buildings), so such a
# door counts as internal. Where it has a street door of its own, that is listed and kept (Plaza Eliptica
# "Acceso intercambiador", Sol's Renfe "RENFE" at level 0, Nuevos Ministerios' "Edificio acceso RENFE ..."), and
# where a walking graph draws the way from the street through the other building, the access stays (Pitis
# "RENFE": the Gloria Fuertes stairs into Renfe's free underpass; Embajadores "Acceso RENFE Embajadores").
# Shops close at night, and a door into one would need the shop's hours, which CRTM doesn't give (it gives the
# Metro's, 06:00-01:30): taking them as internal settles that too, and each one has a street exit beside it.
# Per network station key: CRTM name -> its NIVEL (when the station has another access of that name at another
# level), or None.
INTERNAL_BY_STATION: dict[str, dict[str, int | None]] = {
    # Underground bus stations (intercambiadores), entered from their own street doors.
    "AVENIDA DE AMERICA": {  # bus levels -1 (long distance) and -2 (interurban), Metro hall and car park at -3
        "Autobuses largo recorrido": None, "Autobuses Interurbanos y EMT": None, "Intercambiador dcha": None,
        "Intercambiador centro izda al salir": None, "Intercambiador izda.": None, "Parking Intercambiador": None},
    "PLAZA ELIPTICA": {"Autobuses": None},  # "Darsenas de nivel -1 y -2"; the street door is "Acceso intercambiador"
    "PLAZA DE CASTILLA": {"Intercambiador Subterráneo": None},  # level -2, "Interconexión con Intercambiador subterráneo"
    "MENDEZ ALVARO": {"Parking": None},  # level -2 of the Estacion Sur bus station's car park
    # Into the Renfe station, at the Metro/Renfe boundary below the street.
    "ATOCHA": {"RENFE": None},  # both at level -1: "Vestíbulo RENFE", "RENFE Cercanías"
    "CHAMARTIN": {"RENFE": None},  # level -1 (the street way through Renfe's hall is "Chamartín", on the graph)
    "EL CASAR": {"RENFE": None},  # level -1, "Limites Metro/RENFE en nivel -1"
    "VILLAVERDE ALTO": {"Renfe": None},  # level -1, "Correspondencia con RENFE"
    "NUEVOS MINISTERIOS": {"RENFE Cercanias": None,  # level -2, beside "Correspondencia L8-RENFE"
                           "Parking": None},  # level -1, "zona facturacion AENA" (car park and old check-in hall)
    "GRAN VIA": {"Cercanías": None,  # level -4, "Límite Metro/Renfe en nivel -4" (the passage to Sol Cercanías)
                 # The level -4 ends of the Montera stairs and lift, whose street ends are "Montera" and
                 # "Montera - Ascensor".
                 "Calle - Nivel -4": None, "Montera - Ascensor nivel -4": None},
    "SOL": {"RENFE": -1,  # Puerta del Sol 10, level -1: into Sol Cercanías' hall ("RENFE" at level 0 is a street door)
            "Centro Comercial": None},  # level -1, "Pasillo ... vestíbulo Preciados": into El Corte Inglés
    # Shops, a museum and car parks.
    "GOYA": {"Centro Comercial": None},  # "Nivel -2 Centro Comercial" (El Corte Inglés)
    "CALLAO": {"Centro Comercial": None},  # "En pasillo del acceso Cine Avenida", Carmen 28 (El Corte Inglés)
    "PRINCIPE PIO": {"Centro Comercial": None},  # both, owned by the shopping centre (CC), Renfe's 00:30 hours
    "COLON": {"Museo de Cera": None},  # level -1, "En pasillo del acceso Génova, pares": the wax museum
    "NUNEZ DE BALBOA": {"Aparcamiento": None},  # level -1, the car park under Plaza del Marqués de Salamanca
    "CIUDAD UNIVERSITARIA": {"Aparcamiento": None},  # level -1, "Aparcamiento bajo la Plaza de Ramon y Cajal"
    # Passages between accesses or lines.
    "PACIFICO": {"Pasillo Doctor Esquerdo (pares-impares)": None},  # level -1, the passage under the street
    "COLONIA JARDIN": {"Metro Ligero": None,  # level -2, "Correspondencia con ML2 y ML3"
                       "SIN NOMBRE": None,  # level -2, "Conexion con Metro" (the same passage, Metro Ligero's side)
                       "Ascensor": -2},  # the lift at -2 inside; the street lift "Ascensor" is at level 0
}


# Exits whose CRTM point is not the door. Some CRTM access points are where the access's postal address geocodes
# (the NOMBREVIA + NUMEROPORTAL fields), not the door itself; they can be hundreds of metres off. The router walks the
# streets to and from an exit's point, and scripts/build_exit_times.py matches the walking graph's entrances to it
# (within 40 m), so a wrong point puts both the street walk and the in-station time in the wrong place. Per network
# station key: CRTM name (DENOMINACION, exactly) -> (lat, lon, source), the door's real position, applied at load
# time by load_exits() and by build_exit_times.py's CRTM exit loading (exit_coords). Only where the door is
# unambiguous: OSM maps it by that name (or it is the one way in from that side), and the CRTM point sits at the
# address, far from anything built for the station. A name CRTM repeats at a station would move every access of
# that name; none listed here repeats. Checked 11 Nov 2026 (OSM, the stations' walking graphs and Albert
# Guillaumes's drawings; each station's scripts/drawings/<slug>.json entrances_note).
EXIT_COORDS: dict[str, dict[str, tuple[float, float, str]]] = {
    "RIVAS FUTURA": {
        # Both CRTM points carry 'Calle Marie Curie 5' and sit at that address, 150-230 m south-west of the station
        # across Avenida de Aurelio Alvarez. The station has one door, from a plaza at the upper level; from the west
        # (Marie Curie and Concepcion Arenal streets, a level lower) the way up is the exterior flight with an up
        # escalator beside it ('entry only'), and the car-park-level lift.
        "Marie Curie": (40.3418463, -3.5253797, "OSM steps 664094087, top node 6215844395: the plaza end of the "
                        "exterior flight and escalator up from the west (the street walk takes the steps)"),
        "Ascensor exterior": (40.3421402, -3.5256929, "OSM elevator 1347295178 (centre), 'nivel parking': from the "
                              "lower car park up to the plaza"),
    },
    "BAMBU": {
        # CRTM's lift point is 43 m south-west of the entrance; es.wikipedia lists the lift at the entrance's own address
        # (C/ Bambú 14), and Albert's drawing has the shaft beside the Accés. OSM has the entrance, not the lift.
        "Ascensor": (40.4768331, -3.6763666, "OSM subway_entrance 354901984 'Bambú' (the lift stands beside it: "
                     "es.wikipedia, Albert's drawing; 43 m from CRTM's point)"),
    },
    "LA GAVIA": {
        # CRTM's whole station (both accesses, hall and platforms) sits about 100-135 m north-west of OSM's, whose
        # rails, entrance and lift agree with each other and with Albert's drawing (one Accés and a street lift side by
        # side beside the tracks; es.wikipedia: Avda. Ensanche de Vallecas, corner of C/ Alto de la Sartenilla).
        "Avda. Ensanche de Vallecas": (40.369237, -3.6124778, "OSM subway_entrance 6468749037 'Avda. Ensanche de "
                                       "Vallecas' (135 m from CRTM's point)"),
        "Ascensor": (40.3691868, -3.6126598, "OSM elevator 10809131854, beside the entrance (120 m from CRTM's point)"),
    },
    "SAN CIPRIANO": {
        # CRTM's points are the addresses Calle de San Cipriano 44 and 55, 290 m apart along the street; the doors
        # are both at the station's west end, either side of the street.
        "San Cipriano, pares": (40.4038909, -3.6039486, "OSM subway_entrance 4794233460 'San Cipriano, pares' "
                                "(74 m from CRTM's point; the drawing's Accés lands 9 m from it)"),
        "San Cipriano, impares": (40.4041289, -3.6036746, "OSM subway_entrance 4794233459 'San Cipriano, impares' "
                                  "(193 m from CRTM's point)"),
    },
    "SANTIAGO BERNABEU": {
        # CRTM's point carries the address Castellana 101, the same as its Plaza de Lima access 300 m south, and sits
        # 37 m short of the north vestibule's west stair. Albert's drawing puts that Accés on OSM's node (within 1 px
        # across the view), not on CRTM's point (30 m off).
        "Paseo Castellana, impares": (40.454161, -3.6907488, "OSM subway_entrance 11837233994 'Paseo de la Castellana "
                                      "Impares' (37 m from CRTM's point; the drawing's Accés lands on it)"),
    },
    "MONTECARMELO": {
        # Both CRTM points carry the address Avda. Monasterio de Silos 63 and sit 60-70 m from CRTM's own platform
        # points and hall; the station has one access, by the hall over the platforms' middle (Comunidad de Madrid
        # 2007 brochure: 'un único acceso junto a una zona ajardinada'). OSM has no door here. Placed from Albert's
        # drawing, its view fitted to the platforms (90 m, on CRTM's track), not to the entrances: the Accés and its
        # street lift land side by side 15-21 m off the avenue, at a garden corner. Low-medium confidence.
        "Avda. Monasterio de Silos": (40.5057488, -3.6954494, "drawing (Albert Guillaumes, fitted): top of the Accés "
                                      "flight (61 m from CRTM's point)"),
        "Ascensor": (40.5057787, -3.6955132, "drawing (Albert Guillaumes, fitted): the street lift beside the Accés "
                     "(62 m from CRTM's point)"),
    },
    "MANUEL DE FALLA": {
        # Both CRTM points carry the address Manuel de Falla 59; the station has one access (Comunidad de Madrid 2007
        # brochure: 'su único acceso'). OSM has no door here. Placed from Albert's drawing, its view fitted to the
        # platforms (90 m, on CRTM's track), not to the entrances: the Accés (at the end of a corridor) and the street
        # lift land on Calle de Manuel de Falla (7 and 15 m off it), by the platforms' Tres Olivos end. CRTM's hall
        # point is at the other end of the platforms, so this is low-medium confidence.
        "Manuel de Falla": (40.5497825, -3.6478867, "drawing (Albert Guillaumes, fitted): top of the Accés flight "
                            "(99 m from CRTM's point)"),
        "Ascensor": (40.5500657, -3.6475581, "drawing (Albert Guillaumes, fitted): the street lift by the vestibule "
                     "(88 m from CRTM's point)"),
    },
    "REYES CATOLICOS": {
        # Both CRTM points carry the address Plaza de Toros 7; the station has one access, in the park (Comunidad de
        # Madrid 2007 brochure: 'su único acceso se localiza en el parque'). OSM has no door here. Placed from Albert's
        # drawing, its view fitted to the platforms (90 m, on CRTM's track), not to the entrances: a short Accés flight
        # and the street lift beside the vestibule at the platforms' Hospital end, 5 and 10 m off Avenida Plaza de
        # Toros. Low-medium confidence.
        "Avda. Plaza de Toros": (40.5503857, -3.6238676, "drawing (Albert Guillaumes, fitted): top of the Accés "
                                 "flight (44 m from CRTM's point)"),
        "Ascensor": (40.5505386, -3.6236879, "drawing (Albert Guillaumes, fitted): the street lift by the vestibule "
                     "(39 m from CRTM's point)"),
    },
}


def exit_coords(station: str | None, name: str | None, lat: float, lon: float) -> tuple[float, float, str]:
    """(lat, lon, source) of a CRTM street access: its EXIT_COORDS override if it has one, else CRTM's point."""
    o = EXIT_COORDS.get(station or "", {}).get((name or "").strip())
    return (o[0], o[1], o[2]) if o else (lat, lon, "crtm")


def _nivel(value) -> int | None:
    v = str(value if value is not None else "").strip().lstrip("+")
    return int(v) if v.lstrip("-").isdigit() else None


def internal_access(name: str | None, station: str | None = None, level=None) -> bool:
    """Is this CRTM access (by its DENOMINACION) a passage or lift inside, or a door into another building, not
    an entrance from the street? By name pattern (INTERNAL_ACCESS) anywhere; with the network station key (and
    the access's NIVEL, an int or CRTM's "-1" text), also by INTERNAL_BY_STATION."""
    if INTERNAL_ACCESS.search(name or ""):
        return True
    listed = INTERNAL_BY_STATION.get(station or "", {})
    key = (name or "").strip()
    if key not in listed:
        return False
    return listed[key] is None or listed[key] == _nivel(level)
# Some closing times are on a 12-hour clock: exits through a Renfe station "close at 12:30" (00:30, when
# the Renfe side shuts), Plaza de Castilla's Bravo Murillo exit at "12:00" (midnight), Pitis's Renfe
# exit at "10:00" (22:00). Every exit opens at 06:00, when the Metro starts.
CLOSING_12H = {"12:30": "00:30", "12:00": "00:00", "10:00": "22:00"}
# Most exits close at 01:30, when the Metro stops letting people in; passengers on the last trains (some
# arrive after 02:00) still walk out. An exit that closes earlier (the 00:30 Renfe connections) is shut
# both ways.
METRO_CLOSE_S = 25 * 3600 + 1800


def exit_hours(opens: str | None, closes: str | None) -> tuple[int, int] | None:
    """(open, close) in seconds since the service day's midnight; a close after midnight is past 24 h (01:30
    -> 25:30, like the service day). None when the data has no hours (taken as always open)."""
    if not opens or not closes:
        return None
    secs = lambda hm: int(hm[:2]) * 3600 + int(hm[3:5]) * 60  # noqa: E731
    o, c = secs(opens), secs(CLOSING_12H.get(closes, closes))
    return o, c + 86400 if c <= o else c


@lru_cache(maxsize=1)
def load_exits() -> tuple[list[dict], list[dict]]:
    """(exits, rejected): station entrances/exits from the CRTM layers, keyed to network stations, at the door's
    position (EXIT_COORDS where CRTM's point is the address, not the door; "coord_source" says which).
    Underground links between stations are among the rejected, with link=True; passages and lifts inside a
    station that CRTM lists as accesses (internal_access) too, with internal=True."""
    net = load_network()
    exits, rejected = [], []
    for mode in ("metro", "metro_ligero"):
        names = {str(f["properties"]["CODIGOESTACION"]): f["properties"].get("DENOMINACION")
                 for f in _features(mode, "estaciones")}
        for f in _features(mode, "accesos"):
            p, geom = f["properties"], f.get("geometry")
            name = names.get(str(p.get("CODIGOESTACION")))
            st = net.stations.get(station_key(mode, name)) if name else None
            if not st or not geom:
                rejected.append({"station": name, "exit": p.get("DENOMINACION"), "reason": "no station or location"})
                continue
            lon, lat = geom["coordinates"][:2]
            if any(m in (p.get("DENOMINACION") or "").lower() for m in LINK_MARKERS):
                rejected.append({"station": st.name, "exit": p.get("DENOMINACION"), "reason": "underground link to another station",
                                 "link": True, "station_key": st.key, "lat": lat, "lon": lon})
                continue
            if internal_access(p.get("DENOMINACION"), st.key, p.get("NIVEL")):
                rejected.append({"station": st.name, "exit": p.get("DENOMINACION"), "internal": True,
                                 "reason": "passage or lift inside the station, or a door into another building, "
                                           "not a street entrance"})
                continue
            lat, lon, coord_source = exit_coords(st.key, p.get("DENOMINACION"), lat, lon)
            dist = math.hypot((lat - st.lat) * 111_320, (lon - st.lon) * 111_320 * math.cos(math.radians(lat)))
            if dist > EXIT_MAX_DISTANCE_M:
                rejected.append({"station": st.name, "exit": p.get("DENOMINACION"), "reason": f"{dist / 1000:.1f} km from station"})
                continue
            street = " ".join(x for x in (p.get("TIPOVIA"), p.get("PARTICULA"), p.get("NOMBREVIA"), p.get("NUMEROPORTAL")) if x)
            code = p.get("ACCESOMINUSVALIDOS")
            exits.append({
                "station_key": st.key, "name": p.get("DENOMINACION") or "", "street": street,
                "corner": p.get("SITUACIONRESPECTOOTRASCALLES") or "", "lat": lat, "lon": lon, "coord_source": coord_source,
                "opens": p.get("HORAAPERTURA"), "closes": p.get("HORACIERRE"),
                "hours": exit_hours(p.get("HORAAPERTURA"), p.get("HORACIERRE")),
                "access": ACCESS_LABELS.get(code, "unknown"), "access_code": code,
            })
    return exits, rejected


def station_links() -> list[tuple[str, str]]:
    """Pairs of stations joined by an underground passage (station keys, sorted): each fictitious exit
    joins its own station to the other station it sits at."""
    net = load_network()
    pairs = set()
    for r in load_exits()[1]:
        if not r.get("link"):
            continue
        dist = lambda s: math.hypot((r["lat"] - s.lat) * 111_320, (r["lon"] - s.lon) * 111_320 * math.cos(math.radians(r["lat"])))  # noqa: E731
        other = min((s for s in net.stations.values() if s.key != r["station_key"]), key=dist)
        if dist(other) <= EXIT_MAX_DISTANCE_M:
            pairs.add(tuple(sorted((r["station_key"], other.key))))
    return sorted(pairs)
