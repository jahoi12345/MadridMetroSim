"""When should I leave? (routing/leave.py): the on-time curve against leave time for arrive-by plans."""

import numpy as np

from madridsim.routing import leave
from madridsim.routing.leave import latest_leave, leave_curves, on_time_at, option_curve, window_legs
from madridsim.routing.model import Model, Stop, TripRoute
from madridsim.routing.montecarlo import Distributions, simulate

T8 = 8 * 3600  # 08:00 on the toy service day (its midnight is instant 0)


def _toy_model():
    """A timetabled line C -> D with a train every 10 min from 07:00 to 10:00, 5 min to D."""
    stops = {s: Stop(s, s, 40.0, -3.0, "cercanias") for s in "CD"}
    trips = [(f"t{k}", [d, d + 300], [d, d + 300]) for k, d in enumerate(range(7 * 3600, 10 * 3600 + 1, 600))]
    route = TripRoute("t", "cercanias", "C1", "#00f", "#fff", "D", ["C", "D"], trips)
    return Model("2026-10-28", "weekday", stops, [route], {"C": [(0, 0)], "D": [(0, 1)]}, {}, [])


def _mixed_legs():
    # A walk, a frequency Metro ride, a change and a walk at the end: plenty of randomness per run.
    return [{"type": "walk", "metres": 600, "seconds": 460, "entry_s": 60, "depart": T8, "arrive": T8 + 460},
            {"type": "ride", "kind": "frequency", "mode": "metro", "line": "1", "headway": 300, "ride_seconds": 600,
             "ready": T8 + 460, "depart": T8 + 600, "arrive": T8 + 1200},
            {"type": "transfer", "kind": "interchange", "seconds": 180},
            {"type": "walk", "metres": 300, "seconds": 230}]


def test_curve_is_monotone_with_common_random_numbers():
    d = Distributions.default()
    legs = _mixed_legs()
    times = [T8 + 60 * k for k in range(-20, 21)]
    probs = on_time_at(legs, times, T8 + 1800, d, runs=1000)
    assert all(a >= b for a, b in zip(probs, probs[1:]))  # never rises when you leave later
    assert probs[0] == 1.0 and probs[-1] == 0.0
    # Independent seeds per point would wobble; the same seed is the same 1,000 people leaving later.
    noisy = [simulate(legs, t, d, runs=1000, arrive_by=T8 + 1800, seed=k)["on_time"] for k, t in enumerate(times)]
    assert np.abs(np.array(noisy) - np.array(probs)).max() < 0.1


def test_recommendation_is_the_last_time_before_the_curve_drops_under_the_target():
    times = [100, 160, 220, 280, 340, 400]
    probs = [1.0, 0.99, 0.96, 0.94, 0.951, 0.5]  # a blip back over 95% after it first fell short
    assert latest_leave(times, probs, 0.95) == 220
    assert latest_leave(times, probs, 0.99) == 160
    assert latest_leave(times, probs, 0.5) == 400
    assert latest_leave(times, [0.9, 0.8], 0.95) is None  # can't promise it in the window


def test_timetabled_leg_makes_a_step_and_gets_trains_for_the_whole_window():
    model = _toy_model()
    d = Distributions(walk_speed_mean=1.3, walk_speed_sd=0.0, ride_sd={"cercanias": 0.0},
                      late={"cercanias": (1.0, 0.0)}, fixed_sd=0.0)
    # Planned to leave 08:15: reach C 08:16:40, the planner lists trains from 08:20 on.
    legs = [{"type": "walk", "metres": 130, "seconds": 100, "depart": T8 + 900, "arrive": T8 + 1000},
            {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C1", "from_stop": "C", "to_stop": "D",
             "ready": T8 + 1000, "depart": T8 + 1200, "arrive": T8 + 1500,
             "departures": [(T8 + 1200.0, T8 + 1500.0), (T8 + 1800.0, T8 + 2100.0)], "earlier_departures": []}]
    wide = window_legs(legs, model, 0.0, -1800, 600)
    deps = [dep for dep, _ in wide[1]["departures"]]
    # From 30 min (late-running trains) before the earliest you could reach C (07:46:40) to 45 min after the latest (08:26:40): 07:20-09:10.
    assert min(deps) == T8 - 2400 and max(deps) == T8 + 4200 and len(deps) == 12
    assert wide[1]["departure_lines"] == ["C1"] * len(deps) and wide[1]["earlier_departures"] == []
    assert legs[1]["departures"][0][0] == T8 + 1200  # the input isn't changed

    # Arrive by 08:16: the 08:10 train (arrives 08:15) is the one to catch. Leaving 08:08:20 makes it exactly.
    arrive_by = T8 + 960
    times = [T8 + 60 * k for k in range(0, 12)]
    probs = on_time_at(wide, times, arrive_by, d, runs=200)
    assert probs == [1.0] * 9 + [0.0] * 3  # 08:00-08:08 yes, 08:09 on no: a step, not a slope
    # The planner's own list (08:20 on) couldn't have told you to leave before 08:15.
    assert on_time_at(legs, [T8], arrive_by, d, runs=200) == [0.0]


def test_option_curve_window_reaches_99_and_below_70(monkeypatch):
    d = Distributions.default()
    it = {"legs": _mixed_legs()}
    it["sim"] = simulate(it["legs"], T8, d, runs=1000, arrive_by=T8 + 1800)
    c = option_curve(it, T8 + 1800, d, None, 0.0, runs=500)
    assert c["on_time"][0] >= 0.99 and c["on_time"][-1] < 0.7
    assert all(b - a == 60 for a, b in zip(c["times"], c["times"][1:]))
    assert all(t % 60 == 0 for t in c["times"])
    assert set(c["leave_by"]) == {"80", "90", "95", "99"}
    lb = c["leave_by"]
    assert lb["99"] <= lb["95"] <= lb["90"] <= lb["80"]


def test_leave_curves_marks_the_option_you_can_leave_latest_with(monkeypatch):
    monkeypatch.setattr(leave, "get_model", lambda day: None)
    d = Distributions.default()
    fast, slow = _mixed_legs(), _mixed_legs()
    slow[1] = {**slow[1], "ride_seconds": 1200}
    its = []
    for legs in (slow, fast):  # the slower one ranked first, as a more reliable option might be
        its.append({"legs": legs, "sim": simulate(legs, T8, d, runs=500, arrive_by=T8 + 2400)})
    result = {"arrive_by": T8 + 2400, "depart": T8, "itineraries": its}
    meta = leave_curves(result, d, runs=500)
    assert all("leave_curve" in it for it in its)
    assert meta["targets"] == [80, 90, 95, 99] and meta["runs"] == 500
    assert meta["best"]["95"]["option"] == 1
    assert meta["best"]["95"]["leave"] == its[1]["leave_curve"]["leave_by"]["95"]
    assert leave_curves({"arrive_by": None, "depart": T8, "itineraries": its}, d) is None


def test_curve_with_late_trains_is_monotone_too():
    """Default distributions: Cercanías trains run late (correlated along the line); the same runs at every
    leave time still never do better for leaving later."""
    model, d = _toy_model(), Distributions.default()
    legs = [{"type": "walk", "metres": 400, "seconds": 300, "depart": T8, "arrive": T8 + 300},
            {"type": "ride", "kind": "timetable", "mode": "cercanias", "line": "C1", "from_stop": "C", "to_stop": "D",
             "ready": T8 + 300, "depart": T8 + 600, "arrive": T8 + 900, "departures": [(T8 + 600.0, T8 + 900.0)]}]
    wide = window_legs(legs, model, 0.0, -1800, 1800)
    times = [T8 + 60 * k for k in range(-30, 31)]
    probs = on_time_at(wide, times, T8 + 1500, d, runs=1000)
    assert all(a >= b for a, b in zip(probs, probs[1:])) and probs[0] > 0.99 and probs[-1] < 0.05
