# iOS app

A Capacitor shell around the web app. It loads the page the server already serves, so a deploy
(`scripts/server/deploy.sh`) updates the app without rebuilding it. Inside the app the web code runs in
**app mode** (`web/src/phone/`): no top bar, replay, Data health or Reliability tabs; a home sheet with
"Where to?", Home/Work and departures near you; haptics; native location. `?app` turns it on in a browser.

| Command (in `ios-app/`) | Points the app at |
|---|---|
| `npm run sync` | the Oracle server over Tailscale (for your phone) |
| `npm run sync:sim` | `localhost:8000`, the SSH tunnel to the server (simulator) |
| `npm run sync:dev` | `localhost:5173`, the Vite dev server, with live reload (simulator) |

Then build and run from Xcode (`npm run open`), or for the simulator:

```bash
cd ios/App && xcodebuild -project App.xcodeproj -scheme App -sdk iphonesimulator -derivedDataPath build CODE_SIGNING_ALLOWED=NO build
```

On a phone, Tailscale must be on (the app shows "Can't reach the server" otherwise). Installing it on a phone
needs a signing team in Xcode: a free Apple ID works, but the app stops opening after 7 days until it's
reinstalled.

Plugins: `@capacitor/haptics`, `@capacitor/geolocation` (the web view's own geolocation would ask for
permission a second time). The Live Activity plan is in `docs/ios-live-activity-plan.md`.
