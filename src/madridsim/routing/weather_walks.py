"""Weather on journey plans: in rain, snow or heat, walking is a little slower and options with less walking in the
open rank higher, and the plan says why ("Raining: options with less walking first").

The weather comes from the logger's weather_hourly table (Open-Meteo, three points: centre, north, south): the row
for the trip's hour when one is logged (the logger keeps today's forecast and the past), else, for a trip within
the next hour, the latest logged hour (current conditions). Beyond that nothing is known and nothing changes.

Conditions (THRESHOLDS; precipitation is the hour's total in mm):
- rain: >= 0.5 mm, or a rain / shower / thunderstorm weather code with any precipitation; heavy rain: >= 4 mm
- snow: a snow weather code with any precipitation
- heat: >= 32 °C; extreme heat: >= 36 °C
Each sets a walking-speed factor (walks and the simulation's walking at speed x factor, through the request's
travel preferences) and a ranking penalty per minute of walking outside (walks to, from and between stops on the
street; changes inside a station don't count), added to it["context_penalty_min"]. The factors are judgement
(published pedestrian studies find a few percent slower in rain), not fitted from the logs.
"""

from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import replace

from madridsim.i18n import dec, tr

CURRENT_WITHIN_S = 3600
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | set(range(95, 100))
SNOW_CODES = set(range(71, 78)) | {85, 86}
# kind -> (walk speed factor, ranking minutes per minute walked outside)
EFFECTS = {
    "rain": (0.95, 0.5),
    "heavy_rain": (0.90, 1.0),
    "snow": (0.80, 1.0),
    "heat": (0.95, 0.5),
    "extreme_heat": (0.90, 1.0),
}
RAIN_MM, HEAVY_MM, HEAT_C, EXTREME_C = 0.5, 4.0, 32.0, 36.0


def classify(row: dict) -> str | None:
    p, code, temp = row.get("precipitation_mm") or 0.0, row.get("weather_code"), row.get("temperature_c")
    if code in SNOW_CODES and p > 0:
        return "snow"
    if p >= HEAVY_MM:
        return "heavy_rain"
    if p >= RAIN_MM or (code in RAIN_CODES and p > 0):
        return "rain"
    if temp is not None and temp >= EXTREME_C:
        return "extreme_heat"
    if temp is not None and temp >= HEAT_C:
        return "heat"
    return None


def load(conn, start_ts: float, now: float | None = None) -> dict | None:
    """{point: row} for the trip's hour (source "forecast" / "archive"), else the latest hour for a trip within
    CURRENT_WITHIN_S of now (as "current"); None when nothing applies."""
    if conn is None:
        return None
    now = time.time() if now is None else now
    hour = int(start_ts // 3600 * 3600)
    cols = ("point", "ts", "temperature_c", "precipitation_mm", "rain_mm", "weather_code", "wind_kmh", "source")
    try:
        rows = conn.execute(f"SELECT {', '.join(cols)} FROM weather_hourly WHERE ts = ?", (hour,)).fetchall()
        basis = "forecast"
        if not rows and abs(start_ts - now) <= CURRENT_WITHIN_S:
            latest = conn.execute("SELECT MAX(ts) FROM weather_hourly WHERE ts <= ?", (now,)).fetchone()[0]
            if latest is not None and now - latest <= 2 * 3600:
                rows = conn.execute(f"SELECT {', '.join(cols)} FROM weather_hourly WHERE ts = ?", (latest,)).fetchall()
                basis = "current"
    except sqlite3.Error:
        return None
    if not rows:
        return None
    # basis: "forecast" (the logger's forecast for that hour), "observed" (the archive's value, filled in a day or
    # so later) or "current" (the latest hour, for a trip within the hour)
    return {r[0]: {**dict(zip(cols, r)), "basis": basis if basis == "current" or r[7] != "archive" else "observed"}
            for r in rows}


POINTS = {"centre": (40.4168, -3.7038), "north": (40.4669, -3.6890), "south": (40.3480, -3.7100)}


def at(weather: dict | None, lat: float, lon: float) -> dict | None:
    """The nearest point's conditions with their effect: {kind, walk_factor, per_min, ...row}, or None (fine
    weather, or nothing known)."""
    if not weather:
        return None
    point = min(weather, key=lambda p: math.hypot(POINTS.get(p, (0, 0))[0] - lat, POINTS.get(p, (0, 0))[1] - lon))
    row = weather[point]
    kind = classify(row)
    if kind is None:
        return None
    factor, per_min = EFFECTS[kind]
    return {**row, "kind": kind, "walk_factor": factor, "per_min": per_min}


def adjust_prefs(prefs, wx: dict | None):
    """The travel preferences to plan with: the walking speed times the weather's factor (None stays None in
    fine weather)."""
    if not wx:
        return prefs
    from madridsim.routing import prefs as preferences

    base = prefs or preferences.Prefs()
    return replace(base, walk_speed=base.walk_speed * wx["walk_factor"])


def outdoor_minutes(it: dict) -> float:
    """Minutes walked on the street: walks to and from stops and street changes (not changes inside a station),
    without the in-station part of a walk (entry_s)."""
    s = 0.0
    for l in it["legs"]:
        if l["type"] == "walk":
            s += max(0.0, (l.get("seconds") or 0) - (l.get("entry_s") or 0))
        elif l["type"] == "transfer" and l.get("kind") in ("walk", "bike"):  # a BiciMAD leg is outside too
            s += l.get("seconds") or 0
    return s / 60


def annotate(it: dict, wx: dict | None) -> dict:
    """it["weather_walk"] = {minutes, penalty_min} and the ranking penalty, in rain / snow / heat."""
    if not wx:
        return it
    mins = outdoor_minutes(it)
    pen = round(mins * wx["per_min"], 1)
    it["weather_walk"] = {"minutes": round(mins, 1), "penalty_min": pen, "kind": wx["kind"]}
    if pen > 0:
        it["context_penalty_min"] = it.get("context_penalty_min", 0) + pen
        it.setdefault("context_reasons", []).append("weather")
    return it


def service_note(wx: dict | None) -> list[dict]:
    if not wx:
        return []
    from datetime import datetime

    hour = datetime.fromtimestamp(wx["ts"]).strftime("%H:%M")
    basis = (tr(f"forecast for {hour}", f"previsión para las {hour}") if wx["basis"] == "forecast"
             else tr(f"recorded for {hour}", f"registrado a las {hour}") if wx["basis"] == "observed"
             else tr(f"conditions at {hour}", f"tiempo a las {hour}"))
    p, t = wx.get("precipitation_mm") or 0.0, wx.get("temperature_c")
    what = {
        "rain": tr(f"Raining ({dec(f'{p:.1f}')} mm/h, {basis})", f"Llueve ({dec(f'{p:.1f}')} mm/h, {basis})"),
        "heavy_rain": tr(f"Heavy rain ({dec(f'{p:.1f}')} mm/h, {basis})", f"Lluvia fuerte ({dec(f'{p:.1f}')} mm/h, {basis})"),
        "snow": tr(f"Snow ({basis})", f"Nieve ({basis})"),
        "heat": tr(f"Hot ({t:.0f} °C, {basis})", f"Calor ({t:.0f} °C, {basis})"),
        "extreme_heat": tr(f"Very hot ({t:.0f} °C, {basis})", f"Mucho calor ({t:.0f} °C, {basis})"),
    }[wx["kind"]]
    slower = round((1 - wx["walk_factor"]) * 100)
    text = tr(f"{what}: options with less walking first; walks timed {slower}% slower",
              f"{what}: primero las opciones con menos trayecto a pie; trayectos a pie un {slower} % más lentos")
    return [{"kind": "weather", "weather": wx["kind"], "basis": wx["basis"], "temperature_c": t, "precipitation_mm": p,
             "at": wx["ts"], "text": text}]
