"""Big events in Madrid (football, Movistar Arena, IFEMA), logged once a day. Nothing models them yet.

Sources (each fetched about once a day, polls recorded as events_<feed>):
- laliga, ucl: fixturedownload.com JSON feeds (la-liga-2026, champions-league-2026). The licence is not
  stated, so keep to ~1 request per feed per day. Fields DateUtc, Location, HomeTeam, AwayTeam. Kickoffs
  not set yet show 00:00:00Z: stored with time_known=0 and the feed's placeholder date (the real day may be
  anywhere in that round's weekend). Only Madrid-area venues are kept (VENUES).
- arena: the Movistar Arena (ex WiZink Center) listing page, https://www.movistararena.es/programacion.
  Each card links /programacion/evento/<slug>/<d-m-yyyy>/<HH:MM> and carries <time datetime="..+01:00">.
  Cards for multi-day events have no date; their event page is fetched (a few per day, spaced) and its
  schema.org Event JSON-LD gives every session. The per-session ICS (/api/calendar/ics.php?id=<n>) only
  repeats the start with a fixed 2 h end, so it is not used. A 00:00 start (basketball before the league sets
  times) is stored as time_known=0. Ends are estimated: start + 3 h.
- ifema: https://www.ifema.es/calendario, schema.org Event JSON-LD (dates only). Some events are at IPM
  (IFEMA Palacio Municipal), not the fairground; the venue says which.

One row per (source, external_id): match number, session URL path or event URL. A changed kickoff updates the
row in place (football, IFEMA); an arena session that changes time gets a new row and the old one stops
being seen (last_seen). Times are unix seconds plus the Madrid local time as text. When a page changes and
nothing parses, the poll is recorded as failed (error text) and retried in RETRY_S; the logger keeps going.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import httpx

from madridsim.logger import store

DAY_S = 86400
RETRY_S = 2 * 3600
FOOTBALL_HOURS = 2
ARENA_HOURS = 3
ARENA_PAGE_GAP_S = 2.0
ARENA_MAX_PAGES = 15

FEEDS = {
    "laliga": "https://fixturedownload.com/feed/json/la-liga-2026",
    "ucl": "https://fixturedownload.com/feed/json/champions-league-2026",
    "arena": "https://www.movistararena.es/programacion",
    "ifema": "https://www.ifema.es/calendario",
}
ARENA_BASE = "https://www.movistararena.es"

# key -> (name, municipality, lat, lon). Coordinates from OpenStreetMap (Nominatim), checked 2026-10-27.
VENUES: Dict[str, Tuple[str, str, float, float]] = {
    "bernabeu": ("Estadio Santiago Bernabéu", "Madrid", 40.45304, -3.68820),
    "metropolitano": ("Riyadh Air Metropolitano", "Madrid", 40.43601, -3.59970),
    "vallecas": ("Estadio de Vallecas", "Madrid", 40.39176, -3.65874),
    "coliseum": ("Coliseum (Getafe)", "Getafe", 40.32572, -3.71493),
    "butarque": ("Estadio Municipal de Butarque", "Leganés", 40.34056, -3.76064),
    "movistar_arena": ("Movistar Arena", "Madrid", 40.42386, -3.67179),
    "ifema": ("IFEMA Madrid (Recinto Ferial)", "Madrid", 40.46637, -3.61721),
    "ipm": ("IFEMA Palacio Municipal", "Madrid", 40.46212, -3.61678),
}
# Venue-name keywords (accents stripped, lower case) first; the home team only when the name matches none.
_VENUE_WORDS = [("bernabeu", "bernabeu"), ("metropolitano", "metropolitano"), ("vallecas", "vallecas"),
                ("butarque", "butarque"), ("coliseum", "coliseum")]
_HOME_TEAMS = [("real madrid", "bernabeu"), ("atletico", "metropolitano"), ("rayo vallecano", "vallecas"),
               ("getafe", "coliseum"), ("leganes", "butarque")]


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower()


# ---------- Madrid local time without zoneinfo (EU rule: CEST from the last Sunday of March 01:00 UTC
# to the last Sunday of October 01:00 UTC) ----------

def _last_sunday(year: int, month: int) -> int:
    d = date(year, month, 31)  # March and October both have 31 days
    return 31 - (d.weekday() + 1) % 7


def madrid_offset_h(utc: datetime) -> int:
    y = utc.year
    start = datetime(y, 3, _last_sunday(y, 3), 1, tzinfo=timezone.utc)
    end = datetime(y, 10, _last_sunday(y, 10), 1, tzinfo=timezone.utc)
    return 2 if start <= utc < end else 1


def madrid_ts(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> float:
    """Unix time of a Madrid wall-clock time (the repeated hour in October resolves to summer time)."""
    local = datetime(y, m, d, hh, mm, tzinfo=timezone.utc)
    for off in (2, 1):
        utc = local - timedelta(hours=off)
        if madrid_offset_h(utc) == off:
            return utc.timestamp()
    return (local - timedelta(hours=1)).timestamp()


def madrid_local(ts: float) -> datetime:
    utc = datetime.fromtimestamp(ts, timezone.utc)
    return (utc + timedelta(hours=madrid_offset_h(utc))).replace(tzinfo=None)


def _event(source: str, external_id: str, name: str, venue: str, venue_name: str, start_ts: float,
           time_known: bool, end_ts: Optional[float], end_estimated: bool, url: Optional[str] = None,
           extra: Optional[dict] = None) -> dict:
    v = VENUES.get(venue)
    loc = madrid_local(start_ts)
    return {
        "source": source, "external_id": external_id, "name": name, "url": url, "venue": venue,
        "venue_name": venue_name, "lat": v[2] if v else None, "lon": v[3] if v else None,
        "start_ts": start_ts, "start_local": loc.strftime("%Y-%m-%d %H:%M" if time_known else "%Y-%m-%d"),
        "time_known": int(time_known), "end_ts": end_ts,
        "end_local": madrid_local(end_ts).strftime("%Y-%m-%d %H:%M") if end_ts is not None else None,
        "end_estimated": int(end_estimated),
        "extra": json.dumps(extra, ensure_ascii=False) if extra else None,
    }


# ---------- football ----------

def football_venue(location: str, home: str) -> Tuple[Optional[str], str]:
    """(venue key or None, 'name' | 'home_team'): the stadium name decides; the home team is the fallback
    for a renamed stadium (the feeds use sponsor names, e.g. 'Riyadh Air Metropolitano')."""
    loc, team = _plain(location), _plain(home)
    for word, key in _VENUE_WORDS:
        if word in loc:
            return key, "name"
    return next((key for word, key in _HOME_TEAMS if word in team), None), "home_team"


def parse_football(feed: str, matches: list) -> List[dict]:
    if not isinstance(matches, list) or (matches and not isinstance(matches[0], dict)):
        raise ValueError("football feed is not a list of matches")
    out = []
    for m in matches:
        location, home, away = m.get("Location") or "", m.get("HomeTeam") or "", m.get("AwayTeam") or ""
        venue, matched_by = football_venue(location, home)
        if venue is None:
            continue
        raw = (m.get("DateUtc") or "").strip()
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc)
        known = not raw.endswith("00:00:00Z")
        if known:
            start = dt.timestamp()
            end = start + FOOTBALL_HOURS * 3600
        else:
            start = madrid_ts(dt.year, dt.month, dt.day)
            end = start + DAY_S
        extra = {"home": home, "away": away, "round": m.get("RoundNumber"), "group": m.get("Group"),
                 "home_score": m.get("HomeTeamScore"), "away_score": m.get("AwayTeamScore"),
                 "venue_matched_by": matched_by}
        out.append(_event(feed, str(m.get("MatchNumber")), f"{home} vs {away}", venue, location, start, known,
                          end, True, extra=extra))
    return out


# ---------- Movistar Arena ----------

_SESSION_RE = re.compile(r"/programacion/evento/([a-z0-9-]+)/(\d{1,2})-(\d{1,2})-(\d{4})/(\d{1,2}):(\d{2})")
_ARTICLE_RE = re.compile(r'<article class="event-card.*?</article>', re.S)


def _arena_session(path_match, name: str, iso: Optional[str] = None, extra: Optional[dict] = None) -> dict:
    slug, d, m, y, hh, mm = path_match.groups()
    path = path_match.group(0)
    if iso:
        start = datetime.fromisoformat(iso).timestamp()
    else:
        start = madrid_ts(int(y), int(m), int(d), int(hh), int(mm))
    known = (int(hh), int(mm)) != (0, 0)
    if not known:
        start = madrid_ts(int(y), int(m), int(d))
    end = start + (ARENA_HOURS * 3600 if known else DAY_S)
    return _event("arena", path, name, "movistar_arena", "Movistar Arena", start, known, end, True,
                  url=ARENA_BASE + path, extra=extra)


def parse_arena_listing(page: str) -> Tuple[List[dict], List[Tuple[str, str]]]:
    """(dated sessions, [(event page path, name)] for cards without a date)."""
    articles = _ARTICLE_RE.findall(page)
    if not articles:
        raise ValueError("no event cards on the Movistar Arena listing (page layout changed?)")
    sessions, undated, seen = [], [], set()
    for a in articles:
        href = re.search(r'href="(/programacion/evento/[^"#?]+)"', a)
        if not href:
            continue
        detail = re.search(r'data-event-detail="([^"]*)"', a)
        name = html.unescape(detail.group(1)).strip() if detail else href.group(1).split("/")[3]
        loc = re.search(r'event-card__location">([^<]*)<', a)
        if loc and "movistar arena" not in _plain(html.unescape(loc.group(1))):
            continue  # a card for another venue
        sm = _SESSION_RE.search(href.group(1))
        if sm:
            if sm.group(0) in seen:
                continue
            seen.add(sm.group(0))
            t = re.search(r'<time datetime="(\d{4}-\d\d-\d\dT[^"]+)"', a)
            sub = re.search(r"</h3>\s*<p>([^<]*)</p>", a)
            sessions.append(_arena_session(sm, name, t.group(1) if t else None,
                                           {"subtitle": html.unescape(sub.group(1)).strip()} if sub else None))
        elif href.group(1) not in {p for p, _ in undated}:
            undated.append((href.group(1), name))
    return sessions, undated


def _json_ld(page: str) -> list:
    out = []
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            x = stack.pop(0)
            if isinstance(x, dict):
                out.append(x)
                if isinstance(x.get("@graph"), list):
                    stack.extend(x["@graph"])
    return out


def _is_event(x: dict) -> bool:
    t = x.get("@type")
    return "Event" in (t if isinstance(t, list) else [t])


def parse_arena_event_page(page: str, name: str) -> List[dict]:
    out, seen = [], set()
    for x in _json_ld(page):
        if not _is_event(x):
            continue
        sm = _SESSION_RE.search(x.get("url") or "")
        if not sm or sm.group(0) in seen:
            continue
        seen.add(sm.group(0))
        out.append(_arena_session(sm, name, x.get("startDate") if "T" in str(x.get("startDate")) else None))
    return out


# ---------- IFEMA ----------

def parse_ifema(page: str) -> List[dict]:
    events = [x for x in _json_ld(page) if _is_event(x)]
    if not events:
        raise ValueError("no schema.org Event on the IFEMA calendar (page layout changed?)")
    out = []
    for x in events:
        url, start_s = x.get("url"), str(x.get("startDate") or "")[:10]
        if not url or not re.match(r"\d{4}-\d\d-\d\d$", start_s):
            continue
        end_s = str(x.get("endDate") or start_s)[:10]
        if not re.match(r"\d{4}-\d\d-\d\d$", end_s):
            end_s = start_s
        loc = x.get("location") or {}
        loc = loc[0] if isinstance(loc, list) and loc else loc
        loc_name = html.unescape(str(loc.get("name") or "")) if isinstance(loc, dict) else ""
        street = _plain(str(((loc.get("address") or {}) if isinstance(loc, dict) else {}).get("streetAddress") or ""))
        p = _plain(loc_name)
        venue = "ipm" if ("ipm" in p.split() or "palacio municipal" in p or "capital de espana" in street) else (
            "ifema" if ("ifema" in p or "partenon" in street) else "other")
        sy, sm_, sd = (int(v) for v in start_s.split("-"))
        ey, em, ed = (int(v) for v in end_s.split("-"))
        extra = {"description": html.unescape(str(x.get("description") or ""))[:300] or None}
        out.append(_event("ifema", url, html.unescape(str(x.get("name") or "")).strip(), venue, loc_name,
                          madrid_ts(sy, sm_, sd), False, madrid_ts(ey, em, ed) + DAY_S, False, url=url,
                          extra=extra))
    return out


# ---------- storage + logger ----------

_COLS = ("source", "external_id", "name", "url", "venue", "venue_name", "lat", "lon", "start_ts", "start_local",
         "time_known", "end_ts", "end_local", "end_estimated", "extra")


def upsert_events(conn, events: List[dict], seen_at: float) -> None:
    cols = ", ".join(_COLS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in _COLS[2:])
    conn.executemany(
        f"INSERT INTO events ({cols}, first_seen, last_seen) VALUES ({', '.join('?' * (len(_COLS) + 2))})"
        f" ON CONFLICT(source, external_id) DO UPDATE SET {updates}, last_seen = excluded.last_seen",
        [tuple(e[c] for c in _COLS) + (seen_at, seen_at) for e in events])


class EventsLogger:
    """Ticks hourly; each feed is fetched when due: at start, then a day after a success or RETRY_S after a
    failure. Failures are recorded in polls; poll() raises only when every due feed failed."""

    source = "events"
    interval = 3600

    def __init__(self, conn, feeds: Optional[List[str]] = None):
        self.conn = conn
        self.feeds = feeds or list(FEEDS)
        self.due = {f: 0.0 for f in self.feeds}

    async def _get(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        resp = await client.get(url, timeout=30, follow_redirects=True)
        resp.raise_for_status()
        return resp

    async def _feed(self, client: httpx.AsyncClient, feed: str) -> List[dict]:
        resp = await self._get(client, FEEDS[feed])
        self._raw = (resp.content, "json" if feed in ("laliga", "ucl") else "html")
        if feed in ("laliga", "ucl"):
            return parse_football(feed, resp.json())
        if feed == "ifema":
            return parse_ifema(resp.text)
        sessions, undated = parse_arena_listing(resp.text)
        for path, name in undated[:ARENA_MAX_PAGES]:
            await asyncio.sleep(ARENA_PAGE_GAP_S)
            try:
                page = await self._get(client, ARENA_BASE + path)
                sessions += [s for s in parse_arena_event_page(page.text, name)
                             if s["external_id"] not in {x["external_id"] for x in sessions}]
            except Exception:  # noqa: BLE001 - one event page shouldn't lose the listing
                continue
        return sessions

    async def poll_feed(self, client: httpx.AsyncClient, feed: str) -> int:
        source = f"events_{feed}"
        polled_at = time.time()
        self._raw = None
        try:
            events = await self._feed(client, feed)
            if not events and feed != "ucl":
                raise ValueError("no Madrid events parsed")
        except Exception as exc:  # noqa: BLE001
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            raw_path = store.archive_raw(source, polled_at, *self._raw) if self._raw else None
            store.record_poll(self.conn, source, polled_at, False, status, error=repr(exc)[:500], raw_path=raw_path)
            self.conn.commit()
            raise
        raw_path = store.archive_raw(source, polled_at, *self._raw)
        upsert_events(self.conn, events, polled_at)
        store.record_poll(self.conn, source, polled_at, True, 200, len(events),
                          int((time.time() - polled_at) * 1000), raw_path=raw_path)
        self.conn.commit()
        return len(events)

    async def poll(self, client: httpx.AsyncClient) -> None:
        now = time.time()
        due = [f for f in self.feeds if self.due[f] <= now]
        errors = []
        for feed in due:
            try:
                await self.poll_feed(client, feed)
                self.due[feed] = time.time() + DAY_S
            except Exception as exc:  # noqa: BLE001
                self.due[feed] = time.time() + RETRY_S
                errors.append(f"{feed}: {exc!r}")
        if due and len(errors) == len(due):
            raise RuntimeError("; ".join(errors)[:500])
