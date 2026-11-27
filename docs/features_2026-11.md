# Route planner features, November 2026

Built 2026-11-11/12. Each section: what it does, where the data comes from, and its limits.

## 1. Fares per option

**What it does.** Every option of a plan (and your own route in "Test your own route") carries `fare`: the adult
single tickets it takes, their total, and the smallest Abono Transporte zone that covers it. The card shows the
price in its facts row ("1 change · 605 m walking · €6.20") with "An Abono Transporte for Zone A covers it" under
it; the open card lists the tickets. A "Most reliable / Cheapest" toggle above the options re-orders them by price
(ties keep the reliability order); the planner's own ranking is unchanged.

**How tickets are counted** (`src/madridsim/routing/fares.py`):
- Metro family (Metro, ML1, ML2, ML3): one ticket per entry, i.e. per run of rides joined by changes inside a
  station; a change through the street is a new ticket. Zone A Metro and ML1 only: Zone A single (flat 1.50 since
  2026-10-01; before that 1.50 up to 5 stations, +0.10 per station, 2.00 from 10). Only MetroNorte/Este/Sur: 1.50.
  Only TFM (Line 9 beyond Puerta de Arganda): 2.00. Only ML2/ML3: 2.00. Any mix: combined ticket 3.00. Airport
  supplement 3.00 when an entry starts or ends at Aeropuerto T1-T2-T3 or T4 (not with an Abono).
- Parla tram (ML4): 1.30, not valid with Metro tickets.
- EMT: 1.50 per bus (Búho night lines too); two or more buses within an hour use a TransBus (1.80, app) when
  cheaper. Airport express 203: 5.00, not covered by the Abono.
- Cercanías: a Renfe single per entry by the number of zones travelled (1-2: 1.70, 3: 1.85, 4: 2.60, 5: 3.40,
  6: 4.05, 7: 5.50).
- Abono: the outermost CRTM zone any ride touches (A, B1, ... E2); its 30-day price is in `abono_price`.

**Data.** All prices and the Cercanías station zones are in `src/madridsim/routing/fares.json`, each section
naming its source; the date checked is in `checked`. Sources: BOCM 31 Dec 2025 (2026 prices = second half of
2025), the CRTM fare finder, the CRTM press release of 10 Sep 2026 (flat 1.50 Zone A single from October 2026),
the CRTM Metro Ligero page, redtransporte.com for Renfe's zone prices, es.wikipedia for Cercanías station zones.
Metro and Metro Ligero station zones come from the CRTM GTFS `zone_id`.

**Limits.**
- The CRTM fare finder still showed the old station ladder on 2026-11-11; the flat fare follows the September
  press release (and press reports of 1 October). If it was never applied, delete the `flat` period in the JSON.
- Renfe zones are estimated from the CRTM rings (a trip through central Madrid counts both sides), not Renfe's
  own zone matrix; Renfe's prices were not read from renfe.com itself. Cards say "(some zones estimated)" only
  when a station is missing from the table, not for this estimate; the plan's note says it.
- Only ordinary adult singles; no 10-trip tickets, youth/large-family discounts, or contactless caps.
- Metro + Cercanías or bus are always separate tickets (true for singles).

**Tests.** `tests/test_fares.py`.

## 2. Last-train warnings and night buses

**What it does.** A late plan (rides from 21:00, or any ride whose last train is within 90 min) shows under each
Metro, Metro Ligero and Cercanías ride "Last Line 9 train from here: 01:51". When the margin between reaching the
platform and that last train is under the option's spread (p90 - p50) plus 3 min, the card warns "Last train at
risk: the last Line 9 from Puerta de Arganda leaves 02:00, 20 min after you'd reach the platform" and the option
ranks as if 10 min slower (`context_penalty_min`, added to `alerts.rank_key`); under 15 min it says "Tight". A
banner over the options says "The Metro closes at 01:30 ... it reopens at 06:00" from 23:30, "The Metro is closed
until 06:00; EMT night buses (Búho, N lines) run meanwhile" after closing, and Line 6's early closing when an
option rides it or its replacement buses.

**How** (`src/madridsim/routing/night.py`, hours in `service_hours.json`):
- The planner works on `night.clip(model)`: each Metro route leaving a line's terminus ends its bands at 01:30
  (the GTFS bands run to 02:00, the end of service). Sections starting where trains change (TFM from Puerta de
  Arganda) run until the trunk's last train arrives there plus a 2-min change (fix of 2026-11-12: Moncloa ->
  Arganda at 00:50 on a Thursday night found nothing, because the last trunk train reached Puerta de Arganda after
  the TFM's GTFS band ended and the planner's half-headway wait pushed past it). Line 6 ends at 23:00 on Sunday to Thursday nights
  until 31 Dec 2026 (CRTM notice, 9 Jan 2026); the free SC1/SC2 replacement buses are in the EMT GTFS already and
  are priced at 0. Loop rides boarding after the closing are dropped (`drop_closed`).
- Night buses: the EMT GTFS has the N lines (24:00-29:59 on the service-day clock), so the planner uses them like
  any bus. Plans leaving 04:00-06:00 also search the previous service day, whose timetable holds those hours
  (before, a 04:40 plan found no night bus).
- Friday and Saturday nights: the Metro closes at 01:30 as on other nights (no regular extension; Line 6 runs
  normally those nights). Tests cover Thursday/Friday/Sunday nights and 02:30/04:40 on a Saturday.

**Limits.**
- 01:30 as the last departure from each terminus is inferred from the entrances' closing and CRTM's reduced-hours
  notices, not from a published timetable; a train's exact last run isn't known (the model is a band, so the
  "last train" is the band's end plus the running time).
- Cercanías / Metro Ligero trips Renfe lists after midnight under the next day's date (a few 00:xx trains a night)
  are not in the day's model, so the planner can't board them; the "last train" time does look them up in the
  next day's timetable.
- Interurban night buses (to Getafe, Alcalá, ...) are not in the model: a plan to the suburbs after 01:30 may find
  nothing.
- One-off extensions (New Year's Eve, big events) and the Christmas Eve early closing are not modelled.

**Tests.** `tests/test_night.py` (toy model and real GTFS plans).

## BiciMAD bike legs (wave 2)

**What.** "Include BiciMAD" (off by default; `bicimad=true` on `/api/plan`, Prefs.bicimad) adds three kinds of
option, simulated and ranked like the rest: bike only (walk to a station with a bike, ride, dock near the
destination, walk), bike to the train (RAPTOR starts from the train stops the bike reaches at least 2 min sooner
than walking), and train then bike (RAPTOR's egress is the bike where it beats walking by 2 min). Bike between two
rides is not offered. Not with step-free.

**Data.** BiciMAD's own open GBFS 2.3 feed (`madrid.publicbikesystem.net/customer/gbfs/v2/`, no key), the same
676-678 stations and counts as EMT MobilityLabs' `/v1|v2|v3/transport/bicimad/stations/`. MobilityLabs is not
polled: the shared account's 20,000 calls a day were at 16,824 by 23:40 on 2026-11-11 (the EMT bus sample). Logger
source `bicimad` (`logger/bicimad.py`, in the default `madridsim log` sources): station_status every 180 s
(`BICIMAD_INTERVAL`, ~12 KB gzipped, 480 requests a day), station_information once a day; tables bike_latest (every
station now), bike_status (a row per change), bike_stations; every request is a `polls` row and an hourly INFO line
counts them. Same `_loop` backoff as the other sources.

**Timing.** 14.5 km/h along the OSM walk graph (carriageways and pedestrian streets; footways x1.3, major roads
x1.15, tunnels/trunk/slip roads never), +10% for one-way streets and lights the pedestrian graph lacks, 1 min to
unlock, 1 min to dock. A bike leg is a `transfer` of kind `bike` (so the Monte Carlo varies it like an in-station
time and older clients still show a step); `metres` 0, `bike_metres` the street distance (walking totals stay
walking).

**Availability.** Leave-now plans use the live counts (the logger's bike_latest when <=10 min old, else the GBFS feed
cached 60 s): stations with 0 bikes / 0 free docks (or not renting / returning) are skipped, <=2 is a warning on the
option. Plans for later can't know availability: every station in service is used and the note says so.

**Files.** `routing/bicimad.py`, `logger/bicimad.py`, `api/bicimad.py` (`GET /api/bicimad/stations`), store schema,
config, CLI default sources; web route card / prefs patch and planner / prefs / server patch in the wave-2 report.

**Limits.** No one-way streets or bike lanes in the graph; e-bike battery and the 30-min fare step not modelled;
the bike's fare is not in the price shown; counts can change before you get there (no reservation).

## Shared live ETA (wave 2)

**What.** "Share ETA" on a planned option (web route card, iOS route detail) or in iOS trip mode makes a link
(`POST /api/share`) to `/static/share.html?t=<token>`: the trip on a map, where the traveller probably is now, and
the expected arrival. The iOS trip mode posts progress (`POST /api/share/<token>/progress`: the step, every leg's
live re-timed times, the ETA, "missed it", ended) on each new step, when the ETA moves >=1 min, and every 2 min.
`GET /api/share/<token>` gives the best timeline: the phone's progress when <=15 min old, else the plan (or the
phone's last times) with the next ride re-timed to the train the live displays / EMT estimates show
(`routing/live.py`), else the plan.

**Privacy.** Tokens are 144 random bits; a share expires 2 h after the expected arrival (progress pushes it on, at
most 36 h after it was made); stored in `data/shares.sqlite` with only the trip, the destination's name and the
latest progress (no IP, device or account). The first 200 m of the first walk are cut off the shared map.

**Tailnet only.** The link is built from the request's host (`https://madridmetro.example.ts.net/...` behind
Tailscale serve), so only people on the tailnet can open it for now; both UIs say so.

**Files.** `api/share.py`, `web/share.html` + `web/src/share/` (Viewer, ShareTrip sheet, shareCore), i18n `share`
namespace, `web/vite.config.js` (second page), iOS `Model/TripShare.swift`, `UI/ShareTripButton.swift`,
TripSession / TripView / RouteDetailView. Tests: `tests/test_share.py`, `tests/test_bicimad.py`, Swift
`ShareAndBikeTests`.

**Also (iOS).** Trip mode's step card shows "Leaves at HH:MM" (or "At HH:MM") instead of a countdown more than an
hour long; the Live Activity shows the time too.

## 3. Event-aware trips

**What it does.** When an option boards, gets off or rides through a station serving a big venue while the crowd
arrives or leaves, its card says so ("Crowds: Real Madrid vs Celta (starts 21:00); Santiago Bernabéu station will
be packed and slow · ranked as if ~8 min slower") and it ranks lower; a banner over the options names the event,
its times and the stations ("... crowds at Goya / O'Donnell before and after; options avoiding them rank higher").

**How** (`src/madridsim/routing/event_crowds.py`, venues in `event_venues.json`):
- Events come from the logger's `events` table (LaLiga, Champions League, Movistar Arena, IFEMA), read by the
  server for each plan (`routing/conditions.py`, cached a minute per 5-minute start) and passed to
  `planner.plan(conditions=...)`.
- Venue -> stations: Bernabéu: Santiago Bernabéu (L10), near Cuzco, Nuevos Ministerios, Concha Espina, Colombia;
  Metropolitano: Estadio Metropolitano (L7), near Las Musas; Movistar Arena (WiZink): Goya, O'Donnell, near Manuel
  Becerra, Lista, Príncipe de Vergara; Vallecas: Portazgo; Getafe: Los Espartales; Leganés: Julián Besteiro;
  IFEMA: Feria de Madrid.
- Rush windows: 90 min before the start to 15 min after; 10 min before the end (football: start + 2 h, arena:
  + 3 h, both estimated) to an hour after. Date-only events (IFEMA fairs) get 09:00-11:00 and 17:30-20:00 on each
  day.
- Ranking: where the penalty belongs. The planner ranks by `alerts.rank_key` (on-time chance with a deadline,
  then p90, then p50), where the alert penalty and the preferences' `pref_penalty_min` already shift an option as
  if it were slower. A new `context_penalty_min` is added there the same way (also used by the last-train risk,
  weather and disruptions). Events: major venues 8 min at the main station, 4 near, 2 riding through; moderate
  venues 4 / 2 / 1; trade fairs 2 / 1 / 0, the worst ride per event, summed over events.

**Limits.** The penalties are judgement, not fitted (event days in the logs start 2026-10-27, too few yet); the
simulation itself doesn't slow the stations, only the ranking moves. Football end times are estimated (start +
2 h; extra time and cup ties run longer). Kick-offs not yet fixed (time_known = 0 in the feed) are treated as
date-only events. Walks to a venue through the crowd, road closures for buses and other venues (concerts at the
Metropolitano, the Caja Mágica, Vistalegre) are not covered.

**Tests.** `tests/test_event_crowds.py`.

## 4. Weather-aware walks

**What it does.** In rain, snow or heat, walks are timed a little slower, the search also tries stops close to
both ends (as "less walking" does, so a bus to the Metro can beat a long walk), and each minute walked outside
counts extra in the ranking. The banner says why ("Raining (3.0 mm/h, forecast for 18:00): options with less
walking first; walks timed 5% slower") and each card says "~9 min walking outside in the rain · ranked as if
~5 min slower".

**How** (`src/madridsim/routing/weather_walks.py`): the logger's `weather_hourly` (Open-Meteo, three points; the
nearest to the trip's midpoint is used). The trip hour's row when logged (the logger keeps today's forecast and
the archive), else, for a trip within the next hour, the latest hour ("current"). Rain >= 0.5 mm/h (or a rain
code with any precipitation): walking x0.95, 0.5 ranking min per outside min; heavy rain >= 4 mm/h: x0.90, 1.0;
snow: x0.80, 1.0; heat >= 32 °C: x0.95, 0.5; >= 36 °C: x0.90, 1.0. The slower walking goes through the request's
travel preferences (walk speed), so the search, the in-station times and the simulation all use it; the plan's
own `prefs` and "your walking speed" note still show what was asked. Outdoor minutes: walks to and from stops
without their in-station part, plus street changes.

**Limits.** The logger fetches only today's forecast (`forecast_days=1`), so a plan for tomorrow has no weather.
Factors are judgement, not fitted. Wind, cold and covered walkways aren't considered; the arrive-by "when to
leave" curve uses the normal walking speed.

**Tests.** `tests/test_weather_walks.py`.

## 5. Live disruption alerts

**What it does.** For a plan leaving now (within 30 min), the server looks at the last few minutes of Metro
platform displays. When a line in one direction shows long waits at three or more stations at once, for at least
two of the last three checks a minute apart, options riding that line and direction through (or just after) those
stations say "Line 5 towards Alameda de Osuna looks disrupted: next train in 14 min at Oporto (usually every 4)"
and rank as if slower by the excess wait (the longest wait less half the usual gap, 5-25 min); the banner names
the line. Replaying the logs for 2 Nov 08:30 (Oporto -> Ventas) ranks Line 6 first, with Line 5 flagged 11.5 min.

**How** (`src/madridsim/routing/disruptions.py`):
- "Usual gap" per display (line, station, platform), day class (weekday / Saturday / Sunday) and hour: the median
  of the logged train gaps (`metro_arrivals`) over the last 7 days (recomputed hourly). This handles branches
  (TFM, MetroSur) whose gaps differ from the line's published headway.
- A display's wait at time t is its countdown run down from its issue time. Long: over max(2 x usual,
  usual + 4 min). A display showing the same countdown (2+ min) for 4 min while its issue time moves on (a train
  not moving) also counts.
- Matching an option: the flagged line, the direction by the destination's words against the ride's headsign /
  direction, and a flagged station among the ride's stations or the 3 before where it boards.

**Tuning and false alarms** (`disruptions.backtest`, replayed on the logger copy of 2026-11-11 23:39, every
5 min from 07:00 to 23:00, 23 Oct - 11 Nov: 3,840 checks). A flag is confirmed when, at most of its flagged
displays, the next logged arrival after the check really was late (> max(1.5 x usual, usual + 3 min)), and a
false alarm when a train came within that.

| threshold | flags | confirmed | false alarms | false-alarm rate |
|---|---|---|---|---|
| 2 x usual or usual + 6 min, 3 stations | 2 | 2 | 0 | 0% |
| **2 x usual or usual + 4 min, 3 stations (chosen)** | **69** | **68** | **1** | **1.4%** |
| 2 x usual or usual + 4 min, 2 stations | 180 | 173 | 7 | 3.9% |
| 1.75 x usual or usual + 3 min, 3 stations | 235 | 196 | 39 | 16.6% |

Most flags come from a few episodes (Line 1 on the morning of 2 Nov, Line 1 towards Valdecarros on 25 Oct
evening, Line 5 on 30 Oct and 2 Nov, Line 3 on 2 Nov).

**Limits.** "Confirmed" uses later readings of the same displays (arrivals are inferred from them), so it catches
glitchy displays but not a display system that is wrong everywhere; how many real incidents it misses is unknown
(Metro publishes no incident feed to compare). Metro only (no live data for Cercanías / Metro Ligero), plans
leaving now only. A line's displays going silent (no readings) is not treated as a disruption.

**Tests.** `tests/test_disruptions.py`.

## 6. Rough crowding estimate

**What it does.** Under each ride: "Usually busy at this time (rough guess)" (quiet / normal / busy / very busy);
on the card, for the busiest ride when busy or worse: "Rough guess: Line 6 is usually packed at this time". The
plan's notes say it is a rough guess and doesn't change the ranking (it doesn't).

**How** (`src/madridsim/routing/crowding.py`): score = day type x hour x place x direction x mode x event.
Day type from the CRTM daily demand series (2025 mean Metro day: weekday 2.24 M, Saturday 1.64 M, Sunday 1.29 M;
holidays as Sunday). Hour: an assumed commuter profile (weekday peaks 08-09, 14 and 18-19; weekends building to the
afternoon and evening). Place: x1.2 for a ride within 2.5 km of Sol, else x0.8. Direction: weekday mornings towards
the centre x1.15 (away x0.85), evenings reversed. Buses x0.9. An event crowd at the ride's stations x1.6.

**Limits.** Per-station and hourly ridership are not public (a CRTM data request would be needed), so the hour
profile, place and direction factors are judgement, not measurement; the day factor is the only measured part.
Line-specific loads (Line 6 and 10 are busier than 9 or 11 at the same hour) are not modelled beyond "central or
not"; carriage-level crowding isn't either.

**Tests.** `tests/test_crowding.py`.

## 7. When nothing runs: last departure, next departure, how far you can get

**What it does.** When a plan has no option with a ride (after the last train, or to a suburb with no night bus in
the model), the server adds `no_service` and the web shows a "No connection at this time" card instead of the bare
"No journey found": "The last departure that still got you there tonight was 01:05 (Line 3 → Line 12, arriving
02:07)", "The next one leaves at 05:40 (C4), arriving 06:20" with a "Plan for 05:40" button, and where it helps
"Tonight you can get as far as Villaverde Alto Cercanías (N14, arriving 03:31); no night bus beyond there, about
4 km left in a straight line: a taxi from there". Spanish texts too.

**How** (`src/madridsim/routing/no_service.py`, `planner.Probe`): quick searches (one RAPTOR run each, no
simulation, walks to the stops computed once per service day): backwards in 20-min steps up to 4 h then refined in
5-min steps; forwards in 30-min steps up to 9 h then refined back. A timetabled first train moves the "leave" time
up to just catch it. "How far": of the stops reachable by riding from the departure within 3 h, the one nearest the
destination, shown only when it is at least 1.5 km nearer than the start and over 1.2 km from the destination.

**Limits.** Times are the planned (expected) ones, not simulated. "km left" is a straight line. No taxi price.
Interurban night buses are not in the model, so for suburbs the "how far" stop is often a city night-bus terminus.
The searches add a few seconds to an empty plan (about 30 probes at ~0.1 s each once the day's model is loaded).

**Tests.** `tests/test_no_service.py` (fake probe, real GTFS probe, `/api/plan`).

## For the iOS app

The plan response gained, per itinerary: `fare` {total, currency, tickets[{what, price, rides}], abono_zone,
abono_covers, abono_excludes, abono_price, estimated}; `last_train_risk` {line, mode, from, at, margin_min, level};
`events` [{name, venue, venue_name, station, role, phase, at, time_known, level, penalty_min}]; `weather_walk`
{minutes, penalty_min, kind}; `disruption` {line, destination, stations, worst_wait_min, usual_min, penalty_min};
`crowd` {level, line, mode, score}; `context_penalty_min` / `context_reasons`. Per ride leg: `last_train` {at,
margin_min, level} and `crowd` {level, score}. Per plan: `service_notes` [{kind, text, ...}] (kinds metro_closed,
metro_closing, line_closure, event, weather, disruption), sentences already in the request's language.
`no_service` (only when no option has a ride): {last, next: {leave, arrive, summary, lines[{mode, line, color,
text_color}]} or null, reach: {stop, name, lat, lon, arrive, rides[{mode, line, color, text_color, from, to,
depart, arrive}], left_m, start_m} or null, text: [sentences]}; an app can show `text` as is, or build its own
lines from the fields, and offer "plan for next.leave". The
"Cheapest" order is client-side (sort by `fare.total`, ties in the planner's order).
