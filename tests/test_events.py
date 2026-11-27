import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from madridsim import config
from madridsim.logger import events, store

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_madrid_time_follows_eu_summer_time():
    # 25 Oct 2026 is the last Sunday of October: 20:00 that evening is CET (UTC+1), the day before CEST.
    assert events.madrid_ts(2026, 10, 25, 20, 0) == datetime(2026, 10, 25, 19, 0, tzinfo=timezone.utc).timestamp()
    assert events.madrid_ts(2026, 10, 24, 20, 0) == datetime(2026, 10, 24, 18, 0, tzinfo=timezone.utc).timestamp()
    assert events.madrid_ts(2027, 3, 28, 12, 0) == datetime(2027, 3, 28, 10, 0, tzinfo=timezone.utc).timestamp()
    assert events.madrid_local(events.madrid_ts(2026, 11, 9, 21, 0)) == datetime(2026, 11, 9, 21, 0)


def test_football_keeps_madrid_venues_and_flags_unset_kickoffs():
    evs = {e["external_id"]: e for e in events.parse_football("laliga", json.loads(_read("laliga_sample.json")))}
    assert set(evs) == {"8", "138", "2", "19", "16", "78"}  # Mendizorroza (Alavés) dropped
    assert {e["venue"] for e in evs.values()} == {"bernabeu", "metropolitano", "butarque", "coliseum", "vallecas"}
    bern = evs["8"]
    assert bern["name"] == "Real Madrid vs Real Sociedad"
    assert bern["start_local"] == "2026-08-26 21:00" and bern["time_known"] == 1  # 19:00Z in summer time
    assert bern["end_ts"] - bern["start_ts"] == 2 * 3600 and bern["end_estimated"] == 1
    assert (bern["lat"], bern["lon"]) == events.VENUES["bernabeu"][2:]
    unset = evs["138"]  # DateUtc 2026-11-29 00:00:00Z: no kickoff yet
    assert unset["time_known"] == 0 and unset["start_local"] == "2026-11-29"
    assert json.loads(evs["19"]["extra"])["home"] == "Rayo Vallecano"  # Rayo at Butarque, by stadium name
    assert events.football_venue("Estadio Riyadh Air", "Atlético de Madrid") == ("metropolitano", "home_team")
    assert events.football_venue("Anfield", "Liverpool") == (None, "home_team")


def test_arena_listing_dates_from_the_card_and_undated_cards_listed():
    sessions, undated = events.parse_arena_listing(_read("movistar_arena_listing_sample.html"))
    by_id = {s["external_id"]: s for s in sessions}
    bryan = by_id["/programacion/evento/bryan-adams-roll-with-the-punches/10-11-2026/20:30"]
    assert bryan["name"] == "Bryan Adams - Roll with the Punches"
    assert bryan["start_local"] == "2026-11-10 20:30" and bryan["time_known"] == 1
    assert bryan["end_ts"] - bryan["start_ts"] == 3 * 3600 and bryan["end_estimated"] == 1
    assert bryan["venue"] == "movistar_arena" and bryan["url"].startswith("https://www.movistararena.es/")
    basket = next(s for s in sessions if s["external_id"].endswith("/3-12-2026/00:00"))
    assert basket["time_known"] == 0 and basket["start_local"] == "2026-12-03"
    assert undated == [("/programacion/evento/disney-on-ice-un-viaje-m-gico", "Disney On Ice- Un Viaje Mágico")]


def test_arena_event_page_gives_every_session():
    s = events.parse_arena_event_page(_read("movistar_arena_event_sample.html"), "Disney On Ice")
    assert [x["start_local"] for x in s] == ["2027-02-11 19:00", "2027-02-12 19:00", "2027-02-13 16:00"]
    assert all(x["name"] == "Disney On Ice" for x in s)


def test_ifema_json_ld_with_ipm_venue():
    evs = {e["name"]: e for e in events.parse_ifema(_read("ifema_calendar_sample.html"))}
    assert set(evs) == {"Privel", "Construtec", "8 Congreso APD de Directivos"}
    p = evs["Privel"]
    assert p["venue"] == "ifema" and p["start_local"] == "2026-11-04" and p["time_known"] == 0
    assert p["end_local"] == "2026-11-06 00:00" and p["end_estimated"] == 0  # endDate 5 Nov, inclusive
    assert evs["8 Congreso APD de Directivos"]["venue"] == "ipm"


def test_a_changed_page_records_a_failed_poll_and_keeps_going(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    conn = store.connect(tmp_path / "t.sqlite")
    pages = {
        events.FEEDS["laliga"]: (200, _read("laliga_sample.json")),
        events.FEEDS["ucl"]: (200, "[]"),
        events.FEEDS["arena"]: (200, "<html><body>new design, no cards</body></html>"),
        events.FEEDS["ifema"]: (503, "busy"),
    }

    def handler(req):
        status, body = pages.get(str(req.url), (404, ""))
        return httpx.Response(status, text=body)

    logger = events.EventsLogger(conn)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await logger.poll(client)

    asyncio.run(go())  # laliga worked, so no exception
    polls = {r["source"]: r for r in conn.execute("SELECT * FROM polls")}
    assert polls["events_laliga"]["ok"] == 1 and polls["events_laliga"]["n_rows"] == 6
    assert polls["events_arena"]["ok"] == 0 and "no event cards" in polls["events_arena"]["error"]
    assert polls["events_ifema"]["ok"] == 0 and polls["events_ifema"]["http_status"] == 503
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 6
    assert logger.due["arena"] < logger.due["laliga"]  # failures retry sooner than a day

    # Seen again a day later: one row per match, first_seen kept, last_seen moved.
    first = conn.execute("SELECT first_seen, last_seen FROM events WHERE external_id='8'").fetchone()
    events.upsert_events(conn, events.parse_football("laliga", json.loads(_read("laliga_sample.json"))),
                         first["last_seen"] + 86400)
    again = conn.execute("SELECT first_seen, last_seen FROM events WHERE external_id='8'").fetchone()
    assert again["first_seen"] == first["first_seen"] and again["last_seen"] == first["last_seen"] + 86400
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 6

    # Every due feed failing raises (the run loop logs it).
    for f in logger.due:
        logger.due[f] = 0
    pages[events.FEEDS["laliga"]] = (500, "")
    pages[events.FEEDS["ucl"]] = (500, "")
    with pytest.raises(RuntimeError):
        asyncio.run(go())
