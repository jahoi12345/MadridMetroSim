# Live Activity and trip sounds for the iOS app (plan, not built)

## What it does

Once you start a trip, the lock screen and Dynamic Island follow it without opening the app:

| Phase | Lock screen / Dynamic Island | Sound + haptic |
|---|---|---|
| Before leaving | "Leave in 3 min · L2 from Sol" with a ticking countdown | **Leave now** chime at the leave time |
| Walking to the station | "Walk to Sol (exit Preciados) · train in 4 min" | — |
| On the platform | "L2 → Las Rosas · 2 min", live from the platform display | **Train arriving** at 1 min |
| Riding | "3 stops to Retiro · arrive ~15:38" | **Your stop is next** one stop before |
| Transfer | "Change to L4 at Goya · 3 min walk" | Same as boarding |
| Done | Ends a minute after arrival | — |

Sounds come only at those three moments (the user's choice), and follow the ringer switch.

## Pieces

1. **Starting a trip (web, app mode).** Add a **Start** button to the open route card. It keeps the chosen
   itinerary (legs, boarding platform, line and direction, planned times) as the active trip, and calls the
   native plugin below. Nothing changes on the website.
2. **The Live Activity (native, new Widget Extension target).** A SwiftUI `ActivityConfiguration` for
   lock-screen, compact and expanded Dynamic Island layouts:
   - `TripAttributes`: origin, destination, the line colours.
   - `ContentState`: phase, line, towards, station, `trainAt` (a Date), stops left, arrival estimate.
   - Countdowns use `Text(timerInterval:)`, so iOS ticks them by itself and the activity only needs an
     update when the *prediction* changes, not every second.
3. **A small local Capacitor plugin (`TripActivity`, Swift in the App target):** `start(attrs, state)`,
   `update(state)`, `end()`. It's registered from a `CAPBridgeViewController` subclass
   (`registerPluginInstance`), and the web code calls it through `window.Capacitor.Plugins`, like haptics.
4. **Sounds: local notifications.** When a trip starts, schedule notifications for leave now, train
   arriving and your stop is next, using short custom sounds bundled as `.caf` files. They play with the
   app in the background or the phone locked, buzz, and follow the ringer switch. Reschedule them on every
   update. This needs notification permission, which is asked the first time a trip starts.

## The hard part: updates while the phone is locked

iOS suspends the app in the background, so the web view can't poll `/api/live`. There are two ways to keep
the activity current:

- **A. Local only (works with a free Apple ID).** The activity and notifications are scheduled from the plan
  at start, and refreshed whenever the app is opened. Countdowns still tick. A train that's late or early
  isn't reflected until you open the app. Good enough for a first version.
- **B. ActivityKit push updates (needs the paid Apple Developer Program, $99/yr).** The app sends the
  activity's push token and the trip to the Oracle server (`POST /api/trips`). A small worker there watches
  `metro_latest` for the boarding platform (and EMT estimates for bus legs) and sends an APNs push when the
  prediction moves by 30 s or more, or the phase changes. The server needs the APNs `.p8` key; Tailscale
  isn't involved, because the server only connects out to Apple.

Recommendation: build A first, then B if the stale-while-locked gap matters in daily use.

## Knowing where you are in the trip

- **Walk to wait:** location within ~60 m of the chosen exit (when-in-use location is enough while the app
  is open; background needs "Always", so in A this is time-based).
- **Wait to ride:** the boarding platform's display goes to 0 (the same arrival detection the logger uses),
  or the planned departure passes.
- **Ride progress:** there's no GPS underground, so stops are counted against time: the network model's
  inter-station times, corrected by live arrivals at the next stations when B is running. "Your stop is
  next" fires at the estimated arrival minus one inter-station time.
- **Missed the train:** if the phase is still "wait" 90 s after `trainAt`, roll over to the next train
  (headway, or the display's *siguiente*).

## Questions for you

- Paid Apple Developer account: yes or no (decides whether B is possible and whether the app has to be
  reinstalled every 7 days)?
- Start trips manually (the Start button) or offer automatically when you leave with a planned route open?
- Sounds: built from the intro's piano chime family, or neutral system-like tones?
