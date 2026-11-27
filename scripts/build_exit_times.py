"""In-station walking times for the router (src/madridsim/routing/transfers.py reads the result): platform to
exit for every Metro and Metro Ligero station, per line and named exit, and platform to platform between lines.

    uv run python scripts/build_exit_times.py [--out PATH]

Writes src/madridsim/routing/exit_times.json (or PATH, for a trial build). Platform-to-exit times come from, in order:
1. the station's walking graph (frontend/lab/<station>.graph.json, from Albert Guillaumes's 3D model, or
   <station>.authored.graph.json, hand-authored on his drawing), for exits the graph has. Graphs that draw the
   Cercanias platforms (Atocha, Principe Pio, Embajadores...) also give line "C" times, for the station's exits
   that lead to them; Cercanias has no CRTM layers, so it has no other estimate;
2. otherwise an estimate from the CRTM layers alone: 34 s per floor number climbed (street to the platform's
   floor) plus 0.59 s per metre of straight line from the exit through the best ticket hall to the nearest
   platform of the line. Fitted on the modelled Metro stations: median error 48 s on stations left out of the
   fit, against 65-69 s for a single flat figure (docs/station_geometry_sources.md). Metro Ligero stations use
   the same formula on their own layers (not fitted on them; their platforms are at most two floors down).
Graph times are on stairs and escalators (or by lift, for a lift exit), at the graph's walking speeds.

Line changes ("changes") come from the walking graphs only, without lifts: the mean over the pairs of the two
lines' platforms (the router doesn't know which direction you arrive from or leave towards), with the range.

Step-free (the router's step-free option, routing/prefs.py). Each exit row gets "stepfree": how it is reached
without stairs or escalators, or null:
- at a station with a walking graph, for an exit the graph has: routes on the graph through floors, passages,
  ramps and lifts only (no stairs, no escalators) to the line's platforms, their mean time (source "graph", how
  "lift" or "level", platforms "all" or only "some": a street lift often goes down to one side of the track, so
  it serves one direction); null when no platform of the line can be reached that way;
- otherwise, CRTM's ACCESOMINUSVALIDOS flag on the exit (accesos layers): A, S or R is step-free (source "crtm",
  how "lift", "level" or "ramp"), its time the row's; N is not. A flagged exit the graph has but finds no route
  from keeps the flag, marked "graph": "no_route" (the drawn lifts may be incomplete). "crtm_accessible" counts a
  station's flagged exits. CRTM doesn't document the codes: A is on 190 of
  the 191 exits named "Ascensor..." (ascensor, a lift) and on no other but one, S on street-level entrances of
  surface stations (si, yes), R on three (rampa, a ramp). Read off the data, not from a CRTM document.
Exits are street entrances only. CRTM also lists passages and lifts inside as accesses ("Correspondencia RENFE",
"Correspondencia Autobuses", "Ascensor no acceso independiente"), and doors into other buildings (an underground bus
station, a Renfe hall, a shop, a car park: network.INTERNAL_BY_STATION, per station; madridsim.gtfs.network.
internal_access): they are no way in from the street and get no row. A lift "no acceso independiente" is reached through the street door next
to it (within THROUGH_DOOR_M): that door's row takes the lift's step-free route, with "via": the lift's name.
A CRTM exit matches a graph entrance of its name, or of its EXIT_ALIASES name (one doorway, two CRTM names).
"sections": at a terminus two sections of a line share, which the network calls by one number (Estadio Metropolitano:
Line 7 from Pitis, CRTM section 7a, and 7B from Hospital del Henares, 7b; Puerta de Arganda: 9A and 9B), the line's
exit rows again per section, timed on the graph from that section's own platform face only (section_faces, from
build_carriage_hints.SECTION_PLATFORMS). "lines" keeps each exit's time to the nearest face of either, as before: the
router's stops are per station and line, so it can't tell the sections apart there yet.
"changes_stepfree": platform to platform on the graph by lift and level floor only, the mean (min, max) over the
two lines' platform pairs that have such a route ("platforms": "all" or "some" of the pairs), or null when none has.
"""

from __future__ import annotations

import heapq
import json
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from madridsim import config
from madridsim.gtfs.network import THROUGH_DOOR_ACCESS, exit_coords, internal_access, layer_line, load_network, station_key

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src/madridsim/routing/exit_times.json"
LAB = ROOT / "frontend/lab"
S_PER_FLOOR = 34.0
S_PER_METRE = 0.59
GRAPH_MATCH_M = 40  # a CRTM exit and a graph entrance of the same name this close are the same exit
GRAPHS = {  # network station key -> (lab slug, walking graph file)
    "ALONSO MARTINEZ": ("alonso-martinez", "alonso-martinez.graph.json"),
    "ARGUELLES": ("arguelles", "arguelles.graph.json"),
    "AVENIDA DE AMERICA": ("avenida-de-america", "avenida-de-america.graph.json"),
    "COLOMBIA": ("colombia", "colombia.graph.json"),
    "CUATRO CAMINOS": ("cuatro-caminos", "cuatro-caminos.graph.json"),
    "NUEVOS MINISTERIOS": ("nuevos-ministerios", "nuevos-ministerios.graph.json"),
    "OPERA": ("opera", "opera.graph.json"),
    "PLAZA DE CASTILLA": ("plaza-de-castilla", "plaza-de-castilla.graph.json"),
    "SOL": ("sol", "sol.graph.json"),
    "MONCLOA": ("moncloa", "moncloa.authored.graph.json"),
    "PRINCIPE PIO": ("principe-pio", "principe-pio.authored.graph.json"),
    "CHAMARTIN": ("chamartin", "chamartin.authored.graph.json"),
    "DIEGO DE LEON": ("diego-de-leon", "diego-de-leon.authored.graph.json"),
    "PLAZA ELIPTICA": ("plaza-eliptica", "plaza-eliptica.authored.graph.json"),
    "GRAN VIA": ("gran-via", "gran-via.authored.graph.json"),
    "PLAZA DE ESPANA": ("plaza-de-espana", "plaza-de-espana.authored.graph.json"),
    "ATOCHA": ("atocha", "atocha.authored.graph.json"),
    "LEGAZPI": ("legazpi", "legazpi.authored.graph.json"),
    "PACIFICO": ("pacifico", "pacifico.authored.graph.json"),
    "CALLAO": ("callao", "callao.authored.graph.json"),
    "TRIBUNAL": ("tribunal", "tribunal.authored.graph.json"),
    "MENDEZ ALVARO": ("mendez-alvaro", "mendez-alvaro.authored.graph.json"),
    "MANUEL BECERRA": ("manuel-becerra", "manuel-becerra.authored.graph.json"),
    "BILBAO": ("bilbao", "bilbao.authored.graph.json"),
    "OPORTO": ("oporto", "oporto.authored.graph.json"),
    # One drawing, one graph for both (joined by a passage); each matches its own exits by name and position.
    "EMBAJADORES": ("embajadores", "embajadores.authored.graph.json"),
    "ACACIAS": ("embajadores", "embajadores.authored.graph.json"),
    "CANAL": ("canal", "canal.authored.graph.json"),
    "MAR DE CRISTAL": ("mar-de-cristal", "mar-de-cristal.authored.graph.json"),
    "VENTAS": ("ventas", "ventas.authored.graph.json"),
    "SAINZ DE BARANDA": ("sainz-de-baranda", "sainz-de-baranda.authored.graph.json"),
    "CASA DE CAMPO": ("casa-de-campo", "casa-de-campo.authored.graph.json"),
    "GUZMAN EL BUENO": ("guzman-el-bueno", "guzman-el-bueno.authored.graph.json"),
    "PUEBLO NUEVO": ("pueblo-nuevo", "pueblo-nuevo.authored.graph.json"),
    "AEROPUERTO T 4": ("aeropuerto-t4", "aeropuerto-t4.authored.graph.json"),
    "SAN BERNARDO": ("san-bernardo", "san-bernardo.authored.graph.json"),
    "PIRAMIDES": ("piramides", "piramides.authored.graph.json"),
    "NUNEZ DE BALBOA": ("nunez-de-balboa", "nunez-de-balboa.authored.graph.json"),
    "GOYA": ("goya", "goya.authored.graph.json"),
    "GREGORIO MARANON": ("gregorio-maranon", "gregorio-maranon.authored.graph.json"),
    "PRINCIPE DE VERGARA": ("principe-de-vergara", "principe-de-vergara.authored.graph.json"),
    "ALUCHE": ("aluche", "aluche.authored.graph.json"),
    "PUERTA DEL SUR": ("puerta-del-sur", "puerta-del-sur.authored.graph.json"),
    "COLONIA JARDIN": ("colonia-jardin", "colonia-jardin.authored.graph.json"),
    "LAGUNA": ("laguna", "laguna.authored.graph.json"),
    "EL CASAR": ("el-casar", "el-casar.authored.graph.json"),
    "PINAR DE CHAMARTIN": ("pinar-de-chamartin", "pinar-de-chamartin.authored.graph.json"),
    # Line 7 batch, 2026-10-28 (docs/station_geometry_sources.md): the 26 Line 7 stations that had no graph.
    # West, Pitis to Valdezarza.
    "PITIS": ("pitis", "pitis.authored.graph.json"),
    "ARROYO FRESNO": ("arroyo-fresno", "arroyo-fresno.authored.graph.json"),
    "LACOMA": ("lacoma", "lacoma.authored.graph.json"),
    "AVENIDA DE LA ILUSTRACION": ("avenida-de-la-ilustracion", "avenida-de-la-ilustracion.authored.graph.json"),
    "PENAGRANDE": ("penagrande", "penagrande.authored.graph.json"),
    "ANTONIO MACHADO": ("antonio-machado", "antonio-machado.authored.graph.json"),
    "VALDEZARZA": ("valdezarza", "valdezarza.authored.graph.json"),
    # Centre, Francos Rodriguez to Barrio de la Concepcion.
    "FRANCOS RODRIGUEZ": ("francos-rodriguez", "francos-rodriguez.authored.graph.json"),
    "ISLAS FILIPINAS": ("islas-filipinas", "islas-filipinas.authored.graph.json"),
    "ALONSO CANO": ("alonso-cano", "alonso-cano.authored.graph.json"),
    "CARTAGENA": ("cartagena", "cartagena.authored.graph.json"),
    "PARQUE DE LAS AVENIDAS": ("parque-de-las-avenidas", "parque-de-las-avenidas.authored.graph.json"),
    "BARRIO DE LA CONCEPCION": ("barrio-de-la-concepcion", "barrio-de-la-concepcion.authored.graph.json"),
    # East, Ascao to Estadio Metropolitano (the terminus of both sections: 7 and 7B).
    "ASCAO": ("ascao", "ascao.authored.graph.json"),
    "GARCIA NOBLEJAS": ("garcia-noblejas", "garcia-noblejas.authored.graph.json"),
    "SIMANCAS": ("simancas", "simancas.authored.graph.json"),
    "SAN BLAS": ("san-blas", "san-blas.authored.graph.json"),
    "LAS MUSAS": ("las-musas", "las-musas.authored.graph.json"),
    "ESTADIO METROPOLITANO": ("estadio-metropolitano", "estadio-metropolitano.authored.graph.json"),
    # MetroEste (7B), Barrio del Puerto to Hospital del Henares.
    "BARRIO DEL PUERTO": ("barrio-del-puerto", "barrio-del-puerto.authored.graph.json"),
    "COSLADA CENTRAL": ("coslada-central", "coslada-central.authored.graph.json"),
    "LA RAMBLA": ("la-rambla", "la-rambla.authored.graph.json"),
    "SAN FERNANDO": ("san-fernando", "san-fernando.authored.graph.json"),
    "JARAMA": ("jarama", "jarama.authored.graph.json"),
    "HENARES": ("henares", "henares.authored.graph.json"),
    "HOSPITAL DEL HENARES": ("hospital-del-henares", "hospital-del-henares.authored.graph.json"),
    # Line 12 batch, 2026-10-28 (docs/station_geometry_sources.md): the 26 MetroSur stations that had no graph, so
    # with El Casar and Puerta del Sur every Line 12 station has one. San Nicasio's placement is doubtful: it gets
    # walking times but no carriage hints (NO_HINTS in build_carriage_hints.py).
    # 12A, Parque de Lisboa to Hospital de Mostoles.
    "PARQUE DE LISBOA": ("parque-de-lisboa", "parque-de-lisboa.authored.graph.json"),
    "ALCORCON CENTRAL": ("alcorcon-central", "alcorcon-central.authored.graph.json"),
    "PARQUE OESTE": ("parque-oeste", "parque-oeste.authored.graph.json"),
    "UNIVERSIDAD REY JUAN CARLOS": ("universidad-rey-juan-carlos", "universidad-rey-juan-carlos.authored.graph.json"),
    "MOSTOLES CENTRAL": ("mostoles-central", "mostoles-central.authored.graph.json"),
    "PRADILLO": ("pradillo", "pradillo.authored.graph.json"),
    "HOSPITAL DE MOSTOLES": ("hospital-de-mostoles", "hospital-de-mostoles.authored.graph.json"),
    # 12B, Manuela Malasana to Arroyo Culebro.
    "MANUELA MALASANA": ("manuela-malasana", "manuela-malasana.authored.graph.json"),
    "LORANCA": ("loranca", "loranca.authored.graph.json"),
    "HOSPITAL DE FUENLABRADA": ("hospital-de-fuenlabrada", "hospital-de-fuenlabrada.authored.graph.json"),
    "PARQUE EUROPA": ("parque-europa", "parque-europa.authored.graph.json"),
    "FUENLABRADA CENTRAL": ("fuenlabrada-central", "fuenlabrada-central.authored.graph.json"),
    "PARQUE DE LOS ESTADOS": ("parque-de-los-estados", "parque-de-los-estados.authored.graph.json"),
    "ARROYO CULEBRO": ("arroyo-culebro", "arroyo-culebro.authored.graph.json"),
    # 12C, Conservatorio to El Bercial.
    "CONSERVATORIO": ("conservatorio", "conservatorio.authored.graph.json"),
    "ALONSO DE MENDOZA": ("alonso-de-mendoza", "alonso-de-mendoza.authored.graph.json"),
    "GETAFE CENTRAL": ("getafe-central", "getafe-central.authored.graph.json"),
    "JUAN DE LA CIERVA": ("juan-de-la-cierva", "juan-de-la-cierva.authored.graph.json"),
    "LOS ESPARTALES": ("los-espartales", "los-espartales.authored.graph.json"),
    "EL BERCIAL": ("el-bercial", "el-bercial.authored.graph.json"),
    # 12D, El Carrascal to San Nicasio.
    "EL CARRASCAL": ("el-carrascal", "el-carrascal.authored.graph.json"),
    "JULIAN BESTEIRO": ("julian-besteiro", "julian-besteiro.authored.graph.json"),
    "CASA DEL RELOJ": ("casa-del-reloj", "casa-del-reloj.authored.graph.json"),
    "HOSPITAL SEVERO OCHOA": ("hospital-severo-ochoa", "hospital-severo-ochoa.authored.graph.json"),
    "LEGANES CENTRAL": ("leganes-central", "leganes-central.authored.graph.json"),
    "SAN NICASIO": ("san-nicasio", "san-nicasio.authored.graph.json"),
    # Line 9 batch, 2026-10-28 (docs/station_geometry_sources.md): 22 of the 23 Line 9 stations that had no graph.
    # San Cipriano is not built and keeps the CRTM estimate. Puerta de Arganda is the terminus of both Line 9 and
    # the Arganda section (9B): SECTION_PLATFORMS in build_carriage_hints.py.
    # 9A, Mirasierra to Duque de Pastrana.
    "MIRASIERRA": ("mirasierra", "mirasierra.authored.graph.json"),
    "PACO DE LUCIA": ("paco-de-lucia", "paco-de-lucia.authored.graph.json"),
    "HERRERA ORIA": ("herrera-oria", "herrera-oria.authored.graph.json"),
    "BARRIO DEL PILAR": ("barrio-del-pilar", "barrio-del-pilar.authored.graph.json"),
    "VENTILLA": ("ventilla", "ventilla.authored.graph.json"),
    "DUQUE DE PASTRANA": ("duque-de-pastrana", "duque-de-pastrana.authored.graph.json"),
    # 9B, Pio XII to Vinateros.
    "PIO XII": ("pio-xii", "pio-xii.authored.graph.json"),
    "CONCHA ESPINA": ("concha-espina", "concha-espina.authored.graph.json"),
    "CRUZ DEL RAYO": ("cruz-del-rayo", "cruz-del-rayo.authored.graph.json"),
    "IBIZA": ("ibiza", "ibiza.authored.graph.json"),
    "ESTRELLA": ("estrella", "estrella.authored.graph.json"),
    "VINATEROS": ("vinateros", "vinateros.authored.graph.json"),
    # 9C, Artilleros to Puerta de Arganda.
    "ARTILLEROS": ("artilleros", "artilleros.authored.graph.json"),
    "PAVONES": ("pavones", "pavones.authored.graph.json"),
    "VALDEBERNARDO": ("valdebernardo", "valdebernardo.authored.graph.json"),
    "VICALVARO": ("vicalvaro", "vicalvaro.authored.graph.json"),
    "SAN CIPRIANO": ("san-cipriano", "san-cipriano.authored.graph.json"),
    "PUERTA DE ARGANDA": ("puerta-de-arganda", "puerta-de-arganda.authored.graph.json"),
    # 9D, the Arganda section (CRTM branch 9B, short trains): Rivas Urbanizaciones to Arganda del Rey.
    "RIVAS URBANIZACIONES": ("rivas-urbanizaciones", "rivas-urbanizaciones.authored.graph.json"),
    "RIVAS FUTURA": ("rivas-futura", "rivas-futura.authored.graph.json"),
    "RIVAS VACIAMADRID": ("rivas-vaciamadrid", "rivas-vaciamadrid.authored.graph.json"),
    "LA POVEDA": ("la-poveda", "la-poveda.authored.graph.json"),
    "ARGANDA DEL REY": ("arganda-del-rey", "arganda-del-rey.authored.graph.json"),
    # Line 1 batch, 2026-11 (docs/station_geometry_sources.md): Valdeacederas to Menendez Pelayo.
    "VALDEACEDERAS": ("valdeacederas", "valdeacederas.authored.graph.json"),
    "TETUAN": ("tetuan", "tetuan.authored.graph.json"),
    "ESTRECHO": ("estrecho", "estrecho.authored.graph.json"),
    "ALVARADO": ("alvarado", "alvarado.authored.graph.json"),
    "RIOS ROSAS": ("rios-rosas", "rios-rosas.authored.graph.json"),
    "IGLESIA": ("iglesia", "iglesia.authored.graph.json"),
    "TIRSO DE MOLINA": ("tirso-de-molina", "tirso-de-molina.authored.graph.json"),
    "ANTON MARTIN": ("anton-martin", "anton-martin.authored.graph.json"),
    "ESTACION DEL ARTE": ("estacion-del-arte", "estacion-del-arte.authored.graph.json"),
    "MENENDEZ PELAYO": ("menendez-pelayo", "menendez-pelayo.authored.graph.json"),
    # Line 1 batch B, 2026-11 (docs/station_geometry_sources.md): Puente de Vallecas to Miguel Hernandez.
    "PUENTE DE VALLECAS": ("puente-de-vallecas", "puente-de-vallecas.authored.graph.json"),
    "NUEVA NUMANCIA": ("nueva-numancia", "nueva-numancia.authored.graph.json"),
    "PORTAZGO": ("portazgo", "portazgo.authored.graph.json"),
    "BUENOS AIRES": ("buenos-aires", "buenos-aires.authored.graph.json"),
    "ALTO DEL ARENAL": ("alto-del-arenal", "alto-del-arenal.authored.graph.json"),
    "MIGUEL HERNANDEZ": ("miguel-hernandez", "miguel-hernandez.authored.graph.json"),
    # Line 10 batch, 2026-11 (docs/station_geometry_sources.md): Santiago Bernabeu, Cuzco.
    "SANTIAGO BERNABEU": ("santiago-bernabeu", "santiago-bernabeu.authored.graph.json"),
    "CUZCO": ("cuzco", "cuzco.authored.graph.json"),
    # Line 10 batch, 2026-11 (continued): Fuencarral.
    "FUENCARRAL": ("fuencarral", "fuencarral.authored.graph.json"),
    # Line 1 batch C, 2026-11 (Congosto to Bambu)
    "CONGOSTO": ("congosto", "congosto.authored.graph.json"),
    "VILLA DE VALLECAS": ("villa-de-vallecas", "villa-de-vallecas.authored.graph.json"),
    "LA GAVIA": ("la-gavia", "la-gavia.authored.graph.json"),
    "LAS SUERTES": ("las-suertes", "las-suertes.authored.graph.json"),
    "VALDECARROS": ("valdecarros", "valdecarros.authored.graph.json"),
    "BAMBU": ("bambu", "bambu.authored.graph.json"),
    # Line 10 batch B, 2026-11 (Begona to Reyes Catolicos)
    "BEGONA": ("begona", "begona.authored.graph.json"),
    "LAGO": ("lago", "lago.authored.graph.json"),
    "AVIACION ESPANOLA": ("aviacion-espanola", "aviacion-espanola.authored.graph.json"),
    "CUATRO VIENTOS": ("cuatro-vientos", "cuatro-vientos.authored.graph.json"),
    "JOAQUIN VILUMBRALES": ("joaquin-vilumbrales", "joaquin-vilumbrales.authored.graph.json"),
    "HOSPITAL INFANTA SOFIA": ("hospital-infanta-sofia", "hospital-infanta-sofia.authored.graph.json"),
    "LA GRANJA": ("la-granja", "la-granja.authored.graph.json"),
    "MONTECARMELO": ("montecarmelo", "montecarmelo.authored.graph.json"),
    "MANUEL DE FALLA": ("manuel-de-falla", "manuel-de-falla.authored.graph.json"),
    "REYES CATOLICOS": ("reyes-catolicos", "reyes-catolicos.authored.graph.json"),
    # Line 10 batch C, 2026-11 (Baunatal, Marques de la Valdavia)
    "BAUNATAL": ("baunatal", "baunatal.authored.graph.json"),
    "MARQUES DE LA VALDAVIA": ("marques-de-la-valdavia", "marques-de-la-valdavia.authored.graph.json"),
}
# CRTM exit name -> the graph entrance name it is, per station, where CRTM lists one doorway under two names and
# the graph draws it once. Matched like a same-name exit (within GRAPH_MATCH_M of the entrance).
# Puerta de Arganda: "Terminal Autobús - RENFE" and "Terminal de Autobuses" are 5 m apart, both the bus
# terminal's door; the drawing has one entrance there, "Terminal de Autobuses".
EXIT_ALIASES = {
    "PUERTA DE ARGANDA": {"Terminal Autobús - RENFE": "Terminal de Autobuses"},
}
THROUGH_DOOR_M = 15  # a lift reached from inside (THROUGH_DOOR_ACCESS) serves the street doors this close to it


def graph_entrance(key: str, ex: dict, entrances: list[dict], xy) -> dict | None:
    """The walking graph's entrance that CRTM exit `ex` of station `key` is: the nearest one of its name (or its
    EXIT_ALIASES name) within GRAPH_MATCH_M, or None. build_carriage_hints.py matches its targets with this too."""
    name = EXIT_ALIASES.get(key, {}).get(ex["name"], ex["name"])
    pos = xy(ex["lon"], ex["lat"])
    cands = [ge for ge in entrances if ge["name"] == name and math.dist(ge["centre"], pos) <= GRAPH_MATCH_M]
    return min(cands, key=lambda c: math.dist(c["centre"], pos)) if cands else None


MODES = ("metro", "metro_ligero")


def features(layer: str, mode: str = "metro") -> list[dict]:
    path = config.LAYERS_DIR / f"{mode}_{layer}.geojson"
    return json.loads(path.read_text())["features"] if path.exists() else []


def level(props: dict) -> int | None:
    v = str(props.get("NIVEL") or "").lstrip("+")
    return int(v) if v.lstrip("-").isdigit() else None


def local(lat0: float, lon0: float):
    """lon/lat -> metres east and south of a point (the lab station files' frame)."""
    kx, kz = 111_320 * math.cos(math.radians(lat0)), 110_540
    return lambda lon, lat: ((lon - lon0) * kx, (lat0 - lat) * kz)


def crtm_stations() -> dict[str, dict]:
    """Per network station key: its CRTM exits, halls and platforms (with lines), as lon/lat and floor numbers.
    Exits are at their doors: network.EXIT_COORDS moves the few whose CRTM point is the street address, as
    network.load_exits does for the router.
    Metro and Metro Ligero layers both; a station on both (Colonia Jardin) gets the exits, halls and
    platforms of both. "exits" are the street entrances; "internal" the passages and lifts inside, and the doors
    into other buildings, that CRTM lists as accesses too (network.internal_access: "Correspondencia RENFE",
    "Ascensor no acceso independiente", network.INTERNAL_BY_STATION), which are no way in from the street."""
    net = load_network()
    out: dict[str, dict] = defaultdict(lambda: {"exits": [], "internal": [], "halls": [], "platforms": []})
    for mode in MODES:
        code_key = {}
        for f in features("estaciones", mode):
            p = f["properties"]
            st = net.stations.get(station_key(mode, p.get("DENOMINACION"))) if p.get("DENOMINACION") else None
            if st:
                code_key[p["CODIGOESTACION"]] = st.key
        line_of_platform = {t["properties"]["CODIGOANDEN"]: layer_line(mode, t["properties"]["NUMEROLINEAUSUARIO"])
                            for t in features("tramos", mode)}
        for f in features("accesos", mode):
            p, key = f["properties"], code_key.get(f["properties"]["CODIGOESTACION"])
            if key and f.get("geometry"):
                lon, lat = f["geometry"]["coordinates"][:2]
                kind = "internal" if internal_access(p.get("DENOMINACION"), key, level(p)) else "exits"
                if kind == "exits":  # at the door, where CRTM's point is the street address (network.EXIT_COORDS)
                    lat, lon, _ = exit_coords(key, p.get("DENOMINACION"), lat, lon)
                out[key][kind].append({"name": p.get("DENOMINACION") or "", "lon": lon, "lat": lat, "level": level(p) or 0,
                                          "lift": "ascensor" in (p.get("DENOMINACION") or "").lower(),
                                          "access": p.get("ACCESOMINUSVALIDOS")})
        for f in features("vestibulos", mode):
            p, key = f["properties"], code_key.get(f["properties"]["CODIGOESTACION"])
            if key and f.get("geometry") and level(p) is not None:
                lon, lat = f["geometry"]["coordinates"][:2]
                out[key]["halls"].append({"lon": lon, "lat": lat, "level": level(p)})
        for f in features("andenes", mode):
            p, key = f["properties"], code_key.get(f["properties"]["CODIGOESTACION"])
            line = line_of_platform.get(p["CODIGOANDENCTM"])
            if key and line and f.get("geometry") and level(p) is not None:
                lon, lat = f["geometry"]["coordinates"][:2]
                out[key]["platforms"].append({"line": line, "lon": lon, "lat": lat, "level": level(p)})
    return out


def crtm_estimate(exit_: dict, halls: list[dict], platforms: list[dict], xy) -> float:
    e = xy(exit_["lon"], exit_["lat"])
    best = None
    for p in platforms:
        q = xy(p["lon"], p["lat"])
        via = [math.dist(e, xy(h["lon"], h["lat"])) + math.dist(xy(h["lon"], h["lat"]), q) for h in halls] or [math.dist(e, q)]
        t = S_PER_FLOOR * (abs(exit_["level"]) + abs(p["level"])) + S_PER_METRE * min(via)
        best = t if best is None else min(best, t)
    return best


def graph_times(key: str, exits: list[dict], platforms=None) -> dict[tuple[int, str], float]:
    """(exit index, line) -> seconds from the station's walking graph, for exits the graph has: to the nearest of
    the line's platforms, or of `platforms` (graph platform ids: one section's face, section_faces) if given."""
    slug, gf = GRAPHS[key]
    if not (LAB / gf).exists():
        return {}
    st = json.loads((LAB / f"{slug}.json").read_text())
    g = json.loads((LAB / gf).read_text())
    lon0, lat0 = st["origin"]
    xy = local(lat0, lon0)
    plat_line = {p["id"]: p["line"] for p in g["platforms"] if platforms is None or p["id"] in platforms}
    routes = {(r["from"], r["to"]): r for r in g["routes"]}
    out = {}
    for i, ex in enumerate(exits):
        ge = graph_entrance(key, ex, g["entrances"], xy)
        if ge is None:
            continue
        mode = "any" if ge["lift"] else "no_lift"
        for line in set(plat_line.values()):
            ts = [routes[(pid, ge["id"])][mode]["seconds"] for pid, l in plat_line.items()
                  if l == line and routes.get((pid, ge["id"])) and routes[(pid, ge["id"])][mode]]
            if ts:
                out[(i, line)] = min(ts)
    return out


def graph_changes(key: str) -> dict[str, dict[str, dict]]:
    """from line -> to line -> {seconds, min, max} from the station's walking graph, without lifts: the mean
    over the pairs of platforms (a pair only reachable by lift is left out)."""
    gf = LAB / GRAPHS[key][1]
    if not gf.exists():
        return {}
    g = json.loads(gf.read_text())
    plat_line = {p["id"]: p["line"] for p in g["platforms"]}
    times: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in g["routes"]:
        a, b = plat_line.get(r["from"]), plat_line.get(r["to"])
        if a and b and a != b and r["no_lift"]:
            times[(a, b)].append(r["no_lift"]["seconds"])
    out: dict[str, dict] = defaultdict(dict)
    for (a, b), ts in sorted(times.items()):
        out[a][b] = {"seconds": round(sum(ts) / len(ts)), "min": round(min(ts)), "max": round(max(ts))}
    return dict(out)


# ---------- step-free: the walking graph without stairs and escalators ----------
# The graph files keep their nodes (x, z, height), each node's kind and the lifts, not the links: the links are
# rebuilt here the way scripts/station_graph_gltf.py builds them (neighbours within LINK_M in plan and MAX_STEP
# in height, walked at WALK_MS; a lift joins the floors it stops at, at LIFT_S plus 1 s per metre), leaving out
# every stair and escalator node.
STEP_FREE_KINDS = ("floor", "passage")
LINK_M, MAX_STEP, WALK_MS = 1.6, 0.35, 1.34
LIFT_S, LIFT_MS, LIFT_REACH_M = 30 + 10, 1.0, 3.5
HOW = {"A": "lift", "S": "level", "R": "ramp"}  # CRTM ACCESOMINUSVALIDOS codes (read off the data, see above)


@lru_cache(maxsize=None)
def stepfree_graph(gf: str) -> tuple[list, dict, float]:
    """(adjacency [(node, seconds, by lift)], the graph, the graph's straight / grid time ratio) for one walking
    graph file. Dijkstra on the grid zig-zags; the graph's own routes were pulled taut, so step-free times are
    grid times times the graph's median ratio of the two."""
    g = json.loads((LAB / gf).read_text())
    X = [tuple(n) for n in g["nodes"]]
    kinds = g["node_kind"]
    adj: list[list] = [[] for _ in X]
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (x, z, _) in enumerate(X):
        if kinds[i] in STEP_FREE_KINDS:
            cells[(math.floor(x / LINK_M), math.floor(z / LINK_M))].append(i)
    for (cx, cz), ids in cells.items():
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for j in cells.get((cx + dx, cz + dz), ()):
                    xj, zj, yj = X[j]
                    for i in ids:
                        if j <= i:
                            continue
                        xi, zi, yi = X[i]
                        d = math.hypot(xi - xj, zi - zj)
                        if d <= LINK_M and abs(yi - yj) <= MAX_STEP:
                            s = math.hypot(d, yi - yj) / WALK_MS
                            adj[i].append((j, s, False))
                            adj[j].append((i, s, False))
    floor_ids = [i for i, k in enumerate(kinds) if k in STEP_FREE_KINDS]
    street_lift = {tuple(e["centre"]): e["nodes"][0] for e in g["entrances"] if e["lift"]}
    for lift in g["lifts"]:
        stops = []
        for h in lift["stops"]:
            near = [(math.hypot(X[i][0] - lift["x"], X[i][1] - lift["z"]), i) for i in floor_ids
                    if abs(X[i][2] - h) < 0.02 and math.hypot(X[i][0] - lift["x"], X[i][1] - lift["z"]) <= LIFT_REACH_M]
            if near:
                stops.append(min(near)[1])
        top = street_lift.get((lift["x"], lift["z"])) if lift["to_street"] else None
        ends = stops + ([top] if top is not None else [])
        for a in ends:
            for b in ends:
                if a != b:
                    adj[a].append((b, LIFT_S + abs(X[b][2] - X[a][2]) / LIFT_MS, True))
    ratios = sorted(r[m]["seconds"] / r[m]["grid_seconds"] for r in g["routes"] for m in ("any", "no_lift")
                    if r.get(m) and r[m].get("grid_seconds"))
    return adj, g, ratios[len(ratios) // 2] if ratios else 1.0


def _dijkstra(adj, sources) -> tuple[dict, dict]:
    """Seconds to every node from the nearest source, and whether that route takes a lift."""
    dist, lifted = {s: 0.0 for s in sources}, {s: False for s in sources}
    heap = [(0.0, s) for s in sources]
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist[u]:
            continue
        for v, w, by_lift in adj[u]:
            if d + w < dist.get(v, math.inf):
                dist[v], lifted[v] = d + w, lifted[u] or by_lift
                heapq.heappush(heap, (d + w, v))
    return dist, lifted


@lru_cache(maxsize=None)
def stepfree_searches(gf: str) -> dict[str, tuple[dict, dict]]:
    """Platform id -> step-free search from it (its step-free nodes)."""
    adj, g, _ = stepfree_graph(gf)
    kinds = g["node_kind"]
    return {p["id"]: _dijkstra(adj, [k for k in p["nodes"] if kinds[k] in STEP_FREE_KINDS]) for p in g["platforms"]}


def _reach(search, nodes, ratio) -> tuple[float, bool] | None:
    dist, lifted = search
    best = min(nodes, key=lambda k: dist.get(k, math.inf))
    return (dist[best] * ratio, lifted[best]) if best in dist else None


def graph_stepfree(key: str, exits: list[dict], platforms=None) -> tuple[dict[tuple[int, str], dict | None], set[int]]:
    """((exit index, line) -> {seconds, min, max, how, platforms} or None (no step-free route to any platform of the
    line), and the exits the graph has) from the station's walking graph; to `platforms` only (graph platform ids:
    one section's face, section_faces) if given."""
    slug, gf = GRAPHS[key]
    if not (LAB / gf).exists():
        return {}, set()
    st = json.loads((LAB / f"{slug}.json").read_text())
    _, g, ratio = stepfree_graph(gf)
    searches = stepfree_searches(gf)
    xy = local(st["origin"][1], st["origin"][0])
    plats = [p for p in g["platforms"] if platforms is None or p["id"] in platforms]
    lines = sorted({p["line"] for p in plats})
    out, matched = {}, set()
    for i, ex in enumerate(exits):
        ge = graph_entrance(key, ex, g["entrances"], xy)
        if ge is None:
            continue
        matched.add(i)
        for line in lines:
            got = [_reach(searches[p["id"]], ge["nodes"], ratio) for p in plats if p["line"] == line]
            out[(i, line)] = _summary(got)
    return out, matched


def _summary(got: list) -> dict | None:
    """Step-free routes to (or between) a line's platforms, None where there is none: their mean time, by lift or
    level, and whether they reach "all" the platforms or only "some" (one side of the track: Goya's street lifts each
    go down to one platform, so a lift exit serves one direction)."""
    ok = [x for x in got if x is not None]
    if not ok:
        return None
    ts = [s for s, _ in ok]
    return {"seconds": round(sum(ts) / len(ts)), "min": round(min(ts)), "max": round(max(ts)),
            "how": "lift" if any(lift for _, lift in ok) else "level", "platforms": "all" if len(ok) == len(got) else "some"}


def section_faces(key: str) -> dict[str, dict[str, list[str]]]:
    """line -> CRTM section -> the walking graph's platform ids its trains use, at a terminus two sections of a line
    share (SECTION_PLATFORMS in build_carriage_hints.py, read off the drawing). Estadio Metropolitano: Line 7 from
    Pitis (7a) on the central platform's north-east face, 7B from Hospital del Henares (7b) on its south-west face;
    the network calls both "7", and the graph marks both faces line "7". Empty for any other station."""
    from build_carriage_hints import SECTION_PLATFORMS

    faces = SECTION_PLATFORMS.get(key)
    if not faces or key not in GRAPHS or not (LAB / GRAPHS[key][1]).exists():
        return {}
    plat_line = {p["id"]: p["line"] for p in json.loads((LAB / GRAPHS[key][1]).read_text())["platforms"]}
    out: dict[str, dict[str, list[str]]] = defaultdict(dict)
    for section, pids in faces.items():
        for line in sorted({plat_line[p] for p in pids if p in plat_line}):
            out[line][section] = [p for p in pids if plat_line.get(p) == line]
    return dict(out)


def graph_changes_stepfree(key: str) -> dict[str, dict[str, dict | None]]:
    """from line -> to line -> {seconds, min, max, how, platforms} by lift and level floor only (see _summary), or
    None when no pair of the two lines' platforms has such a route."""
    gf = GRAPHS[key][1]
    if not (LAB / gf).exists():
        return {}
    _, g, ratio = stepfree_graph(gf)
    searches = stepfree_searches(gf)
    kinds = g["node_kind"]
    plats = g["platforms"]
    out: dict[str, dict] = defaultdict(dict)
    for a in sorted({p["line"] for p in plats}):
        for b in sorted({p["line"] for p in plats}):
            if a == b:
                continue
            got = [_reach(searches[p["id"]], [k for k in q["nodes"] if kinds[k] in STEP_FREE_KINDS], ratio)
                   for p in plats if p["line"] == a for q in plats if q["line"] == b]
            out[a][b] = _summary(got)
    return dict(out)


def main(out: Path = OUT) -> None:
    net = load_network()
    stations = crtm_stations()
    table, counts = {}, defaultdict(int)
    for key, d in sorted(stations.items()):
        st = net.stations[key]
        crtm_lines = sorted({l for l in st.lines if l in {p["line"] for p in d["platforms"]}})
        exits, inside = d["exits"], d["internal"]  # street entrances; passages and lifts inside (no way in)
        if not exits or not crtm_lines:
            continue
        xy = local(st.lat, st.lon)
        # Indices 0.. are the street exits, then the accesses inside: only the through-door lifts among those
        # are used, for the step-free route of the street door next to them.
        from_graph = graph_times(key, exits + inside) if key in GRAPHS else {}
        sf_graph, sf_matched = graph_stepfree(key, exits + inside) if key in GRAPHS else ({}, set())
        # Lines the graph has but the CRTM layers don't (Cercanias): graph times only.
        graph_only = sorted({l for i, l in from_graph if i < len(exits)} - set(crtm_lines))

        def line_rows(line: str, plats: list[dict], from_graph: dict, sf_graph: dict, sf_matched: set,
                      count: bool = True) -> list[dict]:
            """The line's exit rows: graph times where the graph has the exit, else the CRTM estimate to `plats`."""

            def stepfree(i: int, ex: dict, line: str, s: float) -> dict | None:
                sf = sf_graph.get((i, line)) if i in sf_matched else None
                if sf:  # a step-free route on the station's walking graph
                    return {**sf, "source": "graph"}
                if ex.get("access") in HOW:
                    # CRTM flags the exit; where the graph has it but finds no route (its lifts may be incomplete:
                    # Goya's "Ascensor exterior" stops at a hall), the flag stands, marked as not confirmed.
                    sf = {"seconds": round(s), "how": HOW[ex["access"]], "source": "crtm"}
                    if i in sf_matched:
                        sf["graph"] = "no_route"
                    return sf
                return None

            rows = []
            for i, ex in enumerate(exits):
                if (i, line) in from_graph:
                    s, src = from_graph[(i, line)], "graph"
                elif plats:
                    s, src = crtm_estimate(ex, d["halls"], plats, xy), "crtm"
                else:
                    continue
                counts[src] += count
                rows.append({"exit": ex["name"], "lat": round(ex["lat"], 6), "lon": round(ex["lon"], 6), "seconds": round(s), "source": src,
                             "stepfree": stepfree(i, ex, line, s)})
            # A lift reached from inside ("Ascensor no acceso independiente") is no street exit, but it is the
            # step-free way in through the street door next to it: that door's row gets the lift's route ("via").
            for j, ex in enumerate(inside):
                i = len(exits) + j
                if not THROUGH_DOOR_ACCESS.search(ex["name"]):
                    continue
                s = from_graph.get((i, line)) or (crtm_estimate(ex, d["halls"], plats, xy) if plats else None)
                sf = stepfree(i, ex, line, s) if s is not None else None
                if not sf:
                    continue
                for r in rows:
                    if r["stepfree"] is None and math.dist(xy(r["lon"], r["lat"]), xy(ex["lon"], ex["lat"])) <= THROUGH_DOOR_M:
                        r["stepfree"] = {**sf, "via": ex["name"]}
            for r in rows:
                counts["stepfree_" + (r["stepfree"]["source"] if r["stepfree"] else "none")] += count
            return rows

        lines, surface = {}, []
        for line in crtm_lines + graph_only:
            plats = [p for p in d["platforms"] if p["line"] == line]
            if plats and all(p["level"] >= 0 for p in plats):
                surface.append(line)
            lines[line] = line_rows(line, plats, from_graph, sf_graph, sf_matched)
        # A terminus two sections of a line share (section_faces): each section's trains stop at their own face, so
        # each gets rows timed from that face only. "lines" keeps the line's rows, to the nearest face of either.
        sections = {}
        for line, faces in section_faces(key).items():
            if line not in lines:
                continue
            plats = [p for p in d["platforms"] if p["line"] == line]
            sections[line] = {}
            for section, pids in sorted(faces.items()):
                sec_graph = graph_times(key, exits + inside, set(pids))
                sec_sf, sec_matched = graph_stepfree(key, exits + inside, set(pids))
                sections[line][section] = line_rows(line, plats, sec_graph, sec_sf, sec_matched, count=False)
        table[key] = {"modelled": key in GRAPHS, "lines": lines,
                      # the through-door lifts count: CRTM flags them, and they are a way in (through the door); lifts
                      # inside another building or below the street (INTERNAL_BY_STATION) don't
                      "crtm_accessible": sum(ex.get("access") in HOW for ex in exits)
                      + sum(ex.get("access") in HOW for ex in inside if THROUGH_DOOR_ACCESS.search(ex["name"]))}
        if sections:
            table[key]["sections"] = sections
        if surface:
            table[key]["surface_lines"] = surface  # every platform at street level: the stop itself is a way in
        if key in GRAPHS and (changes := graph_changes(key)):
            table[key]["changes"] = changes
        if key in GRAPHS and (sf_changes := graph_changes_stepfree(key)):
            table[key]["changes_stepfree"] = sf_changes
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "about": "In-station walking seconds, built by scripts/build_exit_times.py. lines: platform to exit per Metro "
                 "and Metro Ligero station, line and exit (line C: Cercanias, from walking graphs only), from the "
                 "station's walking graph where it has one, else 34 s per CRTM floor number plus 0.59 s per "
                 "straight-line metre through the best ticket hall. changes: platform to platform between lines, "
                 "from walking graphs without lifts, mean (min, max) over the two lines' platform pairs. stepfree (per exit row): "
                 "the way in without stairs or escalators (graph: lifts and level floors on the walking graph to every "
                 "platform of the line; crtm: the exit's CRTM ACCESOMINUSVALIDOS flag A/S/R), or null. changes_stepfree: "
                 "platform to platform by lift and level floor only (platforms: all or only some pairs), null when no pair has such a route. "
                 "Exits are street entrances only: the passages and lifts inside that CRTM lists as accesses too (Correspondencia "
                 "RENFE, Ascensor no acceso independiente) and the doors into other buildings (bus stations, Renfe halls, shops, car "
                 "parks: madridsim.gtfs.network.INTERNAL_BY_STATION) are left out; a lift reached through a street door next to it gives "
                 "that door its step-free route (stepfree.via: the lift). sections (at a terminus two sections of a line share: "
                 "Estadio Metropolitano 7a/7b, Puerta de Arganda 9A/9B): line -> CRTM section -> the same exit rows, timed from "
                 "that section's own platform face; lines keeps the nearest face of either.",
        "stations": table}, ensure_ascii=False, indent=0))
    n_changes = sum(len(v) for t in table.values() for v in t.get("changes", {}).values())
    print(f"{len(table)} stations, {sum(v['modelled'] for v in table.values())} with walking graphs; "
          f"{counts['graph']} exit-line times from graphs, {counts['crtm']} from the CRTM estimate; "
          f"{n_changes} line changes from graphs -> {out}")
    n_sf = [v for t in table.values() for row in t.get("changes_stepfree", {}).values() for v in row.values()]
    print(f"step-free exit rows: {counts['stepfree_graph']} from graphs, {counts['stepfree_crtm']} from CRTM flags, "
          f"{counts['stepfree_none']} not step-free; step-free line changes: "
          f"{sum(bool(v) and v['platforms'] == 'all' for v in n_sf)} between all platforms, "
          f"{sum(bool(v) and v['platforms'] == 'some' for v in n_sf)} only some, {sum(v is None for v in n_sf)} impossible")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=OUT, help=f"where to write the table (default {OUT.relative_to(ROOT)})")
    main(ap.parse_args().out)
