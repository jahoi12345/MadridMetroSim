"""Service alerts in plans (routing/alerts.py): matching, timing, ranking, the widened model, labels."""

import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from madridsim import config
from madridsim.logger import emt_alerts, seen, store
from madridsim.routing import alerts, transfers
from madridsim.routing.model import Stop
from madridsim.routing.montecarlo import Distributions, simulate

T = 1_793_100_000.0  # a Tuesday morning in late October 2026
URL = "http://feeds.emtmadrid.es:8082/docs/"


def _alert(line, effect="DETOUR", start=T - 3600, end=T + 3600, url=URL + "20261027-O-Hortaleza.pdf",
           header="Obras: Hortaleza. Afectada línea 3 de EMT.", stop_ids=(), aid=None):
    return {"alert_id": aid or f"X-{line}-{effect}", "notice_id": "X", "cause": "CONSTRUCTION", "effect": effect,
            "header": header, "description": "Desvío por obras.", "url": url, "start": start, "end": end,
            "periods": [(start, end)], "lines": [line], "stop_ids": list(stop_ids)}


def _bus(line="27", depart=T, ride=900, from_stop="E:100", to_stop="E:200", path=None):
    return {"type": "ride", "mode": "emt", "line": line, "kind": "frequency", "headway": 480, "wait": 240,
            "ready": depart - 240, "depart": depart, "arrive": depart + ride, "ride_seconds": ride,
            "from_stop": from_stop, "to_stop": to_stop, "from": "Embajadores", "to": "Plaza de Castilla",
            "path": path or [(40.40, -3.70), (40.41, -3.70)]}


def _it(*legs):
    return {"legs": [dict(l) for l in legs], "summary": " → ".join(l.get("line", "walk") for l in legs)}


# ---------- matching ----------

def test_line_matches_exactly_not_zero_padded():
    book = alerts.AlertBook(emt=[_alert("001"), _alert("27")])
    it = alerts.annotate(_it(_bus("1")), book)
    assert "alerts" not in it["legs"][0]  # line "001" is a different line from line "1"
    it = alerts.annotate(_it(_bus("001")), book)
    assert [a["alert_id"] for a in it["legs"][0]["alerts"]] == ["X-001-DETOUR"]
    it = alerts.annotate(_it(_bus("27")), book)
    assert it["legs"][0]["alerts"][0]["summary"] == "Line 27 is diverted (Obras: Hortaleza)"


def test_only_alerts_active_during_the_ride():
    later = _alert("27", start=T + 7200, end=T + 9000)
    earlier = _alert("27", start=T - 9000, end=T - 3600, aid="old")
    unbounded = _alert("27", start=None, end=None, aid="open")
    unbounded["periods"] = [(None, None)]
    it = alerts.annotate(_it(_bus("27")), alerts.AlertBook(emt=[later, earlier, unbounded]))
    assert [a["alert_id"] for a in it["legs"][0]["alerts"]] == ["open"]
    # a ride that runs into the period counts (the period starts before it gets off)
    starts_mid_ride = _alert("27", start=T + 600, end=T + 7200, aid="mid")
    it = alerts.annotate(_it(_bus("27", ride=900)), alerts.AlertBook(emt=[starts_mid_ride]))
    assert it["legs"][0]["alerts"][0]["alert_id"] == "mid"
    # several periods: only the one covering the ride matters
    gaps = _alert("27", start=T - 7200, end=T + 7200, aid="gaps")
    gaps["periods"] = [(T - 7200, T - 3600), (T + 3600, T + 7200)]
    assert "alerts" not in alerts.annotate(_it(_bus("27")), alerts.AlertBook(emt=[gaps]))["legs"][0]


def test_rail_legs_and_walks_are_left_alone():
    metro = dict(_bus("1"), mode="metro")
    walk = {"type": "walk", "metres": 100, "seconds": 80, "path": [(40.4, -3.7)]}
    it = alerts.annotate(_it(walk, metro), alerts.AlertBook(emt=[_alert("1")]))
    assert all("alerts" not in l for l in it["legs"]) and "alert_penalty_min" not in it


def test_stop_moved_counts_only_at_your_stop():
    moved = _alert("27", "STOP_MOVED", url=URL + "20261007-TP-1928-Embajadores.pdf",
                   header="Traslado de Parada: Embajadores. Afectadas 5 líneas de EMT.")
    assert alerts.stop_codes(moved) == {"1928"}
    mine = alerts.annotate(_it(_bus("27", from_stop="E:1928")), alerts.AlertBook(emt=[moved]))
    leg = mine["legs"][0]
    assert leg["alerts"][0]["severity"] == "avoid" and leg["alerts"][0]["stop"] == "boarding"
    assert leg["alerts"][0]["summary"].startswith("Line 27 has moved its stop at your boarding stop (Embajadores)")
    assert leg["alert_model"]["extra_board_s"] == 120 and leg["alert_model"]["extra_alight_s"] == 0
    assert mine["alert_penalty_min"] == 3
    passing = alerts.annotate(_it(_bus("27", from_stop="E:1", to_stop="E:2")), alerts.AlertBook(emt=[moved]))
    leg = passing["legs"][0]
    assert leg["alerts"][0]["severity"] == "info" and "alert_model" not in leg and "alert_penalty_min" not in passing
    # no stop named: it may be yours
    vague = _alert("27", "STOP_MOVED", url=None, header="Traslado de parada.")
    it = alerts.annotate(_it(_bus("27")), alerts.AlertBook(emt=[vague]))
    assert it["alert_penalty_min"] == 3 and it["legs"][0]["alert_model"]["extra_alight_s"] == 120


def test_restored_and_minor_notices_are_shown_only():
    restored = _alert("83", "DETOUR", url=URL + "20261023-FO-Avenida-Betanzos.pdf",
                      header="Finalización de obras en avenida de Betanzos. Afectada línea 83 de EMT.")
    other = _alert("83", "OTHER_EFFECT", aid="new-stop", url=URL + "20261023-CP-51323-Plaza-Independencia.pdf")
    timetable = _alert("83", "MODIFIED_SERVICE", aid="horarios")
    it = alerts.annotate(_it(_bus("83")), alerts.AlertBook(emt=[restored, other, timetable]))
    leg = it["legs"][0]
    assert {a["alert_id"]: a["severity"] for a in leg["alerts"]} == {
        restored["alert_id"]: "info", "new-stop": "info", "horarios": "caution"}
    assert leg["alerts"][0]["alert_id"] == "horarios"  # most severe first
    assert leg["alert_model"] == {"gap_cv_factor": 1.15, "ride_sd_factor": 1.15}  # caution widens, no penalty
    assert "alert_penalty_min" not in it


# ---------- the logged tables ----------

def test_load_reads_the_logged_alerts_over_the_horizon(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GTFS_DIR", tmp_path / "none")
    emt_alerts.route_lines.cache_clear()
    conn = store.connect(tmp_path / "t.sqlite")
    monkeypatch.setattr(seen.time, "time", lambda: T)

    def row(line, route, start, end):
        return {"notice_id": "N", "active_start": start, "active_end": end, "active_periods": f"[[{start}, {end}]]",
                "cause": "CONSTRUCTION", "effect": "DETOUR", "header": "Obras: X.", "description": None, "url": None,
                "entities": [(route, line, None, None)]}
    logged = {"N-27": row("27", "027", T - 600, T + 600), "N-1": row("1", "001", T + 5400, T + 9000),
              "N-001": row("001", "361", T + 20 * 3600, T + 21 * 3600)}
    emt_alerts.store_alerts(conn, logged, T - 60)
    store.record_poll(conn, "emt_alerts", T - 60, True, 200, len(logged))
    book = alerts.load(conn, T)
    assert sorted(a["alert_id"] for a in book.emt) == ["N-1", "N-27"]  # the 001's is beyond the horizon
    assert alerts.load(conn, T - 5 * 3600).emt == []  # the whole horizon before the first poll: nothing known
    # a ride on line 1 in an hour and a half meets the 1's; one on 001 doesn't
    assert alerts.annotate(_it(_bus("1", depart=T + 5600)), book)["legs"][0]["alerts"][0]["alert_id"] == "N-1"
    assert "alerts" not in alerts.annotate(_it(_bus("001", depart=T + 5600)), book)["legs"][0]


def test_load_without_alert_tables_is_empty(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "empty.sqlite")
    assert not alerts.load(conn, T) and not alerts.load(None, T)


# ---------- roadworks ----------

def test_roadworks_within_50_m_of_the_bus_path():
    path = [(40.4000, -3.7000), (40.4100, -3.7000)]  # 1.1 km due north
    near = {"id": "a", "lat": 40.4050, "lon": -3.7000 + 40 / 84_800, "nom_tipo": "Obras en la vía", "descripcion": "Calle X"}
    far = {"id": "b", "lat": 40.4050, "lon": -3.7000 + 80 / 84_800, "nom_tipo": "Obras", "descripcion": "Calle Y"}
    beyond = {"id": "c", "lat": 40.4110, "lon": -3.7000, "nom_tipo": "Obras", "descripcion": "Calle Z"}  # 111 m past the end
    it = alerts.annotate(_it(_bus("27", path=path)), alerts.AlertBook(incidents=[near, far, beyond]))
    works = it["legs"][0]["roadworks"]
    assert [w["id"] for w in works] == ["a"] and 35 <= works[0]["metres"] <= 45
    assert "alert_penalty_min" not in it  # a note only


def test_only_works_and_closures_are_kept():
    assert alerts._closure({"es_obras": 1})
    assert alerts._closure({"cod_tipo": "LCS", "nom_tipo": "Carriles cortados", "es_obras": 0})
    assert not alerts._closure({"cod_tipo": "ACC", "nom_tipo": "Accidente", "es_obras": 0})


# ---------- ranking ----------

def _ranked(on_time=None, p50=20.0, p90=25.0, penalty=0.0):
    it = {"sim": {"on_time": on_time, "p50": p50, "p90": p90}, "legs": []}
    if penalty:
        it.update(alert_penalty_min=penalty, alert_reason="Line 27 is diverted (Obras: X)")
    return it


def test_penalty_moves_a_diverted_option_down_but_does_not_ban_it():
    diverted, other = _ranked(p50=20, p90=24, penalty=5), _ranked(p50=22, p90=27)
    ranked = sorted([diverted, other], key=alerts.rank_key)
    assert ranked == [other, diverted]  # 24 + 5 > 27
    alerts.explain(ranked)
    assert diverted["alert_note"] == "Line 27 is diverted (Obras: X); another option is ranked first"
    assert "alert_note" not in other
    # much faster despite the detour: still first, and says so
    diverted, slow = _ranked(p50=15, p90=18, penalty=5), _ranked(p50=25, p90=30)
    ranked = sorted([slow, diverted], key=alerts.rank_key)
    assert ranked == [diverted, slow]
    alerts.explain(ranked)
    assert diverted["alert_note"].endswith("still the most reliable option")


def test_penalty_with_a_deadline_costs_on_time_points():
    diverted, other = _ranked(on_time=0.97, p90=24, penalty=5), _ranked(on_time=0.95, p90=27)
    assert sorted([diverted, other], key=alerts.rank_key) == [other, diverted]  # 0.97 - 0.05 < 0.95
    assert sorted([diverted, other], key=lambda i: alerts.rank_key(i, penalized=False)) == [diverted, other]
    # without a deadline on_time is None: only the times carry the penalty (no hard ban)
    assert alerts.rank_key(_ranked(p90=24, penalty=5)) == (0, 29, 25)


def test_truncate_keeps_the_option_the_penalty_pushed_out():
    opts = [_ranked(p90=20 + i) for i in range(5)]
    diverted = _ranked(p90=21.5, penalty=5)
    ranked = sorted(opts + [diverted], key=alerts.rank_key)
    assert ranked[-1] is diverted
    kept = alerts.truncate(ranked, 5)
    assert len(kept) == 6 and kept[-1] is diverted
    alerts.explain(kept)
    assert diverted["alert_note"].endswith("ranked lower because of it")
    slow = _ranked(p90=40, penalty=5)  # out of the top 5 anyway: not kept
    assert alerts.truncate(sorted(opts + [_ranked(p90=30), slow], key=alerts.rank_key), 5) == opts


def test_variant_key_prefers_the_variant_without_the_moved_stop():
    a, b = _ranked(p50=20, p90=24, penalty=3), _ranked(p50=21, p90=25)
    assert min([a, b], key=alerts.variant_key) is b


# ---------- the widened model ----------

def test_detour_widens_the_simulated_spread():
    leg = _bus("27", ride=900)
    walk = {"type": "walk", "metres": 200, "seconds": 154}
    d = Distributions.default()
    plain = simulate([walk, leg], T - 400, d, runs=4000)
    it = alerts.annotate(_it(walk, leg), alerts.AlertBook(emt=[_alert("27")]))
    assert it["legs"][1]["alert_model"] == {"gap_cv_factor": 1.3, "ride_sd_factor": 1.5}
    wide = simulate(it["legs"], T - 400, d, runs=4000)
    assert wide["p90"] - wide["p10"] > (plain["p90"] - plain["p10"]) * 1.1
    assert wide["p90"] > plain["p90"] + 0.3
    assert abs(wide["mean"] - plain["mean"]) < 1.0  # spread, not a shift: the mean ride time is unchanged


def test_moved_stop_adds_time_to_find_it():
    leg = _bus("27", ride=600)
    d = Distributions.default()
    base = simulate([leg], T - 300, d, runs=4000)
    leg2 = dict(leg, alert_model={"extra_alight_s": 120})
    moved = simulate([leg2], T - 300, d, runs=4000)
    assert 0.6 < moved["mean"] - base["mean"] < 1.4  # up to 2 min, 1 on average


def test_notes_say_the_factors_are_guesses():
    it = alerts.annotate(_it(_bus("27")), alerts.AlertBook(emt=[_alert("27")]))
    note = alerts.notes([it])
    assert note and "not fitted" in note[0]
    assert alerts.notes([_it(_bus("27"))]) == []


# ---------- planner, end to end on the real network ----------

@pytest.mark.skipif(not (config.GTFS_DIR / "emt" / "trips.txt").exists(), reason="needs downloaded GTFS")
def test_plan_ranks_a_diverted_bus_option_lower():
    from madridsim.routing.planner import plan

    # Atocha -> Plaza de Castilla area: buses and Metro both compete.
    depart = datetime(2026, 10, 27, 10, 0).timestamp()
    args = (40.4086, -3.6915, 40.4405, -3.6890, depart)
    base = plan(*args, runs=300)
    bus_its = [it for it in base["itineraries"] if any(l.get("mode") == "emt" for l in it["legs"] if l["type"] == "ride")]
    if not bus_its:
        pytest.skip("no bus option on this network snapshot")
    line = next(l["line"] for l in bus_its[0]["legs"] if l.get("mode") == "emt")
    book = alerts.AlertBook(emt=[_alert(line, "NO_SERVICE", start=depart - 3600, end=depart + 4 * 3600)])
    r = plan(*args, runs=300, alerts=book)
    hit = [it for it in r["itineraries"] if any(l.get("line") == line and l.get("mode") == "emt" for l in it["legs"])]
    assert hit, "the diverted option stays visible (alerts.truncate) so the card can say why it's ranked lower"
    for it in hit:
        assert it["alert_penalty_min"] >= 20 and it.get("alert_note")
        leg = next(l for l in it["legs"] if l.get("line") == line and l.get("mode") == "emt")
        assert leg["alerts"][0]["effect"] == "NO_SERVICE" and leg["alert_model"]["gap_cv_factor"] == 1.5
    if hit and len(r["itineraries"]) > 1:
        assert r["itineraries"][0] not in hit  # an option without that line is ranked first
    assert any("not fitted" in a for a in r["assumptions"]) == bool(hit)


# ---------- change labels ----------

def _st(key, mode, line):
    return Stop(f"{key}-{line}", key, 40.4, -3.7, mode, line, station_key=key)


def test_change_source_says_when_the_station_model_timed_it():
    table = transfers._exit_times()
    key = next(k for k, v in table.items() if v.get("changes", {}).get("3", {}).get("5"))
    assert transfers.change_source(_st(key, "metro", "3"), _st(key, "metro", "5"), "interchange") == "station_model"
    assert transfers.change_source(_st("NO SUCH", "metro", "3"), _st("NO SUCH", "metro", "5"), "interchange") == "default"
    assert transfers.change_source(_st(key, "metro", "3"), _st(key, "metro", "5"), "transfer") == "timetable"
    assert transfers.change_source(_st(key, "metro", "3"), _st("X", "emt", "27"), "walk") == "street"


WEB = Path(__file__).resolve().parents[1] / "web" / "src" / "route" / "legLabels.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_leg_labels_in_the_route_card():
    script = f"""
import {{ rideTiming, changeNote, alertWhen }} from {str(WEB)!r};
const out = {{
  live: rideTiming({{ kind: "frequency", mode: "metro", headway: 240, wait: 150, live: true, live_wait: 95 }}),
  liveBus: rideTiming({{ kind: "frequency", mode: "emt", headway: 600, wait: 300, live: true }}),
  expected: rideTiming({{ kind: "frequency", mode: "emt", headway: 600, wait: 300, live_share: 0.3, live_wait: 60 }}),
  noDisplay: rideTiming({{ kind: "frequency", mode: "metro", headway: 240, wait: 120, live_reason: "no_reading" }}),
  noBusEta: rideTiming({{ kind: "frequency", mode: "emt", headway: 600, wait: 300, live_reason: "no_reading" }}),
  tooFar: rideTiming({{ kind: "frequency", mode: "metro", headway: 240, wait: 120, live_reason: "after_listed" }}),
  cercanias: rideTiming({{ kind: "timetable", mode: "cercanias", depart: {T}, wait: 0, live_reason: "no_feed" }}),
  model: changeNote({{ source: "station_model" }}),
  official: changeNote({{ source: "timetable" }}),
  est: changeNote({{ source: "default" }}),
  old: changeNote({{}}),
  when: alertWhen({{ start: 1793055600, end: 1795906740 }}, {T}),
  soon: alertWhen({{ start: {T} + 3600, end: {T} + 7200 }}, {T}),
  open: alertWhen({{ start: null, end: null }}, {T}),
}};
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    import json
    out = json.loads(res.stdout)
    assert out["live"] == "every 4 min · next train in ~2 min (live)"
    assert out["liveBus"] == "every 10 min · next bus in ~5 min (live)"
    assert out["expected"] == "every 10 min · expected wait ~5 min"  # a later ride the live data only sometimes covers
    # Leave now, a first ride not timed live: why
    assert out["noDisplay"] == "every 4 min · expected wait ~2 min · no live display for this line here"
    assert out["noBusEta"] == "every 10 min · expected wait ~5 min · no live estimates at this stop"
    assert out["tooFar"] == "every 4 min · expected wait ~2 min · the live times don't reach that far ahead"
    assert re.fullmatch(r"departs \d\d:\d\d · timetable, no live times for this line", out["cercanias"])
    assert (out["model"], out["official"], out["est"], out["old"]) == (
        "from the station model", "official minimum", "estimate", "estimate")
    assert out["when"] == "until 28 Nov, 23:59"
    assert re.fullmatch(r"from \d\d:\d\d until \d\d:\d\d", out["soon"])  # later today: clock times only
    assert out["open"] == "until further notice"
