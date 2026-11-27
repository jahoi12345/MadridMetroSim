from datetime import datetime

from madridsim.routing import crowding

SOL = (40.4169, -3.7035)
OUT = (40.3500, -3.8000)


def ride(at, path, mode="metro", line="6", **kw):
    return {"type": "ride", "mode": mode, "line": line, "depart": at.timestamp(), "path": path, "from": "A", "to": "B", **kw}


def test_levels_follow_time_day_and_place():
    peak = ride(datetime(2026, 11, 12, 8, 30), [OUT, SOL])  # Thursday, towards the centre
    midday = ride(datetime(2026, 11, 12, 11, 0), [SOL, (40.43, -3.70)])
    sunday_early = ride(datetime(2026, 11, 15, 8, 0), [OUT, (40.34, -3.81)])
    it = {"legs": [{"type": "walk"}, peak, midday, sunday_early]}
    crowding.annotate(it)
    assert peak["crowd"]["level"] == "very_busy" and midday["crowd"]["level"] == "normal"
    assert sunday_early["crowd"]["level"] == "quiet"
    assert it["crowd"]["level"] == "very_busy" and it["crowd"]["line"] == "6"


def test_events_and_direction():
    t = datetime(2026, 11, 14, 19, 0)  # Saturday evening, central: busy
    plain = {"legs": [ride(t, [SOL, (40.45, -3.69)], to="Santiago Bernabéu")]}
    crowding.annotate(plain)
    assert plain["legs"][0]["crowd"]["level"] == "busy"
    match = {"legs": [ride(t, [SOL, (40.45, -3.69)], to="Santiago Bernabéu")], "events": [{"station": "Santiago Bernabéu"}]}
    crowding.annotate(match)
    assert match["legs"][0]["crowd"]["level"] == "very_busy"
    # weekday evening: leaving the centre is the busy direction
    ev = datetime(2026, 11, 12, 18, 30)
    out_, in_ = ride(ev, [SOL, OUT]), ride(ev, [OUT, SOL])
    crowding.annotate({"legs": [out_, in_]})
    assert out_["crowd"]["score"] > in_["crowd"]["score"]


def test_quiet_trips_carry_no_card_note():
    it = {"legs": [ride(datetime(2026, 11, 15, 7, 0), [OUT, (40.34, -3.81)])]}
    crowding.annotate(it)
    assert "crowd" not in it and it["legs"][0]["crowd"]["level"] == "quiet"
