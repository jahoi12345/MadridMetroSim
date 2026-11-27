# Trip-time calibration, November 2026

## The question

Each plan promises "9 in 10 by HH:MM" (its p90). After the 28 Oct timing fix the scorecard showed Metro trips
inside p90 100% of the time and arriving 0.9 min before p50, so the predictions looked about a minute too cautious.
The aim: about 90% inside p90 with an unbiased p50, without tuning to one trip.

## What the scorecard sample really shows

Server scorecard copied 2026-11-11 23:12, top-ranked itinerary, scored, bus rides not at a planned time.

- **The split by `served_at` isn't clean.** Backfill rows take their trip's departure as `served_at`, so 11 trips
  replayed with the fixed code (`code_hash` 186a58508726, first seen 2026-10-28 13:08) land in "before". Split by
  `code_hash`: 3e248d57895d 30 Metro trips (47% inside p90, +5.9 min), bde6e5fc7507 38 (74%, +1.9),
  186a58508726 77 (100%, −0.72). The yardstick changed as well: 64 of the 68 "before" trips were scored
  before the replay began borrowing trains from neighbouring stations, so their waits were measured long.
- **The "after" sample is narrow.** 58 of its 77 Metro trips are backfill replays, and 64 are three OD pairs:
  Cuatro Caminos → Banco de España (the tracked trip, 41), Moncloa → Goya (15) and Sol → Retiro (8). At the
  tracked trip's platform, waits run 41 s under the model's. That is one platform, not the network.
- **About 1 min of the p90 margin is walking that can't be observed.** The replay takes walks and changes at
  their planned time, but the served prediction includes walking-speed spread. Re-simulated on the same 77
  trips, the transit-only prediction has p90 − p50 = 3.0 min, against 4.0 as served. It puts 96% inside p90
  with a −0.6 min bias, against 100% and −0.85. So a scorecard reading above 90% is expected by construction.

## Method

The backtest machinery (`analysis/backtest.py`) was used on a copy of the server's logger made 2026-11-11
(tables the replay and the fits read). 1,200 cases were drawn: random station-to-station Metro pairs, Cercanías
pairs and EMT stops (`sample_cases`, seed 11), with departures uniform over 06:00–23:30 from 2026-10-29 to
2026-11-10. Each case was planned and replayed with fits refitted every 24 h on the 14 days before its day. Of
these, 818 replayed in full (Metro, Cercanías and Metro + Cercanías), and 74 bus cases replayed with the bus
ride at its planned time.

- **Train:** 2026-10-29..11-04 (387 cases). Diagnosis and the choice of changes.
- **Test:** 2026-11-05..11-10 (431 cases). Not looked at until the changes were fixed.

Coverage at pXX is the share of trips arriving by the predicted pXX (target XX%). Bias is actual − p50, mean and
median, in minutes. Unless marked "served", figures are transit-only (walking at the planned speed, as the replay
assumes). Line group: "MetroSur/branches" is any trip with a Metro ride on Line 12 or on the outer sections of
Lines 7, 9 or 10. Time of day: peak is weekdays 07–10 and 17–20; night is from 22:00 (service hours 22–27).

## Diagnosis by component (train window, Metro legs unless stated)

| Component | Actual | Model | Note |
|---|---|---|---|
| Wait for the train (519 boardings) | 173 s | 188 s | −15 s per boarding; PIT spread right (sd 0.283 vs 0.289) |
| … weekday, band on measured headway | 155 s | 162 s | |
| … Fri/Sat/Sun or branch, band on **published** headway | 163–210 s | 176–231 s | −13 to −34 s; with the logged mean instead: within ±10 s |
| Ride (hop times, incl. dwell) | 613 s | 608 s | +5 s; PIT sd 0.290: spread right. Branches +12 s |
| Dwell at boarding | — | — | not modelled and not replayed (a train is "caught" on arrival); no bias either way |
| Change walks / interchanges | planned | planned | centred (mean-1 lognormal); spread only in the served variant |
| Access / egress walks | planned | planned + ~2% | walking-speed spread (sd 0.18 m/s) can't be observed; ~1 min of served p90 margin |
| Cercanías ride (228 legs) | +75 s over the timetable | ±0 | trains take 4–5% longer than scheduled between any two stops |

**Root cause of the Metro wait pessimism.** `routing/measured.py` replaces a band's published headway with the
logged mean only when the gaps come from at least `MIN_DAYS = 3` days of that day type. A 14-day window holds two
Fridays, two Saturdays and two Sundays, so those days never qualified. They always ran on the published headway,
which runs longer than the trains (published vs logged on the boardings sampled: Friday 331 vs 304 s, Sunday 432
vs 400, Saturday 412 vs 407).
Over the 13 days, 548 of 891 sampled Metro boardings were on a published band.

**The +1.6 min Cercanías bias still holds.** On the broad sample, Cercanías trips arrived +2.3 min (train) and
+1.3 min (test) after p50 on average, with a median of +0.9 / +0.4 and only 85–89% inside p90. Most of it is the ride:
the Monte Carlo spread rides around the timetable with a mean of 1. Renfe's logged delays show trains gaining
delay between stops: mean log ratio +0.034 (+65 s on the average ride), +20 s on 4–10 min rides, +150 s on 40–60
min rides.

## Changes

1. **`routing/measured.py`: `ADAPTIVE_MIN_DAYS`.** A day type the window has fewer than `MIN_DAYS` logged days of
   now needs every one of them (`days_needed`, `logged_days`): two of two Saturdays, not three of two.
   Weekdays still need 3.
2. **`routing/montecarlo.py`: `FIT_RIDE_MEAN` / `RIDE_MEAN_MODES = ("metro", "cercanias")`.** `fit_rides` also
   fits the mean actual/planned ratio of rides (total actual over total planned seconds). The mode's figure is
   shrunk towards 1 and each line's towards the mode's, by vehicle runs, as with every other figure. The
   ride-time spread is then measured around that mean. `simulate` scales Metro and Cercanías rides by it
   (`Distributions.ride_factor`). Fitted values: Cercanías 1.047–1.058; Metro 1.000 (already planned on measured
   hop times). EMT is left out because bus rides can't be checked (see below).
   `Distributions.__setstate__` fills in fields missing from an older pickle.

Not changed: walking spread (unobservable, and it belongs in a door-to-door forecast), hop-time quantile (Metro
ride PIT is flat: mean +5 s, spread right) and gap CV (wait PIT spread right).

## Results: before → after, held-out test days (2026-11-05..10)

Both arms were planned and replayed from scratch on the same 1,200 sampled cases. "Before" is the code as of
2026-11-11; "after" adds both changes. The rows are cases replayed in both arms. Transit-only coverage ≤p50 /
≤p80 / ≤p90 / ≤p95 and bias (mean, median) in minutes:

| Group (test days) | n | Before | After |
|---|---|---|---|
| All | 430 | 50 / 79 / 91 / 95 %, +0.64 / +0.01 | 54 / 82 / 91 / 95 %, +0.07 / −0.36 |
| Metro only | 289 | 50 / 79 / 92 / 97 %, +0.28 / −0.09 | 53 / 81 / 91 / 97 %, +0.16 / −0.15 |
| With Cercanías | 141 | 49 / 80 / 89 / 92 %, +1.34 / +0.44 | 57 / 85 / 91 / 93 %, −0.13 / −1.08 |
| Bus (ride at planned time) | 45 | 31 / 51 / 67 / 76 %, +6.1 / +4.0 | unchanged (EMT not touched) |
| Metro central | 237 | 55 / 80 / 90 / 94 %, +0.21 / −0.40 | 58 / 80 / 89 / 93 %, +0.06 / −0.41 |
| MetroSur / branches | 123 | 41 / 77 / 92 / 99 %, +0.85 / +1.49 | 46 / 82 / 94 / 99 %, +0.21 / +0.95 |
| Peak | 71 | 48 / 76 / 90 / 93 %, +0.50 / +0.05 | 54 / 77 / 87 / 92 %, +0.14 / −0.41 |
| Off-peak | 334 | 50 / 81 / 92 / 97 %, +0.46 / −0.10 | 55 / 84 / 93 / 97 %, −0.19 / −0.38 |
| Night | 25 | 46 / 65 / 77 / 85 %, +3.21 / +0.27 | 44 / 64 / 76 / 84 %, +3.29 / +0.73 |

Train days (2026-10-29..11-04), the same way: Metro 54 / 86 / 95 / 99 %, −0.33 → 53 / 84 / 94 / 98 %, −0.19;
Cercanías 45 / 75 / 86 / 91 %, +2.03 / +0.70 → 51 / 80 / 90 / 94 %, +0.69 / −0.14. Over all 13 days (814
cases), Metro is 92% inside p90 with bias 0.00 / −0.13; Cercanías goes from 87% and +1.69 / +0.62 to 90% and
+0.29 / −0.63.

As served (with walking spread, which is what the scorecard compares), test-day Metro goes from 93% inside p90
and +0.16 to 93% and +0.04. The scorecard will keep reading a few points above 90% for the reason given above.

What the numbers say:

- **Metro was never a minute too cautious network-wide.** On a broad sample its p50 is unbiased (−0.3 to +0.3
  min) and p90 holds 91–95%. The scorecard's 100% and −0.9 come from three OD pairs, one of them the tracked trip
  with its short-wait platform, and from the walking spread the replay holds fixed. The headway fix takes
  ~10–35 s off a Friday-to-Sunday boarding. Its effect on the overall Metro row is small (bias +0.28 → +0.16)
  because most boardings were already on measured weekday bands.
- **Cercanías:** the +1.3 to +2.0 min late bias on the mean is gone and p90/p95 move to 90–91% / 93–94%. On test
  days the median now runs 1.1 min early (57% by p50). Rides gained less delay those days (+35 s per leg against
  +79 s in the train window), so the 14-day mean overshot. The figure is refitted every refresh and was not tuned
  to the test days.

## Rollback

Each change has its own switch. No data migration is needed: the measured snapshot and the calibration are
rebuilt from the logs.

- `madridsim.routing.measured.ADAPTIVE_MIN_DAYS = False`: bands need `MIN_DAYS` days again (Fri/Sat/Sun on
  published headways).
- `madridsim.routing.montecarlo.FIT_RIDE_MEAN = False`: rides centred on the plan again, with the spread
  measured around the plan.

`USE_HOP_TIMES` and `SPREAD_AROUND_HOP_TIMES` (the 28 Oct fix) are unchanged.

## Still open

- **Bus:** bus trips (only the wait is observed) arrive +4 to +9 min after p50, and only 66–69% are inside
  p90. The logged waits are 1.1–1.3 × the GTFS headway, against 0.6 in the model. Either buses run much less
  often than the GTFS says, or the EMT replay misses buses (stops polled every ~3 min). This needs its own look
  before any EMT calibration.
- **Night (from 22:00):** n = 25–35 per split; 76–89% inside p90, bias +3 min on the test days. Metro night waits
  are 0.75 × H against 0.53 in the model (+76 s per boarding).
- **Branches:** Metro rides on Line 12 and the outer sections of 7/9/10 run +11–18 s long, with a ride PIT sd of
  0.31–0.33 (spread too narrow there). Branch-section routes also stay on published headways (`measured.adjust`
  pools gaps by line).
- **Peak:** test-day p90 87% (n = 71), with peak Metro rides +17 s. A peak "part" for hop times (now day / late)
  is the natural next step, but it needs more than one week of evidence.

The scripts used are not in the repo. A harness plans and replays the sampled cases, keeping the full legs and
the as-of fits, and a second script re-simulates them under each variant (`harness.py`, `resim.py`, `waitdiag.py`
in the calibration worker's scratchpad, `.../scratchpad/calib/`).


## Follow-up 2026-11-12: bus and night diagnosis

**Bus: both causes are present.**

1. **The replay misses buses.** `Observed.load` classified EMT visits with the fixed 120 s rule, not each stop's
   own polling round (`bus_gaps.next_polls`, which the model's gap fit already uses). With stops polled every
   ~190 s, it misses ~30% of the buses: on 2026-11-05 it timed 13,631 arrivals, against 19,168 with polling
   rounds and 21,248 raw visits. The fix is `backtest.EMT_POLL_ROUNDS`. Re-replaying the bus cases with it
   brings the replayed wait from 1.1–1.3 × the GTFS headway down to 0.82–0.86 ×. **Turned ON 2026-11-12
   after the held-out check below.**
2. **Buses really run less often than the GTFS says.** I counted the buses listed within 10 min of a logged
   stop, hour by hour, against the rate the GTFS frequencies send (`ride_times.emt_service`,
   `_scheduled_buses`; the GTFS repeats each window under ~30 trip ids, so windows are not summed). The stops
   saw 77% of scheduled buses on Wednesday 2026-11-04 (weekday peaks 77–83%), 84% on Saturday 11-07 and 87% on
   Sunday 11-08. The detection-independent visit count gives 84 / 89 / 94%. Per line, it ranges from 0.71
   (31, 147) to 1.01 (10, 34). Even with the replay fixed, the model's bus wait (0.61 × H) is below what was
   replayed (0.82–0.86 × H).
3. **EMT rides run ~10% faster than the GTFS** between sampled stops: 0.902 of planned time in 2026-10-29..11-04
   and 0.903 in 11-05..11-10, on 12–15k samples.

Calibration (implemented 2026-11-12, see "Bus calibration" below): the share of the GTFS's buses that run, by line
and (day type, hour), and the EMT ride mean.

**Night:** see "Night Metro waits" below.

### EMT_POLL_ROUNDS validation (2026-11-12)

The same 1,200 sampled cases (seed 11) were re-replayed. Bus cases have the bus ride at its planned time, and the
figures are transit-only coverage ≤p50/80/90/95 and bias mean/median in minutes:

| Bus cases | OFF | ON |
|---|---|---|
| Train days (28 → 30 cases) | 21 / 39 / 68 / 75 %, +7.70 / +5.99 | 40 / 63 / 90 / 90 %, +3.02 / +2.17 |
| Test days (44 → 51 cases) | 34 / 52 / 68 / 77 %, +5.46 / +3.81 | 43 / 69 / 82 / 90 %, +3.09 / +0.65 |

ON also replays more bus cases: "no bus logged" goes from 14 to 5. Non-bus cases are untouched by construction,
since the switch only changes which EMT arrivals count. Re-replaying all 822 non-bus cases with it ON changed 1:
a Metro case near the end of the check's shorter data window, which became "no train logged". Bus trips are
still ~3 min late on the mean because buses run less often than the GTFS. The service-ratio calibration above
is the next step.

## Bus calibration (2026-11-12)

**What changed**

1. **`montecarlo.FIT_BUS_SERVICE`** (on). `from_db` counts the buses seen at the logged stops, hour by hour,
   against the buses the GTFS sends (`ride_times.emt_service`) and fits `Distributions.service` (`fit_service`).
   Each figure is the ratio of the sums, shrunk by scheduled buses (k = PRIOR_N):
   - mode ← 1;
   - mode × (day type, hour) ← mode;
   - line ← mode;
   - line × cell ← line × mode cell / mode.

   Ratios are kept in 0.3–1.5. `service_ratio` takes the line's cell. A line with no logged stop takes the mode's
   cell figure, so the 37 stops generalise to every stop. `simulate` waits for an EMT bus on
   `headway / service_ratio`.

   Fitted on the 14 days to 2026-11-10: 83% of buses ran overall. Weekdays ran at 81–89% through the day, 70% at
   23:00 and 48% at midnight. Per line it ranges from 0.48 (G) and 0.58 (S10) to 0.95 (34, E5); 170 lines in all.
2. **`"emt"` added to `montecarlo.RIDE_MEAN_MODES`.** The backtest can't check a whole bus ride (alighting stops
   aren't logged), so this was checked on the rides between logged stops. Fitted on 2026-10-22..11-04 (factor
   0.92 after shrinking by line) and scored on the held-out 2026-11-05..10 (12,082 rides):

   | | Under p10 | Under p50 | Under p90 | PIT sd | Mean error | Mean absolute error |
   |---|---|---|---|---|---|---|
   | Without the mean | 14.8% | 70.0% | 95.0% | 0.267 | −110 s | 184 s |
   | With the mean | 12.0% | 54.1% | 90.1% | 0.293 | −13 s | 128 s |

3. **`backtest.EMT_POLL_ROUNDS`** stays on (validated earlier the same day).

**Bus trips, before → after** (same 1,200 cases; bus cases replayed with `EMT_POLL_ROUNDS`; the bus ride at its
planned time on both sides, so the EMT ride mean is left out of this comparison; transit-only coverage
≤p50/80/90/95 and bias mean/median in minutes):

| Bus cases | Before | After (service ratio) |
|---|---|---|
| Train days (n = 30) | 40 / 57 / 87 / 90 %, +3.08 / +2.20 | 43 / 80 / 87 / 100 %, +1.07 / +1.77 |
| Held-out days (n = 51) | 43 / 69 / 82 / 88 %, +3.13 / +0.71 | 55 / 78 / 90 / 94 %, +1.62 / −0.61 |
| … off-peak (n = 37) | 51 / 76 / 86 / 95 %, +1.65 / −0.07 | 65 / 89 / 95 / 97 %, −0.13 / −1.46 |
| … peak (n = 9) | 11 / 44 / 67 / 67 %, +7.25 / +4.64 | 11 / 44 / 78 / 89 %, +6.55 / +4.65 |
| … night (n = 5) | 40 / 60 / 80 / 80 %, +6.68 / +1.45 | 60 / 60 / 80 / 80 %, +5.66 / −0.01 |

Metro and Cercanías trips are untouched: both changes act on EMT legs only.

**Still open for buses.** The weekday peak is still ~6.5 min late (n = 9): buses there are fewer than even the
cell's ratio says, or bunched beyond the fitted CV. The EMT estimates are read once per `from_db`
(`montecarlo._bus_reads`, the same queries and classification as `bus_gaps.stored_arrivals`) and shared by the gap,
ride and service fits. Measured on this machine against the server's logger (14 days to 2026-11-10):
- the API's startup calibration went from 57.6 to 44.5 s;
- its 10-minute refresh went from 50.2 to 39.3 s;
- a cold single run went from 58.1 to 47.7 s.

The fitted Distributions are identical for all 13 backtest cutoffs, and so are the held-out tables.

**Rollback:** `montecarlo.FIT_BUS_SERVICE = False` (no ratio); `"emt"` out of `montecarlo.RIDE_MEAN_MODES` (bus
rides centred on the GTFS again); `backtest.EMT_POLL_ROUNDS = False` (the old replay).

## Night Metro waits (2026-11-12)

**Check.** I drew a dedicated night sample: 600 cases departing 22:00–01:30 on the same days (seed 23), 362 of them
replayed, with 605 Metro boardings. Night bands are published windows of several hours (one runs from 22:00 to
past 01:30). On weekdays they mostly do take the logged headway, but as one mean for the whole window. Against
the trains the replay sees (± 30 min):

| Service hour | Boardings | Band H | Logged trains' mean gap | Actual wait | Model wait |
|---|---|---|---|---|---|
| 22 | 158 | 395 s | 407 s | 212 s | 213 s |
| 23 | 208 | 454 | 453 | 253 | 245 |
| 00 | 160 | 576 | 596 | 328 | 335 |
| 01+ | 79 | 665 | 721 | 412 | 366 |

The day sample's "+76 s" (25 trips) was mostly noise, but trains do thin out within the band after 01:00 (+8%). Over
the night sample, Metro waits ran +16 s (train) and +19 s (test) per boarding over the model.

**Change: `measured.SUB_BAND_S = 1800`.** `measured.adjust` cuts each band into half-hour pieces
(`_split_band`). Each piece takes its own logged mean gap where it has `MIN_GAPS` gaps from `days_needed` days,
read half the route's running time later, where its trains are mid-route. Otherwise it keeps the band's headway,
and adjacent equal pieces merge again. The planner sees ordinary bands; no planner or model change is needed.
`None` is the rollback switch.

**Night sample, before → after** (both re-planned; Metro-only trips; transit-only coverage ≤p50/80/90/95 and
bias mean/median in minutes):

| Night Metro | Before | After |
|---|---|---|
| Train days (n = 145) | 48 / 79 / 87 / 93 %, +0.74 / +0.36 | 51 / 83 / 90 / 95 %, +0.19 / −0.12 |
| Test days (n = 148) | 43 / 76 / 86 / 90 %, +0.84 / +0.99 | 48 / 82 / 90 / 97 %, +0.15 / +0.33 |
| Wait per boarding, test | +19 s | −8 s |

## Final state, 2026-11-12 evening

Main sample (1,200 cases, 06:00–23:30, re-planned with every change), held-out test days, transit-only
coverage ≤p50/80/90/95 and bias mean/median in minutes. "Before" is the state after the first report
(`ADAPTIVE_MIN_DAYS`, ride means for Metro and Cercanías, `EMT_POLL_ROUNDS` replay). "After" adds the bus service
ratio and half-hour sub-bands. The bus rows use the same plans on both sides, with the ride at its planned time.

| Group | Before | After |
|---|---|---|
| Metro (n ≈ 291–298) | 53 / 81 / 91 / 97 %, +0.13 / −0.19 | 52 / 82 / 92 / 97 %, +0.13 / −0.16 |
| With Cercanías (n ≈ 142) | 58 / 85 / 91 / 93 %, −0.18 / −1.13 | 57 / 85 / 91 / 93 %, −0.33 / −1.25 |
| Bus (n = 51) | 43 / 69 / 82 / 88 %, +3.13 / +0.71 | 55 / 78 / 90 / 94 %, +1.62 / −0.61 |
| Central (n ≈ 240) | 58 / 80 / 89 / 93 %, +0.05 / −0.44 | 56 / 81 / 90 / 94 %, +0.05 / −0.40 |
| MetroSur / branches (n = 123) | 47 / 82 / 94 / 99 %, +0.10 / +0.89 | 48 / 82 / 93 / 99 %, −0.02 / +0.55 |
| Peak (n ≈ 71–74) | 54 / 77 / 87 / 92 %, +0.14 / −0.41 | 54 / 78 / 88 / 92 %, +0.21 / −0.49 |
| Off-peak (n ≈ 337) | 55 / 85 / 93 / 97 %, −0.24 / −0.41 | 54 / 85 / 93 / 97 %, −0.28 / −0.40 |
| Night, main sample (n = 25) | 44 / 64 / 76 / 84 %, +3.29 / +0.73 | 46 / 69 / 85 / 85 %, +2.80 / +0.34 |
| Night, night sample, Metro (n = 148) | 43 / 76 / 86 / 90 %, +0.84 / +0.99 | 48 / 82 / 90 / 97 %, +0.15 / +0.33 |

Train days move the same way. Metro: 94% → 94% inside p90, bias −0.17 → −0.16. Bus: 87 → 87% inside p90, bias
+3.08 → +1.07. Night, night sample: Metro 87 → 90%.

**Rollback switches**

| Switch | On | Off |
|---|---|---|
| `routing.measured.ADAPTIVE_MIN_DAYS` | True | False |
| `routing.measured.SUB_BAND_S` | 1800 | None |
| `routing.montecarlo.FIT_RIDE_MEAN` | True (`RIDE_MEAN_MODES` = metro, cercanias, emt) | False, or drop a mode from `RIDE_MEAN_MODES` |
| `routing.montecarlo.FIT_BUS_SERVICE` | True | False |
| `analysis.backtest.EMT_POLL_ROUNDS` | True | False |

The section-break hop fix (2026-11-12) has no switch. It corrects which board's trains are which, and
`measured.HOP_MAX_OFF_S = 0` undoes only the allowance for slow hops into a break.

## Section breaks in the measured hop times (2026-11-12)

The board-matching worker found that `ride_times.metro_route_times` put a section break's board on the route its
label names. At a break (Puerta de Arganda 9A/9B, Estadio Metropolitano 7a/7b, Tres Olivos 10A/10B) each platform
serves one section. A board labelled with a direction counts down to the trains that will leave that way, and
those trains arrive on the other direction's track and turn back. So the hops into a break were timed on the
wrong trains.

**Fix (`ride_times.metro_route_times`, `follow_trains`).** A break board's arrivals now serve two purposes:
- They are the departing trains of the route its label names (index i). The hops out of the break are timed on
  these, as before: arrival to arrival, including the turnback, which is how the replay times a ride from there.
- They are also the arriving trains of the other direction's route (`(INTO, j)`, via `trains._arriving_at_break`).

`follow_trains(times, hops, breaks)` times the hop into a break on the arriving trains and ends the chain there,
because trains change. `hop_times` and `metro_rides` pass the route's `section_breaks`.

In `measured.hop_times`, a hop into a break may run more than twice its timetable when it is within
`HOP_MAX_OFF_S` (120 s) of it. Trains approach the platform they turn back from slowly, so Montecarmelo → Tres
Olivos (63 s timetabled, ~135 s logged) is measured instead of dropped. The rule applies to hops into a break
only.

**Held-out check of the hops themselves.** Hops fitted on 2026-10-22..11-04 were compared with the trains
followed on the corrected boards on 2026-11-05..10. The planned error is the planned hop minus the held-out one;
the timetable is used where nothing was measured.

| Hop into the break | Timetable | Before: fitted | Before: planned error | After: fitted | After: planned error | Held-out |
|---|---|---|---|---|---|---|
| Montecarmelo → Tres Olivos | 63 s | 66 s | −67 s | 135 s | +3 s | 132 s |
| Fuencarral → Tres Olivos | 80 | 76 | −64 | 134 | −6 | 140 |
| San Cipriano → Puerta de Arganda | 88 | none | −56 | 146 | +2 | 144 |
| Rivas Urbanizaciones → Puerta de Arganda | 384 | none | +32 | 362 | +10 | 352 |
| Barrio del Puerto → Estadio Metropolitano | 317 | 314 | +98 | 214 | −2 | 216 |
| Las Musas → Estadio Metropolitano | 123 | 114 | −27 | 141 | +1 | 140 |

The hops out of the breaks are unchanged:
- Puerta de Arganda → San Cipriano 160 s (held-out 163);
- Estadio Metropolitano → Las Musas 180 s (179);
- Estadio Metropolitano → Barrio del Puerto 274 s (264);
- Tres Olivos → Fuencarral / Montecarmelo, and Puerta de Arganda → Rivas Urbanizaciones: not timed, timetable as
  before.

No other hop on the network changed.

**The replay still uses the old mapping at the breaks.** `backtest.Observed.load` places break boards by their
label, so a replayed ride that ends at a break is tracked into it on the departing trains' board. Its "actual"
arrival there is unreliable, both before and after this fix. The patch would put each break board's arrivals on
the arriving route as well (the same `_arriving_at_break` call) and track a ride into a break on those. It is
not made here, to keep to the agreed files.

**Trip-level held-out check.** I re-planned and re-replayed the same 1,200 cases with refitted hops (common
cases; bus service ratio on, bus rides at plan). Figures are transit-only coverage ≤p50/80/90/95 and bias
mean/median in minutes:

| Test days | Before | After |
|---|---|---|
| Metro (n ≈ 300) | 52 / 82 / 92 / 97 %, +0.15 / −0.16 | 52 / 82 / 91 / 96 %, +0.07 / −0.21 |
| With Cercanías (n ≈ 141) | 58 / 86 / 92 / 93 %, −0.44 / −1.30 | 56 / 85 / 91 / 92 %, −0.19 / −1.25 |
| Central (n = 248) | 56 / 81 / 90 / 94 %, +0.07 / −0.39 | 56 / 81 / 89 / 93 %, +0.11 / −0.35 |
| MetroSur / branches (n ≈ 121) | 48 / 83 / 93 / 99 %, −0.15 / +0.41 | 48 / 83 / 93 / 98 %, −0.36 / +0.14 |
| Peak (n = 74) | 54 / 78 / 88 / 92 %, +0.21 / −0.49 | 53 / 78 / 88 / 92 %, +0.25 / −0.19 |
| Off-peak (n = 342) | 54 / 85 / 93 / 97 %, −0.33 / −0.41 | 54 / 85 / 92 / 96 %, −0.31 / −0.36 |
| Night (n = 26) | 46 / 69 / 85 / 85 %, +2.80 / +0.34 | 46 / 69 / 85 / 85 %, +2.88 / +0.34 |
| Boarding or alighting at a break (n ≈ 64) | 55 / 83 / 94 / 98 %, −0.52 / −0.93 | 56 / 86 / 94 / 97 %, −1.07 / −0.64 |

Train days: Metro 94 / 98 % and −0.16 both before and after; at a break (n = 32), within p90 went from 88% to 91%.
The changes are within one or two cases per group, so nothing got worse. The break group's trip-level figures
carry the replay's mapping problem described above.

### Live path check (2026-11-12 evening)

The spot checks that still showed timetable hops into the breaks were served at 21:05:13–21:05:28 by web process
571157. That process was started at 21:03:47 and planned on the snapshot file the pre-deploy code had built.
The new code rebuilt the file at 21:07:25, in process 571343, started at 21:05:50.

Run locally with the server's own files from 21:07 (`measured_headways.json`, `model_v11_2026-11-13.pkl`) and the
deployed code (identical hashes), `planner.plan` on Fri 13 Nov 11:00 gives:
- San Cipriano → Puerta de Arganda: 145 s;
- Barrio del Puerto → Estadio Metropolitano: 215 s.

Built from scratch the way the server does it, the result is the same. The setup:
- `MADRIDSIM_DATA` pointed at the 2026-11-11 23:39 server copy of the logger;
- the clock set to that copy's end;
- `measured.current()` → `_refresh()` → `planner.plan` → `measured.adjust`.

The hops came out at:
- San Cipriano → Puerta de Arganda: 146 s, in a plan from San Cipriano to Rivas Urbanizaciones;
- Barrio del Puerto → Estadio Metropolitano: 215 s;
- Montecarmelo → Tres Olivos: 134 s in the snapshot;
- Fuencarral → Tres Olivos: inside Begoña → Tres Olivos (277 s).

The backtest builds its snapshots with `fit_as_of`, which uses the same `hop_times` and `gap_sums` as
`_refresh`. They differ only by a train at the window's edge: 31 of the network's hops differ by one train in the
"late" count. So the held-out tables above went through the same path as live plans.

**Fix: `measured.SNAPSHOT_VERSION`** (2: hops into breaks on the arriving trains). A snapshot carries the version
of the measurement that built it, and `current()` rebuilds one with an older or missing version at once. Before,
a deploy could keep planning on the old figures for up to `REFRESH_S` (3 h) when the file on disk was younger
than that. While it rebuilds (~1 min), the old figures still serve. Bump the version whenever the gap or hop
measurement changes.
