"""Public holidays and school holidays for Madrid, from small JSON files kept in the repo.

Public holidays: the City of Madrid's official working calendar ("Calendario laboral", datos.madrid.es,
dataset 300082-0-calendario_laboral, CC BY 4.0, (c) Ayuntamiento de Madrid). It lists every day from 2013
with national, Comunidad de Madrid and Madrid-city local holidays. Metro, EMT and Cercanías run their
Sunday/holiday timetable on all three kinds, so all of them go into config.HOLIDAYS. Other towns' local
holidays (Getafe, Alcalá, ...) are not in it. Refresh once a year, when the city publishes the next year
(usually in autumn): `uv run madridsim refresh-holidays`.

School holidays: calendar_data/school_holidays.json, kept by hand from the Comunidad de Madrid's yearly
school-calendar order in the BOCM (see the note inside the file). Nothing in the routing uses it yet.

No import of madridsim.config here: config imports this module to build HOLIDAYS.
"""

from __future__ import annotations

import csv
import io
import json
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Set

CALENDAR_DIR = Path(__file__).resolve().parent / "calendar_data"
HOLIDAYS_JSON = CALENDAR_DIR / "holidays.json"
SCHOOL_JSON = CALENDAR_DIR / "school_holidays.json"

CKAN_PACKAGE_URL = "https://datos.madrid.es/api/3/action/package_show?id=300082-0-calendario_laboral"
ATTRIBUTION = "Calendario laboral, Ayuntamiento de Madrid (datos.madrid.es), CC BY 4.0"


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


def holiday_kind(tipo: str, name: str = "") -> str:
    """'national', 'regional' (Comunidad de Madrid), 'local' (city of Madrid) or 'unknown'.

    The CSV's "Tipo de Festivo" is free text and not always filled ("Festivo de la Comunidad",
    "Traslado de la fiesta de la Comunidad de Madrid", or empty with the name saying it)."""
    t = _plain(tipo)
    if "nacional" in t:
        return "national"
    if "comunidad" in t:
        return "regional"
    if "local" in t or "ciudad" in t:
        return "local"
    n = _plain(name)
    if "comunidad" in n:
        return "regional"
    if "isidro" in n or "almudena" in n:
        return "local"
    return "unknown"


def parse_calendar_csv(text: str) -> List[Dict[str, str]]:
    """Holidays from the city's calendar CSV (UTF-8 with BOM, ';'-separated, one row per day, DD/MM/YYYY).

    A day is a holiday if its type column says "festivo" or it has a holiday type: the 2016 file marks
    16 May (San Isidro moved to Monday) "laborable" but types it as a local holiday."""
    text = text.lstrip("﻿")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    if not rows or not _plain(rows[0][0]).startswith("dia"):
        raise ValueError(f"unexpected calendar header: {rows[0] if rows else None!r}")
    out = []
    for r in rows[1:]:
        if len(r) < 3 or not r[0].strip():
            continue
        r = [c.strip() for c in r] + [""] * (5 - len(r))
        day, _weekday, kind, tipo, name = r[:5]
        if _plain(kind) != "festivo" and not tipo:
            continue
        d, m, y = (int(x) for x in day.split("/"))
        out.append({"date": date(y, m, d).isoformat(), "type": holiday_kind(tipo, name), "type_es": tipo, "name": name})
    out.sort(key=lambda h: h["date"])
    return out


def csv_resource_url(package: dict) -> str:
    """The CSV download in a CKAN package_show response (its filename changes every year)."""
    resources = (package.get("result") or {}).get("resources") or []
    csvs = [r for r in resources if str(r.get("format", "")).upper() == "CSV" and r.get("url")]
    if not csvs:
        raise ValueError("no CSV resource in the CKAN package")
    csvs.sort(key=lambda r: r.get("last_modified") or r.get("metadata_modified") or "", reverse=True)
    return csvs[0]["url"]


def refresh(path: Path = HOLIDAYS_JSON, timeout: float = 30) -> dict:
    """Download the current calendar CSV via CKAN and rewrite holidays.json. Returns the written document."""
    import httpx

    headers = {"User-Agent": "MadridMetroSim/0.1 (research; yearly holiday refresh)"}
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        pkg = client.get(CKAN_PACKAGE_URL)
        pkg.raise_for_status()
        url = csv_resource_url(pkg.json())
        resp = client.get(url)
        resp.raise_for_status()
    holidays = parse_calendar_csv(resp.content.decode("utf-8-sig"))
    years = sorted({h["date"][:4] for h in holidays})
    doc = {
        "source": url,
        "dataset": CKAN_PACKAGE_URL,
        "licence": "CC BY 4.0",
        "attribution": ATTRIBUTION,
        "fetched": time.strftime("%Y-%m-%d"),
        "years": [years[0], years[-1]] if years else [],
        "holidays": holidays,
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return doc


def load_holidays(path: Path = HOLIDAYS_JSON) -> List[Dict[str, str]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("holidays", [])
    except (OSError, ValueError):
        return []


def holiday_dates(path: Path = HOLIDAYS_JSON) -> Set[str]:
    return {h["date"] for h in load_holidays(path)}


def holiday_on(d: date, path: Path = HOLIDAYS_JSON) -> Optional[Dict[str, str]]:
    iso = d.isoformat()
    return next((h for h in load_holidays(path) if h["date"] == iso), None)


def load_school_calendar(path: Path = SCHOOL_JSON) -> List[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("courses", [])
    except (OSError, ValueError):
        return []


def school_day_off(d: date, path: Path = SCHOOL_JSON) -> Optional[bool]:
    """True if public schools have no classes on `d` (weekend, holiday period, non-teaching day, public
    holiday or outside the course), False on a school day, None if no course in the file covers `d`.
    Uses the primary/secondary dates (ESO starts a day later than primary; the first day counts as on)."""
    iso = d.isoformat()
    for course in load_school_calendar(path):
        if not course.get("from") <= iso <= course.get("to"):
            continue
        if d.weekday() >= 5 or iso in holiday_dates():
            return True
        start, end = course["classes"]["start"], course["classes"]["end"]
        if not start <= iso <= end:
            return True
        return any(p["start"] <= iso <= p["end"] for p in course.get("no_school", []))
    return None
