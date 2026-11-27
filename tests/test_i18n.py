"""The API's Spanish sentences (madridsim/i18n.py): English stays the default everywhere, `lang=es` switches the
sentences a request writes (alerts, preferences, commute headlines, evaluate errors) and translates the cached notes
(model assumptions, calibration notes, constant notes) on the way out; unknown notes stay English."""

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from madridsim import config, i18n
from madridsim.analysis import commute
from madridsim.analysis import scorecard as sc
from madridsim.routing import alerts, planner
from madridsim.routing import prefs as preferences
from madridsim.routing.montecarlo import Distributions

TZ = ZoneInfo("Europe/Madrid")


def test_parse_and_default():
    assert [i18n.parse(x) for x in ("es", "ES", "es-ES", "en", "fr", "", None)] == ["es", "es", "es", "en", "en", "en", "en"]
    assert i18n.current() == "en" and i18n.tr("Walk", "A pie") == "Walk"
    with i18n.using("es"):
        assert i18n.tr("Walk", "A pie") == "A pie" and i18n.spanish()
        assert i18n.plural(1, "{n} day", "{n} days", "{n} día", "{n} días") == "1 día"
        assert i18n.dec("0.35") == "0,35"
    assert i18n.current() == "en" and i18n.plural(3, "{n} day", "{n} days", "{n} día", "{n} días") == "3 days"


# ---------- cached notes ----------

CONSTANT_NOTES = [
    planner.LIVE_NOTE, alerts.MODEL_NOTE, preferences.STEP_FREE_NOTE,
    "Metro times use the gap between trains published for each line, with an expected wait of half that gap",
    *Distributions.default().notes,
    "Reliability uses default variability assumptions (not enough logged data yet)",
]


@pytest.mark.parametrize("note", CONSTANT_NOTES)
def test_constant_notes_have_spanish(note):
    assert i18n.note(note) == note  # English by default
    with i18n.using("es"):
        es = i18n.note(note)
    assert es != note and not es.startswith(note[:12])


def test_scorecard_notes_have_spanish(tmp_path):
    notes = sc.report(days=1, path=tmp_path / "none.sqlite")["notes"]
    with i18n.using("es"):
        assert all(i18n.note(n) != n for n in notes)


def test_generated_notes_by_pattern_and_part():
    with i18n.using("es"):
        assert i18n.note("Line 7B: no published headways, assumed ~4-7 min daytime") == \
            "Línea 7B: sin intervalos publicados; se suponen ~4-7 min de día"
        measured = i18n.note("Metro headways measured from logged arrivals in 41 of 96 line/time windows (lines 1, 6, 10); "
                             "the others use the published ones")
        assert measured.startswith("Intervalos de Metro medidos") and "(líneas 1, 6, 10)" in measured
        # the calibration's note: measured parts joined with "; " and a fixed tail, each part translated
        cal = i18n.note("Metro irregularity measured on 5120 gaps over 13 lines (CV 0.42 overall), 210 line/day type/hour "
                        "cells with 30+ gaps of their own; EMT bus ride-time spread measured on 800 vehicle runs (0.21 on a "
                        "5 min ride, 0.12 on 30 min); Cercanías lateness measured from 900 logged Renfe trips (85% of stops "
                        "on time, otherwise 3 min late on average), 40 day type/hour cells with 30+ trips of their own; "
                        "cells with fewer samples lean on their line's or mode's figure; other variability uses defaults")
        parts = cal.split("; ")
        assert len(parts) == 5 and "CV 0,42" in parts[0] and parts[1].startswith("Dispersión del tiempo de viaje de los autobuses EMT")
        assert "85 % de las paradas a tiempo" in parts[2] and parts[4] == "el resto de la variabilidad usa valores por defecto"
        assert i18n.note("Something new the server says") == "Something new the server says"  # unknown: stays English


# ---------- sentences written per request ----------

def _leg():
    return {"type": "ride", "mode": "emt", "line": "27", "from": "Cibeles", "to": "Castellana",
            "from_stop": "E:1928", "to_stop": "E:2001", "depart": 1000.0, "arrive": 2000.0}


def test_alert_summary_and_note_in_spanish():
    alert = {"alert_id": "a", "effect": "DETOUR", "header": "Obras: Huerta de Castañeda. Desvío", "lines": ("27",)}
    assert alerts.classify(alert, _leg())["summary"] == "Line 27 is diverted (Obras: Huerta de Castañeda)"
    with i18n.using("es"):
        assert alerts.classify(alert, _leg())["summary"] == "La línea 27 va desviada (Obras: Huerta de Castañeda)"
        moved = {**alert, "effect": "STOP_MOVED", "stop_ids": ["1928"]}
        assert "ha trasladado tu parada de subida (Cibeles)" in alerts.classify(moved, _leg())["summary"]
        its = [{"sim": {"on_time": None, "p90": 30, "p50": 25}},
               {"sim": {"on_time": None, "p90": 29, "p50": 24}, "alert_penalty_min": 5, "alert_reason": "La línea 27 va desviada"}]
        alerts.explain(its)
        assert its[1]["alert_note"] == "La línea 27 va desviada; otra opción queda primera"  # it'd be first without the alert


def test_preference_reasons_in_spanish():
    it = {"vehicles": 3, "legs": [{"type": "walk", "metres": 780}], "step_free": {"penalty_min": 10}}
    p = preferences.Prefs(fewer_changes=True, less_walking=True, step_free=True)
    preferences.penalize(it, p)
    assert it["pref_reason"] == "2 changes, 10 min walking, step-free steps not verified"
    with i18n.using("es"):
        preferences.penalize(it, p)
    assert it["pref_reason"] == "2 transbordos, 10 min a pie, pasos sin escalones no verificados"
    with i18n.using("es"):
        assert preferences._public(None, "Sol: ")["text"] == "Sol: no se conoce ningún camino sin escalones"


def _day(date, actual, p50=29.0, p90=34.0, late=False):
    return {"date": date, "plan_id": 1, "actual_minutes": actual, "predicted": {"p50": p50, "p90": p90}, "late": late,
            "promise": "p90", "said": 0.9, "vs_p50_min": actual - p50, "partly_observed": False}


def test_commute_headline_and_when_in_spanish():
    days = [_day("2026-10-22", 30.0), _day("2026-10-23", 39.0, late=True)]
    en = commute.summarise("Casa → Trabajo", days)["headline"]
    assert en == "Your Casa → Trabajo trip took 34 min on average (we said 29); it was late against our 9-in-10 time on 1 of 2 days."
    with i18n.using("es"):
        es = commute.summarise("Casa → Trabajo", days)["headline"]
        now = datetime(2026, 10, 27, 15, 0, tzinfo=TZ).timestamp()
        assert commute._when(now + 18 * 3600, now) == "mañana a las 09:00"
        assert commute._when(now + 6 * 86400, now) == "el lunes a las 15:00"
    assert es == ("Tu viaje Casa → Trabajo tardó 34 min de media (dijimos 29); llegó tarde respecto a nuestro tiempo de "
                  "9 de cada 10 1 de 2 días.")


def test_track_limit_is_a_value_error_with_its_own_class(tmp_path):
    path = tmp_path / "scorecard.sqlite"
    work = {"lat": 40.4466, "lon": -3.6926}
    for k in range(commute.MAX_TRACKED):
        commute.track({"lat": 40.40 + k / 100, "lon": -3.70}, work, "09:00", path=path)
    with i18n.using("es"), pytest.raises(commute.TrackLimit, match="como máximo 10"):
        commute.track({"lat": 40.30, "lon": -3.70}, work, "09:00", path=path)


# ---------- the endpoints ----------

def test_plan_endpoint_lang(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    seen = []

    def fake_plan(*a, **k):
        seen.append(i18n.current())  # the plan is written in the request's language
        return {"itineraries": [], "depart": a[4], "assumptions": [planner.LIVE_NOTE, "Unknown note"]}

    monkeypatch.setattr(server, "plan", fake_plan)
    monkeypatch.setattr(server, "_distributions", Distributions.default)
    client, ll = TestClient(server.app), "from_lat=40.41&from_lon=-3.70&to_lat=40.46&to_lon=-3.69"
    en = client.get(f"/api/plan?{ll}&depart={time.time() + 3600}").json()
    es = client.get(f"/api/plan?{ll}&depart={time.time() + 3600}&lang=es").json()
    assert seen == ["en", "es"] and i18n.current() == "en"
    assert en["assumptions"] == [planner.LIVE_NOTE, "Unknown note"]
    assert es["assumptions"][0].startswith("La primera subida usa los tiempos de llegada en directo")
    assert es["assumptions"][1] == "Unknown note"


def test_evaluate_error_and_scorecard_notes_in_spanish(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from madridsim.api import server

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(server, "_distributions", Distributions.default)
    client = TestClient(server.app)
    body = {"from": {"lat": 40.41, "lon": -3.70}, "to": {"lat": 40.46, "lon": -3.69}, "rides": []}
    assert client.post("/api/evaluate", json=body).json()["detail"] == "Add at least one ride"
    assert client.post("/api/evaluate?lang=es", json=body).json()["detail"] == "Añade al menos un viaje"
    monkeypatch.setattr(server, "_cached", lambda key, build: sc.report(days=1, path=tmp_path / "none.sqlite"))
    en = client.get("/api/scorecard?days=1").json()["notes"]
    es = client.get("/api/scorecard?days=1&lang=es").json()["notes"]
    assert en[0].startswith("Predictions are scored") and es[0].startswith("Las predicciones se puntúan")
