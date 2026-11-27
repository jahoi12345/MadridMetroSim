# Reliability tab: add buses and Cercanías

Status: draft for approval, 2026-10-22. Not committed (this repo is never committed to).

## Intent

The Reliability tab (`web/src/panel/GapsTab.jsx`, `/api/headways`) answers one question for Metro: how
long do you actually wait between trains on each line, and how does that compare with the timetable.
The user wants the same tab to say how dependable **buses (EMT)** and **commuter rail (Cercanías)** are,
using the data the logger already collects, each in the measure that suits it. The site's promise is
"journeys ranked by how reliably they get you there"; today only the Metro leg of that is visible.

## Goals

- Reliability tab gets a mode switch: **Metro | Cercanías | Buses**. Metro behaves exactly as today.
- **Buses**: per line, the wait between buses (usual gap, 9-in-10 gap, irregularity, vs timetable), then a
  line detail with a gap histogram, a through-the-day chart with the timetable drawn on it, and the least
  regular stops. Same look and reading as Metro.
- **Cercanías**: per line, how late trains run (typical lateness, 9-in-10 lateness, share within a minute,
  share 5+ minutes late), then a line detail with a lateness histogram and a through-the-day chart.
- Bus lines are visibly marked **partial coverage** (decided by the user): buses are timed only at the 20
  stops we poll today.
- Plain-language copy in the existing sparse style (the earlier "Reliability text stripped" decision stands).

## Non-goals

- No change to Metro's numbers, columns or endpoint (`/api/headways` stays as is).
- No score or ranking that mixes modes. The measures differ on purpose.
- No new stops polled for buses (widening `EMT_STOPS` on the Oracle server is a separate piece of work).
- No interurban or urban-town buses: we hold their timetables but log no live data for them.
- No new logging, no backfill, no change to how the route planner uses Cercanías delays.
- No per-station ranking for Cercanías in this version (lateness builds along a trip, so such a list would
  mostly show the terminus). Revisit if wanted.

## Anti-goals (a failure even if it "works")

- Bus numbers that read as whole-line reliability when they are not.
- Cercanías figures shown as a verdict without saying how much data is behind them (see Constraints).
- Any change that makes the Metro tab slower, different or harder to reach.

## Constraints and facts the design rests on

All checked against the logged data on 2026-10-22.

- **Data so far is about one day** for every source (Renfe from 01:52, EMT from 10:24 on 2026-10-22). The
  7-day and 30-day windows will equal "everything so far" for now.
- **Bus arrivals are readable from EMT estimates.** `emt_arrivals` has, per poll of a stop, each approaching
  bus (`bus_id`), its `estimate_s` and `distance_m`. A stop is polled every 74 s (median; 99% within 118 s;
  0.18% of spacings exceed 3 min). A bus's estimate counts down and it drops off the list. Of 10,882 bus
  visits (one bus, one stop, one line) 77% ended with a last estimate of 120 s or less (a usable arrival),
  7% ended at 121-300 s, and 16% vanished with more than 300 s to go (not usable). About 3% of visits were
  still approaching when the data ended; they are counted within those figures.
- **What the logs say about a stop's polls.** `polls` has no stop column, and a successful poll that finds no
  buses leaves no `emt_arrivals` row (485 of 12,016 successful EMT polls, 4.0%). Polls run round-robin: any two
  successive polls are about 3.7 s apart (p99 6.1 s, largest 14 s today), each stop is polled once a round
  (about 74 s, because the logger spreads the stops across its interval), and a failed poll names its stop in
  `error` ("stop 5580: ..."; 2 failed today). So "the stop was polled successfully" can be established from
  global poll continuity plus the failed-poll text, with no logger change. Tested on the 8,416 visits that
  ended at 120 s or less: 99.7% are confirmed this way and 99.8% by the stop's own next row, a 0.2% difference.
- **Arrival time** for a usable visit is the last sighting plus its last estimate, no later than the next poll
  of that stop. Timing is good to roughly half a poll interval (about 30-40 s), so a gap is good to about a
  minute. Fine for 5-12 minute gaps, rough for bunched buses seconds apart.
- **EMT line names.** The API's `line` equals the GTFS `route_short_name`. `001` and `002` are real, separate
  lines (Atocha-Moncloa, Puerta de Toledo-Argüelles), while the GTFS `route_id` `001` is line 1. **Always match
  by short name, never by route id.** Direction: the API's `destination` text matches GTFS `trip_headsign`
  after upper-casing and stripping accents.
- **EMT timetable** (`data/gtfs/emt/frequencies.txt`, 86,871 rows): the band's `headway_secs` *is* the line's
  scheduled gap for that direction. Many trips in one band repeat the same headway; none of the 11,828
  (line, headsign, service, band) cells has two different headways. Checked against observation: line 27 to
  Plaza Castilla observed medians 5.5-9.4 min vs 6.0 scheduled; line 2 to Manuel Becerra 8-10 vs 9; line 146
  to Los Molinos 10.8 vs 11. (Dividing by the number of trips gives absurd 0.1-minute gaps: do not.) Services
  are `LA` Mon-Fri, `LJ` Mon-Thu, `VV` Fri, `SA`, `FE`, plus dated exceptions in `calendar_dates.txt`; bands run
  to 31:00. The planner's `routing/model.py: active_services(feed, day)` already resolves this for a date.
- **Cercanías delays are real relative to the published timetable.** `analysis/delays.py: stored_delays` gives
  one delay per stop visit. In a 2,000-visit sample the feed's implied scheduled time matched the static
  timetable within a minute in 99.7% of visits. The numbers are bleak: over the last 24 h only 4-18% of stop
  visits were within a minute, and on every line except C1 (7%) 42-64% were 5+ minutes late.
  It is one day and possibly a bad one, which is why the data window must be visible in the UI.
- Query cost today: Cercanías `stored_delays` for 24 h takes 0.3 s; loading a day of bus rows takes 0.3 s.
  At today's rates a 30-day window is roughly 30x that (about 11 M bus rows, 29 M Renfe rows).

## Approaches considered

1. **Mode switch, each mode in its natural measure (chosen by the user).** Metro unchanged; buses show gaps;
   Cercanías shows lateness; two new endpoints; table and detail components reused. Trade-off: columns differ
   by mode, so no like-for-like comparison.
2. Mode switch with the same columns everywhere (derive Cercanías gaps too). Comparable, but more work and
   gaps answer a less useful question for 15-30 minute trains. Not chosen.
3. Separate tabs per mode (the tab bar is already four wide) and a single cross-mode ranked list (needs an
   invented score for unlike measures). Ruled out.

## Design (as decided, then my calls marked "My call")

### Buses (analysis)

- New module, e.g. `src/madridsim/analysis/bus_gaps.py`, reading `emt_arrivals` and `polls` (source `emt`).
- **Visit**: consecutive sightings of one `bus_id` at one stop on one line; a gap of more than 20 minutes
  between sightings starts a new visit (buses loop and return later with the same id). My call.
- **Arrival**: a visit whose last estimate is at most 120 s *and* after which the stop was polled
  successfully through the next 180 s, so we know the bus left the list. Establish that without a stop
  column: successful polls anywhere are never more than 30 s apart in that window, and no failed poll
  names that stop (parse `error`, which begins "stop <id>:"). Do not test it with the stop's own
  `emt_arrivals` rows: a quiet stop's next poll (after the last bus of the night) returns an empty list and
  leaves no row. Anything else is not an arrival. No logger change. My call; thresholds tunable.
- **Gap**: time between consecutive arrivals of the same line towards the same destination at the same
  stop. Leave a gap out if it exceeds 60 minutes, straddles a polling outage (the same continuity test across the gap), or may hide an untimed bus (a
  bus that vanished early whose projected arrival falls inside it). Report how much data this drops. My call,
  thresholds tunable; Metro's `clean_gaps`/`flag_merged` (analysis/headways.py) is the model to follow.
- **Scheduled gap**: look up `headway_secs` for (line short name, normalized headsign, services active on the
  service date, time of day), where before 04:00 belongs to the previous service day and bands past midnight
  are written as hours over 24. A gap's ratio is observed / scheduled, and a line's "vs timetable" is the
  median ratio, exactly as `/api/headways` does for Metro (`ratio_median`).
- Reuse `summarize()` from `analysis/headways.py` for median, p10, p90, cv, n.

### Buses (API)

- `GET /api/reliability/buses?hours=H&line=L`, cached 60 s per (hours, line) like `/api/headways`.
- No `line`: `{hours, records, stops_polled, since, lines: [{line, color, text_color, long_name, stops, n,
  median, p90, cv, ratio_median}]}`; sorted numerically, `001`/`002` and the rest in a sensible order.
- With `line`: `{..., summary (including ratio_median, so the UI needs no second request), histogram,
  hourly (with scheduled_s), stations: [{station_key, station_name, destination, n, median, cv}]}`, same
  shapes as `/api/headways` so the existing charts take them. Stop names from `_emt_stops()` in server.py.
- `stops_polled` is counted from the data (distinct polled stops), never hard-coded. `since` is the first
  logged poll in the window so the UI can say how much data there is. My call.

### Cercanías (analysis and API)

- New module, e.g. `analysis/lateness.py`, built on `stored_delays()`; trip to line via
  `data/gtfs/cercanias/trips.txt` and `routes.txt` (`route_short_name`; the feed has `C4`, `C4a`, `C4b`,
  `C8a`, `C8b`; show the feed's names). Line colours from `routes.txt`.
- Per line: stop visits, median delay, p90 delay, share within a minute (`delays.ON_TIME_S`), share 5+ minutes
  late (300 s). Delays are already clipped to 0..3600 s with early counted as on time. My call on the 5-minute
  threshold: it is the figure riders recognise; the 1-minute figure stays because the planner uses it.
- `GET /api/reliability/cercanias?hours=H&line=L`, same caching and shape conventions: lines table, and for
  one line a summary, a one-minute-bin histogram of lateness (0..15+), an hourly series (hour of the stop's
  scheduled time; median and p10/p90 of lateness, no timetable series). `since` as for buses.

### Front end

- Mode switch at the top of the Reliability tab next to the Window selector; full width on phones. Store:
  `gapMode: "metro" | "cercanias" | "buses"` (default metro). Changing mode clears `gapLine`.
  `openGapLine(line)` (called from the Station tab chips and the train diagram) must set `gapMode: "metro"`.
- `GapsTab.jsx` becomes mode-aware without changing Metro's rendering: per-mode column set, fact list, header
  wording ("Line 3", "C5", "Bus 27"), and data source. The Window selector is shared.
- `Chip` currently reads colours from the Metro network in the store. Bus and Cercanías lines are not
  there, so the API returns each line's colours and the chip takes them as props. (EMT's own colour is a
  single blue for all lines, so bus chips are distinguished by their number.)
- Charts: `Histogram` and `Hourly` (web/src/charts/charts.jsx) hard-code 30-second bins, "gaps between trains"
  wording and the timetable series. Generalize with props for bin width, unit and wording, and let the
  timetable series be absent. Metro output must stay pixel-identical.
- **Partial coverage (user's request)**: in Buses mode both views carry one plain line, "Buses are timed only
  at the N stops we poll, so each line is seen at some of its stops, not all", and each row shows how many
  stops it was timed at. The number comes from the API. My call on the wording and the stops column.
- **Data window**: in Cercanías and Buses modes, when the logged data covers less than the chosen window, say
  so once ("Logging started today 10:24, so this is 12 hours of data"). My call.
- Rows with too few gaps or visits to rank are shown but left out of the "most / least regular" lead
  sentence (Metro uses 50, `MIN_LINE_N`); apply the same idea to Cercanías, with the lead sentence worded for
  lateness. My call.

- On the bus through-the-day chart, a line whose two directions run different headways shows the median of
  the scheduled gaps attached to that hour's gaps. My call.
- Rows in the bus "least regular stops" list are not clickable: the Station tab knows Metro stations only.
  My call.

### Tests

Follow the style of `tests/test_headways.py` (small synthetic inputs): visit and arrival rules including the
120 s cut-off, a polling outage, a bus that vanishes early and the 20-minute split; gap filtering; the EMT
timetable lookup (short-name matching so line `001` is not line 1, after-midnight bands, a date with an
exception service); Cercanías per-line aggregation and thresholds; endpoint shapes through `TestClient`.
One real-data test each for buses and Cercanías, skipped when the data is absent, as `test_routing.py` does.

## Left to the builder

- Whether to derive bus visits and Cercanías lateness on request (today fast) or write a derived table at
  logging time, as `metro_arrivals` is. Measure a 7- and 30-day window first: if either takes more than a
  couple of seconds uncached, derive at logging time. That touches the Oracle logger and needs a deploy,
  so raise it before doing it.
- Exact thresholds in the bus rules, after looking at what they drop.
- Naming, module layout, how GapsTab is split into per-mode pieces.
- Order of bus lines in the table, and what the lead sentence says in each mode.
- Mobile layout of the switch and the extra column.

## Verification

- Metro tab unchanged: same API output byte for byte, same rendering.
- The mode switch works with the keyboard and on a phone-width sheet.
- A bus line's "vs timetable" is plausible against the sample above (line 27, line 2, line 146).
- Every figure shown for buses and Cercanías can be traced to rows in the logger DB.
- After the build, restart the web server on port 8001 and check the three modes in the browser.
