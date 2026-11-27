# MadridMetroSim

Reliability-aware public transit routing for Madrid. The goal is to find the best route between any two
places, ranked by **how likely it is to get you there on time**, not just by the timetable's expected time.
Madrid's Metro isn't fully automated, transfer walking times aren't published, and the timetables are
headway-based, so the plan is to measure real variability and run Monte Carlo simulations over it.

**Live demo:** https://jahoi12345.github.io/MadridMetroSim/ is a static build that replays one recorded service day
(trains on the map, the intro animation, station models, and a few pre-computed example journeys with their
reliability results). The full planner needs the Python server below; the demo has no backend.

This repository is at **Phase 0–1**: live data logging, a network model, and a web frontend for watching both.

## Quick start

```bash
uv sync
uv run madridsim download        # CRTM GTFS feeds (~110 MB), network layers, OSM walking network
uv run madridsim log             # start the loggers (Ctrl-C to stop)
npm --prefix web ci && npm --prefix web run build   # build the web app (Node 20+)
uv run madridsim serve           # web app at http://127.0.0.1:8000
```

The server serves the React build in `web/dist/` once it exists, otherwise the original plain-JS
`frontend/` (or set `MADRIDSIM_FRONTEND=frontend` to force that one). While working on the web app,
`npm --prefix web run dev` gives a live-reloading copy at http://localhost:5173/static/ that uses the
running server's API.

To keep the logger running unattended on macOS (it restarts on crash and at login):

```bash
scripts/install_logger_service.sh
```

The logger only collects while the machine is awake and online. For weeks of continuous data,
an always-on machine (a home server, Raspberry Pi or small VPS) is better than a laptop.

### Running on a server (e.g. Oracle Cloud Always Free)

On an Ubuntu VM you can SSH into, from this Mac:

```bash
scripts/server/deploy.sh ubuntu@<public-ip>      # copy code, install, start logger + web UI services
ssh -N -L 8080:127.0.0.1:8000 ubuntu@<public-ip> # then open http://localhost:8080
scripts/server/pull_data.sh ubuntu@<public-ip>   # copy logged data to data/server/ (also a backup)
scripts/server/install_pull_service.sh ubuntu@<public-ip>  # every minute, copy the server's EMT data into this Mac's database
```

With the Mac's own logger polling only Metro and Cercanías (`SOURCES=metro,renfe scripts/install_logger_service.sh`),
the pull service (`madridsim pull-emt`) keeps the Mac's bus map and Data health tab live from the server's EMT log.

Re-run `deploy.sh` after code changes; the server's `data/` is never touched. On the server,
`journalctl -u madridsim-logger -f` shows the logger's output. The web UI listens on localhost
only, so it's reached through the SSH tunnel rather than the public internet.

## Data sources

| Source | What | Access |
|---|---|---|
| CRTM GTFS (Metro, EMT, Cercanías, Metro Ligero, interurban, urban buses) | Timetables. Metro and EMT are headway-based (`frequencies.txt`) | Open data, downloaded by `madridsim download` |
| CRTM network layers (`M4_Red`, `M10_Red`) | Stations, platforms with depth level, entrances, track segments | Open data. Used for all geometry |
| Metro de Madrid platform displays (`teleindicadores`) | Minutes to next and following train for every platform, whole network per call | Unofficial endpoint, polled every 30 s |
| Renfe GTFS-RT | Cercanías trip updates and vehicle positions | Public, polled every 30 s |
| EMT MobilityLabs | Bus arrival estimates per stop | Free account. Set `EMT_*` in `.env` (see `.env.example`) |
| Ayuntamiento de Madrid, Calendario laboral ([datos.madrid.es](https://datos.madrid.es/), dataset 300082-0) | Public holidays (national, Comunidad, Madrid city), 2013–2027, in `src/madridsim/calendar_data/holidays.json`; they count as Sundays | CC BY 4.0, © Ayuntamiento de Madrid. Refresh yearly: `madridsim refresh-holidays` |
| BOCM school-calendar order (Comunidad de Madrid) | School holidays, `calendar_data/school_holidays.json` (2026-27: Orden 2034/2026) | Copied by hand from the BOCM each year |
| [Open-Meteo](https://open-meteo.com/) forecast + archive APIs | Hourly temperature, precipitation, rain, weather code, wind for 3 points (`weather_hourly`) | No key, free for non-commercial use. **Weather data by [Open-Meteo.com](https://open-meteo.com/), CC BY 4.0.** Polled hourly; `madridsim weather-backfill --start YYYY-MM-DD` |
| fixturedownload.com (LaLiga, Champions League), Movistar Arena listing, IFEMA calendar | Football at Madrid-area stadiums, arena events, trade fairs (`events`) | Public pages, fetched about once a day each. fixturedownload states no licence |

**Known data issues**

- The CRTM **Metro GTFS expired on 27 May 2026 and has no Line 3**. Stations and geometry come from the
  CRTM layers instead. Scheduled headways from GTFS are only a rough baseline, and Line 3 has none.
- Displays keep their last value after the last train, usually `0`, until the board drops out of the
  feed about 10 minutes later. Predictions are therefore treated as absolute times (issue time + minutes).
  One more than 2 minutes past its predicted arrival is **expired**: it's shown as "no live prediction" and
  never counts towards a departure. Not yet checked against daytime data: whether a train standing at a
  terminus with `0` for over 2 minutes keeps getting fresh issue times. If it doesn't, those departures are missed.
- The displays show whole minutes, so departures are inferred to within about ±15 s at 30 s polling.
  Gaps under about 3 minutes can be missed, because the countdown has to jump by at least 2.
- **A blank `proximo` still has a train.** At any poll about 40% of boards (30–47%) show nothing in
  `proximo` and the nearest train in `siguiente`; both are filled on only 0.3% of rows. It is the same
  train: when such a board next shows a `proximo`, its predicted arrival (issue time + minutes) is within a
  minute of the `siguiente` one 84% of the time (07:00–10:45 on 2026-10-22). Train positions and arrival
  detection therefore take the nearest train from `proximo`, or from `siguiente` when `proximo` is blank
  (`analysis.headways.nearest_min`). Ignoring those boards hid a different 40% of the network on every
  poll, which made trains appear and disappear on the map.

## How train gaps are measured

Gaps are timed by **arrival**. When a train arrives, the platform display switches to `0`, then usually
holds that `0` without refreshing until it predicts the next train. So the departure isn't observable,
but the arrival is.

- **Arrival:** a display showing a countdown of 1 minute or more (in `proximo`, or in `siguiente` while
  `proximo` is blank) switches to a fresh `0` (issued no more than 2 minutes before the poll that sees it).
  The arrival time is that `0`'s own issue time, to the second.
- **Gap:** the time between consecutive arrivals at the same platform. Any hole in the logging (more than
  120 s between successful polls) breaks the chain, so gaps are never measured across missing data.
- **Merged gaps:** arrivals catch about two-thirds of trains (reading `siguiente` found 7.6% more arrivals,
  1,540 in 07:00–10:45 on 2026-10-22, and shortened Line 1's median gap from 255 s to 234 s; rows logged
  before that change keep the old rule until `madridsim rebuild-arrivals`). A missed one merges two gaps
  into one. If the previous or next station logged an arrival that, shifted by the official travel time
  between them, falls inside the gap, the gap is flagged and left out of statistics (the Train gaps tab
  and the Monte Carlo).

The logger writes arrivals as it polls to `metro_arrivals`; `madridsim rebuild-arrivals` recomputes them from
the stored board history. An earlier version timed departures (a countdown jumping back up). It caught only
2–5% of trains and inflated gaps. Its table, `metro_departures`, is kept as history and no longer written.
The 06:00–10:00 audit behind the switch: `madridsim audit-expiry --start 06:00 --end 10:00`.

## Layout

```
src/madridsim/
  config.py              paths, URLs, intervals (.env overrides)
  cli.py                 madridsim {download, log, serve, headways, rebuild-arrivals, audit-expiry, calibrate, validate-router, check-waits, emt-pick-stops}
  gtfs/download.py       CRTM GTFS + ArcGIS layer download
  gtfs/network.py        stations, line geometry, scheduled headways, name matching
  gtfs/emt_sample.py     greedy set cover: which EMT stops to poll (emt-pick-stops)
  gtfs/emt_schedule.py   scheduled gap of an EMT line and direction at a time (frequencies.txt)
  logger/store.py        SQLite schema (WAL) + raw response archive
  logger/{metro,renfe,emt}.py   one poller per source
  logger/run.py          asyncio loop, per-source interval and backoff
  logger/{weather,events}.py   Open-Meteo hourly weather; daily football/arena/IFEMA events
  holidays.py, calendar_data/   public + school holiday calendars (shipped JSON) behind config.HOLIDAYS
  analysis/headways.py   departure inference and headway statistics
  analysis/bus_gaps.py   bus arrivals and gaps from the logged EMT estimates
  analysis/lateness.py   Cercanías lateness by line from the logged Renfe trip updates
  api/server.py          FastAPI: /api/network, /api/live, /api/status, /api/headways, /api/reliability/{buses,cercanias}
  api/reliability.py     the payloads behind /api/reliability/*
web/                     the web app (React + Vite): map, trains, Route / Station / Logger / Train gaps panels
frontend/                the original plain-JS version, kept until the React app is verified
data/                    (git-ignored) gtfs/, layers/, raw/, logger.sqlite
```

Raw responses are archived gzip-compressed in `data/raw/` (about 15 KB per Metro poll, roughly 40 MB/day),
so parsers can be re-run later. Metro board rows are stored only when a board's values change.

## Door-to-door journeys (Route tab)

Pick a start and destination: search a station or address, or press ⌖ and click the map. Choose
"Leave now", "Depart at" or "Arrive by". The planner (`src/madridsim/routing/`) works like this:

1. **Walk to nearby stops** on the OpenStreetMap footpath network (Madrid municipality; crow-fly × 1.3
   outside it). Metro stations are reached through their actual exits, plus a street-to-platform time.
   Walks keep to pavements (`routing/walk.py`): a carriageway with a footpath alongside costs 3× its length,
   road tunnels, slip roads and roads tagged with no pavement are never walked, and a point joins a footpath
   rather than the carriageway when one is within 15 m of it.
2. **RAPTOR** over Metro, Metro Ligero, EMT buses and Cercanías finds the fastest journey for each number of
   vehicles. Further searches exclude the corridors already used, so the alternatives really differ.
   - Metro and EMT run "every N minutes": planned with the expected wait (half the gap between vehicles).
     Metro running times come from the calibrated train model. Headways are the published ones, except where
     the logs hold enough gaps (`routing/measured.py`: at least 100 gaps, from 3 days of that day type; 1 day
     for Line 3, which has no published headways) and the mean logged gap replaces them. The logs show trains
     running closer together than published (`madridsim check-waits`).
   - Metro Ligero and Cercanías use their exact timetables.
   - "Leave now" (no deadline, departing within 5 minutes of now) takes the first boarding's wait from live
     data (`routing/live.py`): the train on the Metro platform display, or the EMT bus estimate (at the logged
     stops), as long as the reading is fresh (Metro polled at most 90 s ago, EMT 300 s). Reaching the platform
     after it has gone means the next listed vehicle, or one headway later. Countdowns are whole minutes, so the
     Monte Carlo keeps about ±1 min on that wait. The leg is marked `live: true`; later rides keep expected waits.
3. **Monte Carlo** (`routing/montecarlo.py`): each option is simulated 1,000 times, sampling walking speed,
   waits (irregular gaps mean longer waits than half the headway), ride times, train delays and missed
   connections, entry and interchange times. Options are ranked by reliability: chance of arriving on time
   for "Arrive by", otherwise the 90th-percentile time. Metro irregularity comes from the logged departures,
   and Cercanías lateness from the delays Renfe reports (`analysis/delays.py`), once there's enough data;
   everything else uses documented default assumptions for now.

Station entry and line-change times (`routing/transfers.py`) come from the stations' walking graphs where
they exist, else from CRTM station geometry, else flat defaults; see [docs/transfer_times.md](docs/transfer_times.md).

## Trains on the map

Metro de Madrid doesn't publish train positions, so they're estimated from the platform countdowns
(`src/madridsim/trains.py`). A display at station *i* shows the closest train upstream of it; if its
countdown fits within the segment before *i*, that train is placed on that segment. Segment running
times are calibrated from the countdowns themselves. CRTM's per-line average speed includes stops and
layovers, so it overstates station-to-station times by about 30%. Expect roughly ±30–60 s of error.

- **Map:** train markers glide between estimates. Hover for direction and next station. "Trains" toggles them.
- **Time bar:** **Live**, or pick a service day and drag or play (1× to 300×) through the raw archive.
  Logged stretches are shaded; gaps show "no data".
- **Line diagram:** click a line in the map legend. Straight lines show one direction above and one below.
  Lines 7, 9 and 10 mark where you change trains. Lines 6, 12 and Metro Ligero 4 are drawn as rings.
  Line 6 and Metro Ligero 2–4 aren't in Metro's live feed, so no trains appear on them.

Re-run calibration once a few days of daytime data have been logged:

```bash
uv run madridsim calibrate               # station-to-station times -> data/run_times.json
```

## Commands

```bash
uv run madridsim headways --hours 24     # per-line gap summary in the terminal
uv run madridsim emt-pick-stops          # EMT stops covering the most bus line directions in a request budget -> EMT_STOPS, EMT_INTERVAL
uv run madridsim audit-expiry --start 06:00  # how displays behave around "0" (raw archive)
uv run madridsim check-waits             # does the router's Metro wait model match the waits in the logs?
uv run pytest                            # tests
```

## Roadmap

1. **Logging** (this repo): collect at least 4 weeks.
2. **Network model**: merge all modes; OSM walking network; entrance-level access; transfer-time estimates from platform geometry and level.
3. **Planned-schedule router**: RAPTOR / McRAPTOR over a headway-expanded timetable.
4. **Calibration**: fit gap, delay and transfer-time distributions per line, station and hour.
5. **Monte Carlo evaluation**: rank candidate routes by P(arrive by deadline) or by 90th-percentile time.
6. **Ground truth**: compare real timed trips against this model, Google Maps and Citymapper.

## Credits

- Station 3D models for nine Madrid stations are by Albert Guillaumes, used with his permission.
- Timetables and network layers: Consorcio Regional de Transportes de Madrid (open data). Holidays: Ayuntamiento de Madrid (CC BY 4.0). Weather: Open-Meteo.com (CC BY 4.0).
