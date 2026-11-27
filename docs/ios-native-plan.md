# Native iOS app (SwiftUI) — plan

**Status (2026-10-28 morning): all six phases are built and installed on the phone** (`ios-native/`, see its README).
Beyond the plan: favourite stations, recent places, train callouts, Siri/Shortcuts ("Directions home"), an app
icon, Spanish, dark mode, and 14 logic tests.

Replaces the Capacitor shell (`ios-app/`), whose web view made pinch-zoom lag and snap and let the whole page
zoom. The website (`web/`) is unchanged. All planning, search and live data already come from the Oracle server's
API, so the app is a new native client of the same server, reached over Tailscale.

## Decisions (the user's answers, 2026-10-28)

| Topic | Choice |
|---|---|
| Approach | Native SwiftUI + Apple Maps, same server API |
| Design | iOS 26 Liquid Glass; muted Apple Maps with Metro lines drawn on top (lines come from `/api/network`'s geometry, so the conversion is straightforward) |
| Layout | Always the map, with one glass sheet that changes: home → route → trip → station → line. Settings and commutes sit behind a button on the map |
| Scope of v1 | Everything app mode has now, plus the web's trip extras: alerts + backup plan, carriage hint + route prefs, when-to-leave chart + spread, commutes + reach map |
| Trips | Go button → step cards (walk, board, ride, change), Live Activity on the lock screen / Dynamic Island, sounds for leave now / train arriving / your stop is next, built from the intro's piano phrase |
| Apple account | Free for now: no server push, so the Live Activity updates from the plan and whenever the app runs; reinstall from Xcode every 7 days |
| Intro | Ported natively (network opener + the 3D Serie 8000 rush + piano). Full on first launch, short afterwards, setting to turn it off |
| Offline | Network, stations, saved places and the last plan are cached on the phone. An active trip keeps running on timetable estimates, marked as not live. New trips still need the server, because planning runs there |
| Language | Follows the phone (English/Spanish), strings ported from `web/src/i18n` |

## Architecture

- **Project:** `ios-native/`, SwiftUI, iOS 26, Swift 6, no third-party packages. App target + Widget Extension
  (Live Activity). It gets a separate bundle id so it can sit beside the Capacitor app until it replaces it.
- **API client:** `async`/`await` `URLSession`, `Codable` models for the endpoints it uses:
  `network`, `live`, `boards`, `trains`, `plan`, `places`, `evaluate`, `alerts`, `exits`, `routing/line(s)`,
  `headways`, `commute` (+`track`), `reach`. Base URL = the Tailscale address; a debug setting points it at
  `localhost:8000` for the simulator.
- **Map:** MapKit, `.standard(emphasis: .muted)` with points of interest off. Lines as polylines in their colours,
  stations shown by zoom level, trains as moving markers dead-reckoned between 30 s refreshes (the same model
  as the web's `liveCanvas.js`). If SwiftUI `Map` struggles with ~200 moving trains, the map drops to `MKMapView`.
- **Sheet:** native detents (peek / half / full) with the map staying interactive behind it.
- **Haptics:** `sensoryFeedback`. **Sounds:** short `.caf` files cut from the intro's piano phrase, played by local
  notifications so they work with the phone locked and follow the ringer switch.

## Build order — each phase goes onto your phone before the next starts

1. **Map + home:** the project, API client, map with lines, stations, live trains and your location, and the home
   sheet (Where to?, Home/Work, nearby live departures). This is where the zooming and feel are checked first.
2. **Planning:** place search, route results with the live next train, alerts, backup plan, carriage hint, route
   prefs, when-to-leave chart and spread.
3. **Station and line views:** platform boards and exits, line diagrams with trains on them.
4. **Trip mode:** Go, step cards, Live Activity, notifications with the piano sounds, missed-train rollover.
5. **The rest:** commutes, reach map, settings, offline cache, Spanish.
6. **Intro:** network opener and the 3D train (the glTF model converted to USDZ), piano sound.

## Limits that come from the free account

- Live Activity countdowns tick on their own, but a late train only shows up once the app runs again (the paid
  account would let the Oracle server push updates; see `docs/ios-live-activity-plan.md`).
- The app must be reinstalled from Xcode every 7 days. A free account allows 3 sideloaded apps per phone.

## 2026-11-11: the planner's sections, directions and loops

The app now reads the 2026-11-11 `/api/plan` fields: ride legs carry `direction` (what the platform signs say,
e.g. "Arganda del Rey" for a train to Puerta de Arganda) and, on Lines 6 and 12, `circular` with the headsign
"Andén 1"/"Andén 2". The route detail shows "Signed … on the platform" / "Displays say …"; trip mode matches the
displays by `direction ?? headsign`, and on the loops by platform (falling back to the label when a display has
no platform). Lines 7, 9 and 10 are two rides where trains change (Estadio Metropolitano, Puerta de Arganda, Tres
Olivos): that change reads "Change trains here" (route detail, trip step, Live Activity), and a street walk
between two stops now reads "Walk to …" instead of "Change lines". Section stop ids (`M:PUERTA DE ARGANDA|9B`)
keep their station (`Leg.stationKey`). `Carriage.label` is decoded; the app still words the advice itself.
Debug-only launch args for checking this: `-apiBase http://localhost:8011` (a local backend) and
`-planFrom "lat,lon,Name" -planTo "lat,lon,Name" [-planDetail n]`. Tests: 28 (fixture `plan_sections.json`).
The phone needs the Oracle server deployed with the new planner before any of this shows there.

## 2026-11-12: displays where trains change, and "No connection at this time"

**Displays at the section breaks.** Checked on the logged boards (2026-10-22..26 locally, 2026-11-04..11 in the
Oracle backup) by following each arrival to the next station: at Puerta de Arganda the display labelled "Arganda
del Rey" (platform 1) counts down to the 9B trains (Rivas Urbanizaciones → it 364 s median, 384 s scheduled; 9B
frequency), and "Paco de Lucía" (platform 2) to the trunk trains, which end there and leave again from the same
platform (San Cipriano → it 140 s). Likewise Estadio Metropolitano ("Pitis" = 7a, "Hospital del Henares" = 7b) and
Tres Olivos ("Hospital Infanta Sofía" = 10B, "Puerta del Sur" = 10A). So matching a ride by `direction ?? headsign`
is right there: a 9B ride from Puerta de Arganda (`M:PUERTA DE ARGANDA|9B`, signed "Arganda del Rey") takes
platform 1, a trunk ride back towards Paco de Lucía takes platform 2, and the trunk trains that end there never
show on the "Arganda del Rey" display. Tests pin both (`SectionBreakTests`), as the backend's do.
What was wrong was the map: `/api/trains` drew a break display's trains on the hop into the station along the
display's own direction, the other section's track (a 9B train approaching from Rivas drawn between San Cipriano
and Puerta de Arganda, and the reverse). Fixed in `trains.estimate_trains` (`_arriving_at_break`); the app's
`TrainSim` (and the web's trainLayer.js) now end a lost-from-view train's run at a section break as at a terminus,
instead of dead-reckoning it on into the other section.

**No connection at this time.** `PlanResponse.noService` decodes `/api/plan`'s `no_service` (docs/features_2026-11.md
section 7: `last` / `next` {leave, arrive, summary, lines[]}, `reach` {name, arrive, rides[], left_m, ...}, `text`).
When there are no options, `NoServiceCard` replaces "No journey found" (over the options when only a walk was found):
the last departure that still got there, the next one, how far you can get tonight, and "Plan for <next.leave>",
which sets "Depart at" to that time and plans again. The app words the card itself (English and Spanish, the web's
texts); the server's `text` is decoded but not shown. Fixture `plan_no_service.json`: Sol → Getafe leaving Sat 14 Nov
2026 02:30, from the local backend code (2026-11-12). Tests: 40.
