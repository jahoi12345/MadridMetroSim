"""The API's languages: English (the default) and Spanish, for the sentences the server writes (plan notes, alert
notes, step-free texts, commute headlines, ...). Names (stations, lines, streets) and EMT / Renfe notice texts are
Spanish already and stay as they are.

An endpoint that writes sentences takes an optional `lang` query parameter and runs inside `using(lang)`; the code
that composes a sentence for that request picks its language with `tr(english, spanish)`. Without `using` (the
CLI, tests, background loops) everything stays English.

Notes built once and cached (the day's model assumptions, the calibration's notes, constant notes such as
STEP_FREE_NOTE) can't be written per request, so the endpoint translates them on the way out with `notes()`: by
exact text, else by pattern, else part by part ("; "-separated). A note it doesn't know stays English.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar

LANGS = ("en", "es")
_LANG: ContextVar[str] = ContextVar("madridsim_lang", default="en")


def parse(lang: str | None) -> str:
    """'es', 'es-ES', 'ES' -> 'es'; anything else (None, 'en', unknown) -> 'en'."""
    return "es" if (lang or "").strip().lower()[:2] == "es" else "en"


def current() -> str:
    return _LANG.get()


def spanish() -> bool:
    return _LANG.get() == "es"


@contextmanager
def using(lang: str | None):
    """Run the block in `lang` (parsed; English when None)."""
    token = _LANG.set(parse(lang))
    try:
        yield
    finally:
        _LANG.reset(token)


def tr(en: str, es: str) -> str:
    """The sentence in the request's language."""
    return es if _LANG.get() == "es" else en


def plural(n: int, en_one: str, en_other: str, es_one: str, es_other: str) -> str:
    """'1 day' / '3 days' / '1 día' / '3 días' (the forms take {n})."""
    form = (es_one if n == 1 else es_other) if spanish() else (en_one if n == 1 else en_other)
    return form.format(n=n)


def dec(x: str) -> str:
    """A number written by Python ('0.35') with the Spanish decimal comma ('0,35')."""
    return x.replace(".", ",") if spanish() else x


# ---------- cached notes, translated on the way out ----------

_MODE_ES = {"Metro": "Metro", "EMT bus": "los autobuses EMT", "Cercanías": "Cercanías", "Metro Ligero": "Metro Ligero"}

_EXACT = {
    # routing/model.py
    "Metro times use the gap between trains published for each line, with an expected wait of half that gap":
        "Los tiempos de Metro usan el intervalo entre trenes publicado para cada línea, con una espera media de la "
        "mitad de ese intervalo",
    # routing/montecarlo.py
    "Reliability uses default variability assumptions (not yet calibrated from logs)":
        "La fiabilidad usa una variabilidad supuesta por defecto (aún sin calibrar con los registros)",
    "Reliability uses default variability assumptions (not enough logged data yet)":
        "La fiabilidad usa una variabilidad supuesta por defecto (aún no hay bastantes datos registrados)",
    "cells with fewer samples lean on their line's or mode's figure":
        "las celdas con menos muestras se apoyan en la cifra de su línea o modo",
    "other variability uses defaults": "el resto de la variabilidad usa valores por defecto",
    # routing/planner.py LIVE_NOTE
    "The first boarding uses live arrival times (Metro platform displays, EMT estimates) where available, with about "
    "a minute of uncertainty; a later ride reached within about 10 minutes (30 at a logged bus stop) is timed with the "
    "trains the displays show coming or the bus estimates, less certain the further ahead; other rides use the "
    "expected wait":
        "La primera subida usa los tiempos de llegada en directo (pantallas de los andenes de Metro, estimaciones de "
        "EMT) cuando los hay, con un minuto de incertidumbre más o menos; un viaje posterior al que se llega en unos "
        "10 minutos (30 en una parada de autobús registrada) se calcula con los trenes que anuncian las pantallas o "
        "con las estimaciones del autobús, con menos certeza cuanto más lejos; el resto usa la espera esperada",
    # routing/alerts.py MODEL_NOTE
    "Bus rides under an active EMT service alert are simulated with a wider spread (detour: gap irregularity x1.3 and "
    "ride-time spread x1.5; moved stop you use: up to 2 min to find it; reduced service: gaps x1.5) and ranked as if "
    "3-20 min slower; these factors are conservative guesses, not fitted (no logged rides during alerts yet)":
        "Los viajes en autobús con un aviso de EMT activo se simulan con más dispersión (desvío: irregularidad de los "
        "intervalos x1,3 y dispersión del viaje x1,5; parada trasladada que usas: hasta 2 min para encontrarla; "
        "servicio reducido: intervalos x1,5) y se ordenan como si tardaran 3-20 min más; son estimaciones prudentes, "
        "no ajustadas (aún no hay viajes registrados durante avisos)",
    # routing/prefs.py STEP_FREE_NOTE
    "Step-free: entrances, lifts and line changes come from the station walking models (lift and level routes) where "
    "a station has one, else from CRTM's accessible-entrance flags and Renfe's accessible-station flags; EMT buses "
    "are low-floor. Street kerbs and slopes aren't modelled":
        "Sin escalones: los accesos, ascensores y transbordos salen de los modelos de recorrido de cada estación "
        "(rutas con ascensor o a nivel) cuando la estación lo tiene; si no, de los accesos accesibles que marca el CRTM "
        "y de las estaciones accesibles que marca Renfe; los autobuses EMT son de piso bajo. No se modelan bordillos "
        "ni cuestas",
    # analysis/scorecard.py report notes
    "Predictions are scored as served (walking spread included) against a replay of the logged vehicles in which "
    "walks and changes take their planned time.":
        "Las predicciones se puntúan tal como se mostraron (con la variación al caminar incluida) frente a una "
        "repetición de los vehículos registrados, en la que los trayectos a pie y los transbordos duran lo previsto.",
    "Without a deadline a plan's promise is \"9 in 10 arrive by\" its p90 time; with one, its chance of arriving on "
    "time.":
        "Sin hora de llegada, lo que promete un plan es «9 de cada 10 llegan antes de» su tiempo p90; con hora de "
        "llegada, su probabilidad de llegar a tiempo.",
    "Trips from history are planned as of each past day with only the data logged before it (no live arrivals), "
    "then replayed on what ran that day.":
        "Los viajes del historial se planifican como se habría hecho cada día pasado, solo con los datos registrados "
        "hasta entonces (sin llegadas en directo), y se repiten sobre lo que circuló ese día.",
}

_PATTERNS = [
    # routing/model.py
    (re.compile(r"Line (.+?): no published headways, assumed ~4-7 min daytime"),
     lambda m: f"Línea {m[1]}: sin intervalos publicados; se suponen ~4-7 min de día"),
    # routing/measured.py
    (re.compile(r"Metro headways measured from logged arrivals in (\d+) of (\d+) line/time windows \(lines (.+)\); "
                r"the others use the published ones"),
     lambda m: f"Intervalos de Metro medidos con las llegadas registradas en {m[1]} de {m[2]} franjas de línea y hora "
               f"(líneas {m[3]}); el resto usa los publicados"),
    # routing/montecarlo.py, the calibration's parts
    (re.compile(r"(.+?) irregularity measured on (\d+) gaps over (\d+) lines \(CV ([\d.]+) overall\), (\d+) "
                r"line/day type/hour cells with (\d+)\+ gaps of their own"),
     lambda m: f"Irregularidad de {_MODE_ES.get(m[1], m[1])} medida en {m[2]} intervalos de {m[3]} líneas (CV "
               f"{m[4].replace('.', ',')} en conjunto), {m[5]} celdas de línea, tipo de día y hora con {m[6]}+ "
               f"intervalos propios"),
    (re.compile(r"(.+?) ride-time spread measured on (\d+) vehicle runs \(([\d.]+) on a 5 min ride, ([\d.]+) on 30 min\)"),
     lambda m: f"Dispersión del tiempo de viaje de {_MODE_ES.get(m[1], m[1])} medida en {m[2]} recorridos "
               f"({m[3].replace('.', ',')} en un viaje de 5 min, {m[4].replace('.', ',')} en uno de 30 min)"),
    (re.compile(r"Cercanías lateness measured from (\d+) logged Renfe trips \((\d+)% of stops on time, otherwise "
                r"(\d+) min late on average\), (\d+) day type/hour cells with (\d+)\+ trips of their own"),
     lambda m: f"Retrasos de Cercanías medidos en {m[1]} trenes de Renfe registrados (el {m[2]} % de las paradas a "
               f"tiempo y, si no, {m[3]} min tarde de media), {m[4]} celdas de tipo de día y hora con {m[5]}+ trenes "
               f"propios"),
]


def _one(text: str) -> str | None:
    if text in _EXACT:
        return _EXACT[text]
    for rx, fill in _PATTERNS:
        m = rx.fullmatch(text)
        if m:
            return fill(m)
    return None


def note(text: str) -> str:
    """A cached note in the request's language (unchanged in English, or when it isn't known)."""
    if not spanish() or not isinstance(text, str):
        return text
    whole = _one(text)
    if whole is not None:
        return whole
    parts = text.split("; ")
    if len(parts) > 1:
        done = [_one(p) for p in parts]
        if any(d is not None for d in done):
            return "; ".join(d if d is not None else p for d, p in zip(done, parts))
    return text


def notes(texts: list) -> list:
    return [note(t) for t in texts]
