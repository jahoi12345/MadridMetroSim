"""Backup plans, tight changes (routing/backup.py) and carriage advice on ride legs (routing/carriage_advice.py)."""

from types import SimpleNamespace

import numpy as np
import pytest

from madridsim.routing import backup, carriage, carriage_advice
from madridsim.routing.montecarlo import Distributions, simulate

D = Distributions(walk_speed_mean=1.3, walk_speed_sd=0.3, ride_sd={"cercanias": 0.0, "metro": 0.0},
                  late={"cercanias": (1.0, 0.0)}, gap_cv={"metro": 0.05})


def _train(deps, planned=0):
    d, a = deps[planned]
    return {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C1", "from": "A", "to": "B",
            "from_stop": "C:A", "to_stop": "C:B", "depart": d, "arrive": a,
            "departures": deps, "departure_lines": ["C1"] * len(deps)}


def _assess(legs, runs=4000):
    stats = []
    sim = simulate(legs, 0, D, runs=runs, leg_stats=stats)
    it = {"legs": legs, "sim": sim}
    backup.assess(it, stats, 0, D, runs, None)
    return it, stats


def test_leg_stats_change_nothing():
    legs = [{"type": "walk", "metres": 130, "seconds": 100}, _train([(100.0, 400.0), (700.0, 1000.0)])]
    stats = []
    a = simulate(legs, 0, D, runs=2000)
    b = simulate(legs, 0, D, runs=2000, leg_stats=stats)
    assert a == b
    assert len(stats) == len(legs) + 1 and set(stats[1]) >= {"ready", "boarded", "board_at"}
    assert np.median((stats[-1]["arrive"] - 0) / 60) == pytest.approx(a["p50"], abs=0.05)


def test_p_miss_and_next_departure_on_a_timetabled_leg():
    # 130 m at ~1.3 m/s: about half the runs reach the platform by the 100 s train; the rest take the 700 s one.
    legs = [{"type": "walk", "metres": 130, "seconds": 100}, _train([(100.0, 400.0), (700.0, 1000.0)])]
    it, stats = _assess(legs)
    b = legs[1]["backup"]
    ok = stats[1]["boarded"] <= 101
    assert b["p_miss"] == pytest.approx(1 - ok.mean(), abs=0.01) and 0.3 < b["p_miss"] < 0.7
    assert b["next"] == {"depart": 700.0, "arrive": 1000.0, "line": "C1", "later_min": 10.0}
    assert b["extra_min"] == pytest.approx(10.0, abs=0.1)
    assert b["arrive_missed"] == pytest.approx(1000.0) and b["arrive_caught"] == pytest.approx(400.0)
    assert 100 <= b["miss_at"] <= 160  # on the platform just after the planned train left
    assert "hurry" not in b  # the first ride: nothing to hurry on but the walk you chose to start


def test_no_backup_when_the_risk_is_small_or_cheap():
    safe = [{"type": "walk", "metres": 130, "seconds": 100}, _train([(400.0, 700.0), (1000.0, 1300.0)])]
    _assess(safe)
    assert "backup" not in safe[1]  # caught every time
    cheap = [{"type": "walk", "metres": 130, "seconds": 100}, _train([(100.0, 400.0), (160.0, 460.0)])]
    _assess(cheap)
    assert "backup" not in cheap[1]  # the next train is a minute behind


def _with_change(dep, metres=600):
    """A Metro ride (a train a minute apart, no ride time), a street change, then a timetabled train at `dep`."""
    from madridsim.routing import transfers
    sec = metres * transfers.STREET_DETOUR / transfers.WALK_SPEED_MS
    return [{"type": "walk", "metres": 0, "seconds": 0},
            {"type": "ride", "kind": "frequency", "mode": "metro", "line": "1", "headway": 60, "ride_seconds": 0, "wait": 30},
            {"type": "transfer", "kind": "walk", "from": "Atocha", "to": "Atocha Cercanías", "metres": metres, "seconds": sec},
            _train([(dep, dep + 600), (dep + 900, dep + 1500)])]


def test_tight_change_worth_hurrying_for():
    probe = []
    simulate(_with_change(10_000), 0, D, runs=4000, leg_stats=probe)
    median_ready = float(np.median(probe[3]["ready"]))
    legs = _with_change(round(median_ready))
    _assess(legs)
    b = legs[3]["backup"]
    h = b["hurry"]
    assert h["at"] == "Atocha" and TIGHT_OK(h["p_catch"]) and h["p_fast"] >= h["p_catch"] + backup.HURRY_MIN_GAIN
    assert h["faster_pct"] == 20
    # A comfortable change: no backup, nothing to hurry for.
    easy = _with_change(round(median_ready) + 400)
    _assess(easy)
    assert "backup" not in easy[3]


def TIGHT_OK(p):
    return backup.TIGHT[0] <= p <= backup.TIGHT[1]


def test_long_headway_bus_counts_a_long_wait_as_a_miss():
    bus = {"type": "ride", "kind": "frequency", "mode": "emt", "line": "N26", "headway": 2100, "ride_seconds": 600,
           "wait": 1050, "depart": 1050}
    frequent = dict(bus, line="27", headway=300, wait=150, depart=150)
    assert backup.can_miss(bus) and not backup.can_miss(frequent)
    legs = [{"type": "walk", "metres": 0, "seconds": 0}, bus]
    _assess(legs)
    b = bus["backup"]
    assert 0.1 < b["p_miss"] < 0.6 and b["next"] == {"every_min": 35} and b["extra_min"] > 5
    assert b["miss_at"] == 1050 + backup.FREQ_MISS_S


def test_alternative_only_when_it_beats_waiting_and_is_cached(monkeypatch):
    calls = []

    def fake(model, midnight, leg, ts, d_lat, d_lon, dists, alerts):
        calls.append(ts)
        return {"summary": "Metro 1", "arrive_p50": leg["_fake_arrive"], "rides": []}

    monkeypatch.setattr(backup, "_alternative", fake)
    backup._cache.clear()
    model = SimpleNamespace(stops={"C:A": object()}, service_date="2026-10-28")
    leg = {"type": "ride", "mode": "cercanias", "line": "C1", "from_stop": "C:A", "to_stop": "C:B",
           "backup": {"miss_at": 1000.0, "arrive_missed": 5000.0}, "_fake_arrive": 4900.0}
    backup.alternatives([{"legs": [leg]}], model, None, 40.4, -3.7, D)
    assert "alternative" not in leg["backup"]  # 100 s sooner isn't worth changing plans for
    leg2 = dict(leg, backup={"miss_at": 1010.0, "arrive_missed": 5000.0}, _fake_arrive=4000.0)
    backup._cache.clear()
    backup.alternatives([{"legs": [leg2]}], model, None, 40.4, -3.7, D)
    assert leg2["backup"]["alternative"]["saves_min"] == pytest.approx(16.7, abs=0.1)
    n = len(calls)
    leg3 = dict(leg2, backup={"miss_at": 1020.0, "arrive_missed": 5000.0})
    backup.alternatives([{"legs": [leg3]}], model, None, 40.4, -3.7, D)  # same stop, slot and destination
    assert len(calls) == n and leg3["backup"]["alternative"]["summary"] == "Metro 1"
    backup._cache.clear()


def test_alternative_cache_is_per_preferences_and_alerts(monkeypatch):
    from madridsim.routing.alerts import AlertBook
    from madridsim.routing.prefs import Prefs

    calls = []

    def fake(model, midnight, leg, ts, d_lat, d_lon, dists, alerts):
        calls.append(model)
        return {"for": len(calls)}

    monkeypatch.setattr(backup, "_alternative", fake)
    backup._cache.clear()
    leg = {"from_stop": "A", "to_stop": "B", "mode": "metro", "line": "1"}
    base = SimpleNamespace(service_date="2026-10-27")
    view = SimpleNamespace(service_date="2026-10-27", prefs=Prefs(avoid=frozenset({"emt"}), step_free=True))
    slow = SimpleNamespace(walk_speed_mean=1.0)
    alt = lambda m, d=D, a=None: backup._cached_alternative(m, None, leg, 1000.0, 40.4, -3.7, d, a)
    assert alt(base) == alt(base) == {"for": 1}
    assert alt(view) == {"for": 2}  # an avoid / step-free view isn't served the default model's answer
    assert alt(base, slow) == {"for": 3}  # nor a slower walker
    # alerts by content: an equal book shares the entry, a different one doesn't (id() could be reused)
    one = AlertBook(emt=[{"alert_id": "x1"}])
    assert alt(base, D, one) == {"for": 4} and alt(base, D, AlertBook(emt=[{"alert_id": "x1"}])) == {"for": 4}
    assert alt(base, D, AlertBook(emt=[{"alert_id": "x2"}])) == {"for": 5}
    backup._cache.clear()


def test_waiting_is_timed_from_the_moment_you_miss():
    legs = [{"type": "walk", "metres": 130, "seconds": 100}, _train([(100.0, 400.0), (700.0, 1000.0), (1300.0, 1600.0)]),
            {"type": "walk", "metres": 0, "seconds": 0}]
    # On the platform at 160 s: the 700 s train, arriving at 1000 s.
    assert backup.waiting(legs, 1, 160.0, D) == pytest.approx(1000.0)
    assert backup.waiting(legs, 1, 800.0, D) == pytest.approx(1600.0)
    assert backup.waiting([_train([(100.0, 400.0)])], 0, 160.0, D) is None  # nothing after the planned train
    bus = {"type": "ride", "kind": "frequency", "mode": "emt", "line": "N26", "headway": 2100, "ride_seconds": 600}
    assert backup.waiting([bus], 0, 0.0, D) is None


# ---------- carriage advice ----------

def _metro(line, board, alight):
    return {"type": "ride", "mode": "metro", "line": line, "from_stop": f"M:{board}|{line}", "to_stop": f"M:{alight}|{line}",
            "from": board.title(), "to": alight.title()}


ROW = {"position": 0.0, "good_range": [0.0, 0.1], "zone": "front", "car": 1, "cars": 6, "label": "car 1 of 6 (front)",
       "seconds_best": 100, "seconds_worst": 160, "seconds_average": 130, "access": {"kind": "stairs"}, "flags": []}


def test_carriage_gate_is_against_the_average_position(monkeypatch):
    legs = [_metro("6", "CUATRO CAMINOS", "MONCLOA"), {"type": "walk", "via": "Princesa", "metres": 100, "seconds": 80}]
    # A big saving against the worst position, but only 14 s against boarding anywhere: no advice.
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {**ROW, "saving_s": 60, "saving_vs_average_s": 14})
    assert carriage_advice.for_ride(legs, 0) is None
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {**ROW, "saving_s": 18, "saving_vs_average_s": 16, "advise": False})
    h = carriage_advice.for_ride(legs, 0)
    assert h and h["saving_s"] == 16 and h["target"] == "exit" and h["target_name"] == "Princesa" and not h["weak"]
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {**ROW, "saving_s": 40, "saving_vs_average_s": 20, "platforms_agree": False})
    assert carriage_advice.for_ride(legs, 0) is None
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {
        **ROW, "saving_s": 40, "saving_vs_average_s": 20, "flags": ["terminus: arrival platform unknown, mean over the line's platforms"]})
    assert carriage_advice.for_ride(legs, 0)["weak"]


def test_carriage_targets(monkeypatch):
    seen = []
    monkeypatch.setattr(carriage, "hint_for_ride", lambda line, b, a, target, **k: seen.append((line, b, a, target)))
    change = [_metro("6", "CUATRO CAMINOS", "MONCLOA"), {"type": "transfer", "kind": "interchange"}, _metro("3", "MONCLOA", "SOL")]
    carriage_advice.for_ride(change, 0)
    assert seen == [("6", "CUATRO CAMINOS", "MONCLOA", "line:3/SOL"), ("6", "CUATRO CAMINOS", "MONCLOA", "line:3")]
    seen.clear()
    rail = [_metro("1", "SOL", "ATOCHA"), {"type": "transfer", "kind": "interchange"}, {"type": "ride", "mode": "cercanias", "line": "C5"}]
    carriage_advice.for_ride(rail, 0)
    assert seen == [("1", "SOL", "ATOCHA", "line:C")]
    seen.clear()
    assert carriage_advice.for_ride([_metro("1", "SOL", "ATOCHA"), {"type": "walk", "via": None}], 0) is None and not seen
    bus = {"type": "ride", "mode": "emt", "line": "27", "from_stop": "E:1", "to_stop": "E:2"}
    assert carriage_advice.for_ride([bus, {"type": "walk", "via": "x"}], 0) is None and not seen


needs_table = pytest.mark.skipif(not carriage.TABLE.exists(), reason="carriage_hints.json not built")


@needs_table
def test_carriage_on_the_real_table():
    # Line 6 into Moncloa, out through Arcipreste de Hita: the front of the train (table: 40 s against the average).
    legs = [_metro("6", "CUATRO CAMINOS", "MONCLOA"), {"type": "walk", "via": "Arcipreste de Hita", "metres": 100, "seconds": 80}]
    h = carriage_advice.for_ride(legs, 0)
    assert h and h["zone"] == "front" and h["car"] == 1 and h["saving_s"] >= carriage_advice.MIN_SAVING_S
    # No walking graph at Banco de España, and no exit called Alcalá there: no advice, not even an estimate.
    legs = [_metro("2", "SOL", "BANCO DE ESPANA"), {"type": "walk", "via": "Alcalá", "metres": 100, "seconds": 80}]
    assert carriage_advice.for_ride(legs, 0) is None
    it = {"legs": legs}
    carriage_advice.annotate(it)
    assert "carriage" not in it["legs"][0]


LABELS = __import__("pathlib").Path(__file__).resolve().parents[1] / "web" / "src" / "route" / "backupLabels.js"


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="needs node")
def test_route_card_texts():
    import json
    import subprocess

    t = 1793173920  # 2026-10-28 08:52 in Madrid
    script = f"""
import {{ missText, alternativeText, hurryText, cardBackupText, carriageText, carriageDetail }} from {str(LABELS)!r};
const l = {{ line: "C5", from: "Madrid-Atocha Cercanías", mode: "cercanias", kind: "timetable" }};
const b = {{ p_miss: 0.43, planned: {t}, miss_at: {t} + 30, extra_min: 4.9, next: {{ depart: {t} + 300, line: "C5" }},
            hurry: {{ at: "Atocha", p_catch: 0.55, p_fast: 0.8 }} }};
const bus = {{ line: "N26", from: "Benavente", mode: "emt" }};
const c = {{ zone: "front", car: 1, cars: 6, saving_s: 45, station: "Moncloa", target: "exit", target_name: "Princesa", weak: false }};
console.log(JSON.stringify({{
  miss: missText(l, b),
  bus: missText(bus, {{ p_miss: 0.4, miss_at: {t} + 300, extra_min: 25.8, next: {{ every_min: 35 }} }}),
  alt: alternativeText({{ summary: "Metro 1 → Metro 10", arrive_p50: {t} + 1920, saves_min: 6.2 }}),
  hurry: hurryText(b.hurry),
  card: cardBackupText({{ legs: [{{ ...l, backup: b }}] }}),
  cardRisk: cardBackupText({{ legs: [{{ ...l, backup: {{ ...b, hurry: undefined }} }}] }}),
  cardBus: cardBackupText({{ legs: [{{ line: "N26", from: "Benavente", kind: "frequency", live: true, backup: {{ p_miss: 0.39, next: {{ every_min: 35 }} }} }}] }}),
  cardBusNoLive: cardBackupText({{ legs: [{{ line: "N26", from: "Benavente", kind: "frequency", backup: {{ p_miss: 0.39, next: {{ every_min: 35 }} }} }}] }}),
  none: cardBackupText({{ legs: [{{ ...l, backup: {{ ...b, hurry: undefined, p_miss: 0.12 }} }}] }}),
  car: carriageText(c),
  zone: carriageText({{ ...c, car: null, zone: "rear" }}),
  weak: carriageDetail({{ ...c, weak: true, weak_reason: "the train ends here and may arrive at either platform" }}),
}}));
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["miss"] == ("If you miss the 08:52 at Madrid-Atocha Cercanías (43% of trips), the next is 08:57 "
                           "and you'd arrive about 5 min later.")
    assert out["bus"] == ("Only one bus every 35 min: if there's no bus by 08:57 (40% of trips), it may have just gone "
                          "and you'd arrive about 26 min later.")
    assert out["alt"] == "Instead: Metro 1 → Metro 10, arriving ~09:24, 6 min sooner than waiting."
    assert out["hurry"] == "Hurry at Atocha: 55% → 80% if you walk fast"
    assert out["card"] == "Tight change at Atocha: walk fast"
    assert out["cardRisk"] == "43% chance of missing the C5 at Madrid-Atocha Cercanías" and out["none"] is None
    assert out["cardBus"] == "39% chance of a long wait for the N26 at Benavente" and out["cardBusNoLive"] is None
    assert out["car"] == "Board near the front (car 1 of 6) · saves ~45 s at Moncloa"
    assert out["zone"] == "Board near the rear · saves ~45 s at Moncloa"
    assert out["weak"].startswith("Closest to the Princesa exit") and "Weaker advice: the train ends here" in out["weak"]


def test_carriage_placement_and_basis(monkeypatch):
    legs = [_metro("6", "CUATRO CAMINOS", "MONCLOA"), {"type": "walk", "via": "Princesa", "metres": 100, "seconds": 80}]
    # Not even the zone holds over where the train may stop along the drawn platform: no advice.
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {
        **ROW, "saving_s": 40, "saving_vs_average_s": 30, "placement": {"slide_m": 60, "car_holds": False, "zone_holds": False}})
    assert carriage_advice.for_ride(legs, 0) is None
    # Zone only: the bar shows that third of the train; the source of the estimate is stated.
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {
        **ROW, "car": None, "label": "front", "saving_s": 40, "saving_vs_average_s": 30, "geometry_source": "drawing",
        "placement": {"slide_m": 20, "car_holds": False, "zone_holds": True}})
    h = carriage_advice.for_ride(legs, 0)
    assert h["car"] is None and h["good_range"] == [0.0, 0.33] and "drawing" in h["basis"] and not h["weak"]
    # A station whose model is known to be out of date: weak, with the reason.
    monkeypatch.setattr(carriage, "hint_for_ride", lambda *a, **k: {
        **ROW, "saving_s": 40, "saving_vs_average_s": 30, "geometry_source": "model",
        "flags": ["layout: the station model shows the 2009-2021 layout"]})
    h = carriage_advice.for_ride(legs, 0)
    assert h["weak"] and "2009" in h["weak_reason"] and "3D model" in h["basis"]


def test_every_min_rounds_like_the_rides_label():
    """A 630 s headway (Line 9B midday) is "every 11 min" on the ride (web: Math.round) and in its backup note."""
    from madridsim.routing.backup import next_departure
    assert next_departure({"kind": "frequency", "headway": 630}) == {"every_min": 11}
    assert next_departure({"kind": "frequency", "headway": 2100}) == {"every_min": 35}
    assert next_departure({"kind": "frequency", "headway": 20}) == {"every_min": 1}
