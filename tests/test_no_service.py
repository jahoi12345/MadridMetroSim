from datetime import datetime

from madridsim.routing import no_service

ASKED = datetime(2026, 11, 14, 2, 30).timestamp()
LAST = datetime(2026, 11, 14, 0, 47).timestamp()  # the last journey that works
FIRST = datetime(2026, 11, 14, 5, 40).timestamp()  # the first one after


class FakeProbe:
    """Journeys exist leaving at or before LAST and at or after FIRST; furthest: N14 to Villaverde Alto."""

    def __init__(self, reach=None):
        self.calls = 0
        self.reach = reach

    def first(self, t):
        self.calls += 1
        if t <= LAST or t >= FIRST:
            line = "C4" if t >= FIRST else "Metro 3"
            return {"summary": line, "legs": [{"type": "walk", "depart": t, "arrive": t + 300},
                                              {"type": "ride", "mode": "cercanias", "line": line, "depart": t + 400, "arrive": t + 2400},
                                              {"type": "walk", "depart": t + 2400, "arrive": t + 2700}]}
        return None

    def furthest(self, t):
        return self.reach


def test_last_and_next_departures_to_the_refining_step():
    p = FakeProbe()
    last, nxt = no_service.last_departure(p, ASKED), no_service.next_departure(p, ASKED)
    assert LAST - no_service.REFINE_S < last["leave"] <= LAST and last["summary"] == "Metro 3"
    assert FIRST <= nxt["leave"] < FIRST + no_service.REFINE_S and nxt["lines"][0]["line"] == "C4"
    assert last["arrive"] == last["leave"] + 2700
    assert p.calls < 40


def test_fallback_text_and_reach():
    reach = {"name": "Villaverde Alto", "arrive": ASKED + 1800, "left_m": 4100, "start_m": 12400,
             "rides": [{"mode": "emt", "line": "N14"}]}
    f = no_service.fallback(FakeProbe(reach), ASKED)
    assert f["text"][0].startswith("The last departure that still gets you there tonight was 00:4")
    assert f["text"][1].startswith("The next one leaves at 05:4")
    assert "Villaverde Alto (N14" in f["text"][2] and "about 4 km left" in f["text"][2]
    # not worth saying: barely nearer than the start, or within a walk of the destination
    assert no_service.furthest(FakeProbe({**reach, "start_m": 5000}), ASKED) is None
    assert no_service.furthest(FakeProbe({**reach, "left_m": 800}), ASKED) is None


def test_leave_is_moved_up_to_a_timetabled_first_train():
    t = ASKED
    it = {"summary": "C4", "legs": [{"type": "walk", "depart": t, "arrive": t + 300},
                                    {"type": "ride", "mode": "cercanias", "line": "C4", "kind": "timetable", "ready": t + 300,
                                     "depart": t + 3600, "arrive": t + 4800}, {"type": "walk", "depart": t + 4800, "arrive": t + 5000}]}
    assert no_service._summary(it)["leave"] == t + 3300
    it["legs"][1].update(kind="frequency", headway=600)  # a bus whose service starts at t + 3600: leave 10 min earlier
    assert no_service._summary(it)["leave"] == t + 2700


def test_nothing_found_at_all():
    class Never(FakeProbe):
        def first(self, t):
            return None
    f = no_service.fallback(Never(), ASKED)
    assert f == {"last": None, "next": None, "reach": None, "text": []}


def test_real_probe_sol_to_getafe_at_night():
    import pytest
    from madridsim import config
    if not (config.GTFS_DIR / "emt" / "trips.txt").exists():
        pytest.skip("needs downloaded GTFS")
    from madridsim.routing.planner import Probe
    p = Probe(40.4169, -3.7035, 40.3080, -3.7320)
    assert p.first(datetime(2026, 11, 14, 2, 30).timestamp()) is None  # no interurban night bus in the model
    early = p.first(datetime(2026, 11, 14, 0, 30).timestamp())
    assert early and any(l["type"] == "ride" for l in early["legs"])
    far = p.furthest(datetime(2026, 11, 14, 2, 30).timestamp())
    assert far and far["left_m"] < far["start_m"] - 5000 and far["rides"]


def test_api_plan_without_service_says_what_to_do(monkeypatch, tmp_path):
    import pytest
    from madridsim import config
    if not (config.GTFS_DIR / "emt" / "trips.txt").exists():
        pytest.skip("needs downloaded GTFS")
    from fastapi.testclient import TestClient
    from madridsim.api import server
    from madridsim.routing.montecarlo import Distributions
    monkeypatch.setattr(server, "_db", lambda: None)
    monkeypatch.setattr(server, "_distributions", Distributions.default)
    monkeypatch.setattr(server, "_alert_book", lambda ts: None)
    r = TestClient(server.app).get("/api/plan", params={"from_lat": 40.4169, "from_lon": -3.7035, "to_lat": 40.3080,
                                                        "to_lon": -3.7320, "depart": ASKED, "runs": 100}).json()
    assert not any(l["type"] == "ride" for it in r["itineraries"] for l in it["legs"])
    ns = r["no_service"]
    assert ns["last"] and ns["next"] and ns["last"]["leave"] < ASKED < ns["next"]["leave"] and ns["text"]


def test_the_card_texts_exist_in_both_languages():
    import json
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    if not shutil.which("node"):
        pytest.skip("needs node")
    root = Path(__file__).resolve().parents[1] / "web" / "src" / "i18n"
    out = subprocess.run(["node", "-e", "Promise.all(['en','es'].map(l => import('%s/' + l + '/route.js'))).then(ms => "
                          "console.log(JSON.stringify(ms.map(m => m.default.noService))))" % root.as_posix()],
                         capture_output=True, text=True, check=True).stdout
    en, es = json.loads(out)
    assert set(en) == set(es) == {"title", "last", "next", "reach", "planNext"}
