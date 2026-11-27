# Madrid Metro — native iOS app

SwiftUI + MapKit, iOS 26, no third-party packages. It talks to the Oracle server's API: over Tailscale on a
phone, through the SSH tunnel on `localhost:8000` in the simulator (`API.swift`). The plan and the build phases
are in `docs/ios-native-plan.md`; all six phases are built (map + home, planning, stations and line diagrams, trip mode with the Live Activity,
commutes / reach map / settings / Spanish, the intro).

| Folder | What's there |
|---|---|
| `API/` | the API client, a small disk cache, the JSON models |
| `Model/` | `AppModel` (polling, boards, location, Home/Work), `TrainSim` (live train movement, a port of the web's `trainLayer.js`) |
| `Map/` | the `MKMapView`: muted Apple Maps, lines, stations, trains |
| `Model/TripSession.swift`, `TripAlerts.swift` | trip mode: steps, live re-timing, missed trains, the Live Activity, the chime notifications |
| `Shared/` | the Live Activity's attributes and the string catalog (English + Spanish), in both the app and the widget |
| `TripWidget/` | the Live Activity on the lock screen and in the Dynamic Island, and the "Station departures" home-screen widget |
| `Intro/` | the intro (opener + the 3D rush), `train.usdz` and the rendered soundtrack |
| `MadridMetroTests/` | logic tests (Swift Testing) with a saved plan as fixture |
| `tools/` | how the generated files are made: `make_chimes.py` (trip sounds), `make_intro_sound.py`, `glb_to_obj.py` + `convert_train.swift` (the train), `make_icon.swift`, `make_strings.py` (Spanish) |
| `Sheet/`, `UI/` | the sheet's pages (home, search, place, station, directions, route detail, options, settings) and shared pieces; `RouteText.swift` ports the web's route wording |

Testing at night (debug builds only): `-planDepart <unix time>` / `-planArrive <unix time>` plan daytime trips;
`-replayAt <unix time>` shows the platform displays and trains as they were then (`/api/boards`, `/api/trains?at=`).
`-apiBase http://localhost:8011` points the simulator at another (local) server; `-planFrom "lat,lon,Name"
-planTo "lat,lon,Name"` plans a trip at launch and `-planDetail <n>` opens option n (add `-introMode off`).

The project uses Xcode's synchronized folders, so new files under `MadridMetro/` are picked up without editing
the project. Signing: "James Li (Personal Team)", bundle id `dev.jamesli.madridmetro`.

Tests: `xcodebuild test -project MadridMetro.xcodeproj -scheme MadridMetro -destination 'platform=iOS Simulator,name=iPhone 17 Pro' -derivedDataPath build CODE_SIGNING_ALLOWED=NO`

Trip mode keeps location on in the background (the blue pill) so the app stays running to follow the live displays
and update the Live Activity with the phone locked; the trip ends on its own a minute after arrival.

Simulator:

```bash
xcodebuild -project MadridMetro.xcodeproj -scheme MadridMetro -sdk iphonesimulator -derivedDataPath build CODE_SIGN_IDENTITY=- CODE_SIGN_STYLE=Manual DEVELOPMENT_TEAM= build
```

Sign it locally like this (not `CODE_SIGNING_ALLOWED=NO`): unsigned, the home-screen widget can't reach the system's
App Intents service and stays a grey placeholder.

Phone (plugged in, unlocked; a free account's install lasts 7 days):

```bash
xcodebuild -project MadridMetro.xcodeproj -scheme MadridMetro -destination 'id=00008150-000948AA3438401C' -derivedDataPath build -allowProvisioningUpdates build
xcrun devicectl device install app --device E854D9BC-9DB5-57A6-89A5-88F6BDDFE7F1 build/Build/Products/Debug-iphoneos/MadridMetro.app
```
