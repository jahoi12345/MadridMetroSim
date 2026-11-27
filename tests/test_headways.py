import math
import random

from madridsim.analysis.headways import SKIP_LAG_S, gaps_between, infer_arrivals, is_arrival, nearest_min, summarize


def _polls(start: float, end: float, every: float = 30) -> list[float]:
    out, t = [], start
    while t <= end:
        out.append(t)
        t += every
    return out


def test_arrival_is_a_fresh_switch_to_zero():
    assert is_arrival(1, 0, issued_at=100, polled_at=110)
    assert is_arrival(3, 0, issued_at=None, polled_at=110)
    assert not is_arrival(0, 0, issued_at=100, polled_at=110)  # still showing the same 0
    assert not is_arrival(1, 0, issued_at=0, polled_at=200)  # stale 0: not a new arrival
    assert not is_arrival(None, 0, issued_at=100, polled_at=110)


def test_nearest_min_prefers_proximo():
    assert nearest_min(2, 5) == 2
    assert nearest_min(None, 3) == 3  # proximo blank: the nearest train is in siguiente
    assert nearest_min(0, None) == 0
    assert nearest_min(None, None) is None


def test_arrival_after_a_countdown_shown_in_siguiente():
    polls = _polls(0, 600)
    # proximo is blank while the nearest train counts down in siguiente (3, then 2 min); then proximo shows a fresh 0
    series = [(0, None, 0, 3), (60, None, 55, 2), (180, 0, 175, None), (420, 4, 415, None)]
    assert infer_arrivals(series, polls) == [175]
    # Without the siguiente column that countdown is invisible, as before.
    assert infer_arrivals([(t, n, i) for t, n, i, _ in series], polls) == []
    # A display that goes from 1 straight to the next train (here blank proximo, 4 in siguiente) never
    # shows a 0; the arrival is recovered from the jump's issue time, which lags the arrival.
    assert infer_arrivals([(0, 1, 0, None), (60, None, 55, 4)], polls) == [55 - SKIP_LAG_S]


def test_skipped_zero_is_an_arrival_unless_it_may_be_the_same_train():
    polls = _polls(0, 600)
    assert infer_arrivals([(0, 1, 0), (60, 5, 50)], polls) == [50 - SKIP_LAG_S]
    assert infer_arrivals([(0, 1, 0), (60, 2, 50)], polls) == []  # 1 -> 2: often the same train, late
    assert infer_arrivals([(0, 2, 0), (60, 6, 50)], polls) == []  # only a 1 can have arrived unseen
    assert infer_arrivals([(0, 1, 0), (300, 5, 20)], polls) == []  # stale: not a fresh switch
    # A 0 that is seen is timed exactly and not counted twice when the next train then shows.
    assert infer_arrivals([(0, 1, 0), (60, 0, 50), (240, 4, 235)], polls) == [50]


def test_arrival_timed_by_issue_time():
    polls = _polls(0, 600)
    # countdown 3 -> 2 -> 1 -> 0 (issued at 175 s, first seen at 180 s); the 0 then freezes
    series = [(0, 3, 0), (60, 2, 55), (120, 1, 118), (180, 0, 175), (420, 4, 415)]
    assert infer_arrivals(series, polls) == [175]


def test_logging_gap_discards_arrival():
    polls = [0, 30, 60, 400, 430]  # 340 s hole
    assert infer_arrivals([(60, 1, 58), (400, 0, 395)], polls) == []


def test_gaps_and_gap_filtering():
    polls = _polls(0, 3000)
    events = [100, 400, 760, 1000]
    assert gaps_between(events, polls) == [(400, 300), (760, 360), (1000, 240)]
    holey = [p for p in polls if not 500 < p < 700]
    assert gaps_between(events, holey) == [(400, 300), (1000, 240)]


def test_recovers_simulated_arrivals_even_when_zero_freezes():
    """Realistic display: whole minutes rounded down, issued at each poll; "0" appears inside the last
    minute and then freezes until the next train is under 3 minutes away."""
    rng = random.Random(7)
    trains, t = [], 0.0
    while t < 4 * 3600:
        t += rng.uniform(150, 600)
        trains.append(t)
    polls = [i * 30 + rng.uniform(0, 2) for i in range(4 * 120)]
    series, shown = [], None  # shown: (value, issued)
    for pt in polls:
        nxt = next((x for x in trains if x > pt), None)
        value = math.floor((nxt - pt) / 60) if nxt else None
        frozen = shown is not None and shown[0] == 0 and value is not None and value >= 3
        new = shown if frozen else (value, pt - 2)
        if new != shown:
            series.append((pt, new[0], new[1]))
            shown = new
    found = infer_arrivals(series, polls)
    truth = [x for x in trains if polls[1] < x < polls[-1]]
    # Each found arrival is the first sight of "0": within the minute before the true arrival.
    hits = sum(1 for x in truth if any(-62 <= f - x <= 0 for f in found))
    assert hits / len(truth) > 0.9 and len(found) <= len(truth)


def test_summarize():
    s = summarize([240, 300, 360])
    assert s["n"] == 3 and s["median"] == 300 and s["cv"] > 0
