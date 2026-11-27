import ActivityKit
import CoreLocation
import Foundation
import Observation

/// A trip in progress: the chosen option as steps (walk, wait, ride, change), kept in time with the live
/// platform displays, and mirrored on the lock screen (Live Activity) and in timed notifications.
///
/// Where you are in the trip comes from the clock: there's no GPS underground, so each step lasts its
/// (live-adjusted) planned time. The next Metro ride is re-timed from its boarding platform's display; if that
/// train goes without you ("Missed it", or you're still far from the station when it leaves) the trip rolls on to
/// the train after it.
@Observable
final class TripSession {
    struct Step: Identifiable {
        enum Kind: String { case walk, wait, ride, change }
        let id: Int
        let kind: Kind
        let leg: Leg
        /// The leg's index in the itinerary (a ride is two steps: its wait and the ride).
        var legIndex = 0
        let baseStart: Double
        let baseEnd: Double
        /// Seconds this step has moved from the plan (live displays, a missed train).
        var delta: Double = 0
        var live = false
        var start: Double { baseStart + delta }
        var end: Double { baseEnd + delta }
    }

    let itinerary: Itinerary
    let destination: String
    private(set) var steps: [Step]
    /// The step under way: nil before leaving (and after arriving).
    private(set) var current: Int?
    private(set) var finished = false
    /// Bumped whenever the current step changes (haptics, the sheet).
    private(set) var stepVersion = 0

    @ObservationIgnored private var activity: Activity<TripAttributes>?
    @ObservationIgnored private var lastState: TripAttributes.ContentState?
    @ObservationIgnored private var lastAlerts: [TripAlerts.Alert] = []
    /// Per ride: the earliest train it may be put on again (after "Missed it"), so a display still listing the train
    /// that left doesn't put you back on it.
    @ObservationIgnored private var notBefore: [Int: Double] = [:]
    /// Per ride: the departure the rider was last told about (live), for the "your train has moved" heads-up.
    @ObservationIgnored private var told: [Int: Double] = [:]
    /// The live ETA link shared for this trip, if any: progress goes to it (TripShare).
    var share: ShareLinkInfo? {
        didSet { if share != nil && share != oldValue { lastProgress = nil } }
    }
    /// What the shared link was last told, and when (TripShare.shouldPost).
    @ObservationIgnored var lastProgress: (at: Double, payload: TripShare.Progress)?

    init(itinerary: Itinerary, destination: String) {
        self.itinerary = itinerary
        self.destination = destination
        var steps: [Step] = []
        var prevEnd = itinerary.planned.depart
        for (li, leg) in itinerary.legs.enumerated() {
            let depart = leg.depart ?? prevEnd, arrive = leg.arrive ?? depart
            switch leg.type {
            case "ride":
                // Always a wait before a ride, even a zero-length one, so a later train stretches the wait (and you're
                // never shown as riding before the train comes).
                let ready = min(leg.ready ?? prevEnd, depart)
                steps.append(Step(id: steps.count, kind: .wait, leg: leg, legIndex: li, baseStart: ready, baseEnd: depart))
                steps.append(Step(id: steps.count, kind: .ride, leg: leg, legIndex: li, baseStart: depart, baseEnd: arrive))
            case "transfer":
                steps.append(Step(id: steps.count, kind: .change, leg: leg, legIndex: li, baseStart: depart, baseEnd: arrive))
            default:
                steps.append(Step(id: steps.count, kind: .walk, leg: leg, legIndex: li, baseStart: depart, baseEnd: arrive))
            }
            prevEnd = arrive
        }
        self.steps = steps
    }

    var leaveAt: Double { steps.first?.start ?? itinerary.planned.depart }
    var arriveAt: Double { steps.last?.end ?? itinerary.planned.arrive }

    /// The next ride not yet boarded (the one a wait or walk leads to), if any.
    func nextRide(after now: Double) -> Int? {
        steps.firstIndex { $0.kind == .ride && $0.start > now - 30 }
    }

    // MARK: keeping time

    /// Re-time the trip from the live displays and where you are, work out the current step, and refresh the
    /// Live Activity and the notifications. Called every few seconds while the trip runs.
    func update(now: Double, model: AppModel) {
        guard !finished else { return }
        if let r = nextRide(after: now) {
            // Re-time only before it leaves: once it's gone you're on it (or "Missed it" moves you on).
            if now < steps[r].start - 10 {
                retime(ride: r, now: now, model: model)
                headsUpIfMoved(ride: r, now: now)
            }
            if checkLeftBehind(ride: r, now: now, model: model) { return } // missed() refreshed everything
        }
        refresh(now: now)
    }

    /// The current step, the Live Activity and the notifications, for the trip as it now stands.
    private func refresh(now: Double) {
        let idx = steps.firstIndex { $0.end > now }
        if idx == nil && now >= arriveAt {
            finished = true
        }
        let new = now < leaveAt ? nil : idx
        if new != current {
            current = new
            stepVersion += 1
        }
        let state = contentState(now: now)
        syncActivity(state)
        let alerts = TripAlerts.alerts(for: self, now: now)
        if TripAlerts.differ(alerts, lastAlerts) {
            lastAlerts = alerts
            TripAlerts.schedule(alerts, now: now)
        }
        TripShare.postIfDue(self, now: now)
    }

    /// Set ride `r` (and everything after it) to the train the boarding platform shows coming: the first one
    /// you can still make (on the platform by then), not earlier than any train already missed.
    private func retime(ride r: Int, now: Double, model: AppModel) {
        let onPlatform = r > 0 && steps[r - 1].kind == .wait ? steps[r - 1].start : steps[r].start
        let earliest = notBefore[r, default: 0]
        let candidates = liveTimes(steps[r].leg, model: model, now: now)
            .filter { $0 >= onPlatform - 20 && $0 >= now - 30 && $0 >= earliest }.sorted()
        guard let train = candidates.first else { return }
        shift(from: r, to: train - steps[r].baseStart, live: true)
    }

    /// The next train has moved by 2 minutes or more since you were last told: a quiet notification (no sound: sounds
    /// are kept for the three moments). Not for the first live time, and not once you're waiting on the platform.
    private func headsUpIfMoved(ride r: Int, now: Double) {
        let s = steps[r]
        guard s.live else { return }
        guard let last = told[r] else { told[r] = s.start; return }
        let moved = s.start - last
        guard abs(moved) >= 120, current.map({ steps[$0].kind != .wait }) ?? true else { return }
        told[r] = s.start
        let line = "\(modeName(s.leg.mode)) \(s.leg.line ?? "")"
        let m = Int((abs(moved) / 60).rounded())
        TripAlerts.notifyNow(
            title: moved > 0 ? String(localized: "Your \(line) is \(m) min later") : String(localized: "Your \(line) is \(m) min earlier"),
            body: String(localized: "Now at \(clock(s.start)) from \(s.leg.from ?? ""). Arrive ~\(clock(arriveAt)).")
        )
    }

    /// When the vehicles for a ride come, from the live sources: the Metro platform display, or the EMT estimates
    /// at the bus stop (only the stops the server polls have them).
    private func liveTimes(_ leg: Leg, model: AppModel, now: Double) -> [Double] {
        guard let line = leg.line else { return [] }
        // The displays show the line's end (`direction`: "Arganda del Rey" all along Line 9), not the train's (headsign).
        // On the loops (Lines 6, 12) the platform is the direction ("Andén 1" is platform 1): their two labels
        // are adjacent stations, and both platforms of those stations show the same one.
        // A display without a platform falls back to its label, as the server does (trains._route_for_board).
        if let key = leg.fromStationKey, let signed = leg.signedAs {
            let platform = leg.loopPlatform
            return (model.boardsByStation[key] ?? [])
                .filter { b in
                    guard b.line == line else { return false }
                    if let platform, let p = b.platform?.trimmingCharacters(in: .whitespaces), !p.isEmpty { return p == platform }
                    return sameName(b.destination, signed)
                }
                .flatMap { trainTimes($0, now: now) }
        }
        if let stop = leg.fromBusStop, let s = model.busStops[stop] {
            return s.arrivals.filter { $0.line.caseInsensitiveCompare(line) == .orderedSame }.map { s.polledAt + $0.etaS }
        }
        return []
    }

    /// Where you get on: the station, else (a bus stop) the start of the ride's path.
    private func boardingPoint(_ leg: Leg, model: AppModel) -> CLLocation? {
        if let key = leg.fromStationKey, let st = model.stationsByKey[key] { return st.location }
        return leg.coordinates.first.map { CLLocation(latitude: $0.latitude, longitude: $0.longitude) }
    }

    /// A bus ride is coming up (so the EMT estimates are worth fetching).
    func hasBusAhead(now: Double) -> Bool {
        guard let r = nextRide(after: now) else { return false }
        return steps[r].leg.fromBusStop != nil
    }

    /// Still far from the boarding station when its train leaves (by a fresh, good fix: underground the last one can
    /// be minutes old and far away): you missed it. Returns true when it rolled the trip on.
    private func checkLeftBehind(ride r: Int, now: Double, model: AppModel) -> Bool {
        guard now > steps[r].start, now < steps[r].start + 30,
              let here = model.location.location, here.horizontalAccuracy > 0, here.horizontalAccuracy < 60,
              here.timestamp.timeIntervalSinceNow > -30,
              let board = boardingPoint(steps[r].leg, model: model),
              here.distance(from: board) > 250 else { return false }
        missed(now: now, model: model)
        return true
    }

    /// The train went without you: move on to the one after it (its display's next train, else a headway later).
    func missed(now: Double, model: AppModel) {
        guard let r = steps.firstIndex(where: { $0.kind == .ride && $0.end > now }) else { return }
        let leg = steps[r].leg
        let gone = steps[r].start
        let next = liveTimes(leg, model: model, now: now).filter { $0 > gone + 45 && $0 > now }.min()
        let fallback = max(now, gone) + (leg.headway ?? 300)
        let train = next ?? fallback
        notBefore[r] = gone + 45
        shift(from: r, to: train - steps[r].baseStart, live: next != nil)
        TripShare.post(self, now: now, missed: true) // the shared link hears about it straight away
        refresh(now: now) // back to waiting on the platform for it
    }

    /// Notification permission was just answered: schedule the alerts again.
    func rescheduleAlerts(now: Double) {
        lastAlerts = []
        refresh(now: now)
    }

    private func shift(from r: Int, to delta: Double, live: Bool) {
        guard abs(delta - steps[r].delta) > 5 || steps[r].live != live else { return }
        for i in r..<steps.count {
            steps[i].delta = delta
            // Later rides' times now come from the plan again, until their own displays re-time them.
            if steps[i].kind == .ride { steps[i].live = i == r ? live : false }
        }
        fixWaits(from: max(0, r - 1))
    }

    /// Each wait ends when its ride's train comes, but still starts when you get there.
    private func fixWaits(from first: Int) {
        for i in first..<max(first, steps.count - 1) where steps[i].kind == .wait && steps[i + 1].kind == .ride {
            let w = steps[i]
            steps[i] = Step(id: w.id, kind: .wait, leg: w.leg, legIndex: w.legIndex, baseStart: w.baseStart,
                            baseEnd: steps[i + 1].start - w.delta, delta: w.delta, live: steps[i + 1].live)
        }
    }

    /// When the display's next two trains leave, as times.
    private func trainTimes(_ b: Board, now: Double) -> [Double] {
        guard let issued = b.issuedAt else {
            let t = b.times(at: now)
            return [t.first, t.second].compactMap { $0 }.map { now + Double($0) * 60 }
        }
        if b.nextMin == nil, let f = b.followingMin { return [issued + f * 60] } // a blank "próximo"
        return [b.nextMin, b.followingMin].compactMap { $0 }.map { issued + $0 * 60 }
    }

    private func sameName(_ a: String, _ b: String) -> Bool {
        let f = { (s: String) in s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil) }
        return f(a) == f(b) || f(a).hasPrefix(f(b)) || f(b).hasPrefix(f(a))
    }

    // MARK: what to show

    /// The current step as the Live Activity (and the trip sheet's headline) shows it.
    func contentState(now: Double) -> TripAttributes.ContentState {
        let progress = min(1, max(0, (now - leaveAt) / max(60, arriveAt - leaveAt)))
        let arrive = realDate(arriveAt)
        if finished {
            return .init(title: String(localized: "You've arrived"), detail: destination, countdownTo: nil, line: nil, lineColor: nil,
                         lineTextColor: nil, kind: "arrive", progress: 1, arrive: arrive, live: false)
        }
        guard let i = current else {
            let first = steps.first
            let to = first?.kind == .walk ? first?.leg.to : first?.leg.from
            return .init(title: leaveAt - now > 60 ? String(localized: "Leave at \(clock(leaveAt))") : String(localized: "Leave now"),
                         detail: String(localized: "Walk to \(to ?? destination)"), countdownTo: realDate(leaveAt),
                         line: nil, lineColor: nil, lineTextColor: nil, kind: "leave", progress: 0, arrive: arrive,
                         live: steps.contains { $0.live })
        }
        let s = steps[i], leg = s.leg
        let nextRide = steps[(i + 1)...].first { $0.kind == .ride }
        switch s.kind {
        case .walk:
            let to = leg.to == "Destination" ? destination : (leg.to ?? destination)
            var detail = [String]()
            if let via = leg.via { detail.append(String(localized: "exit \(via)")) }
            if let r = nextRide { detail.append(String(localized: "train \(clock(r.start))")) }
            return .init(title: String(localized: "Walk to \(to)"), detail: detail.joined(separator: " · "),
                         countdownTo: realDate(nextRide?.start ?? s.end),
                         line: nextRide?.leg.line, lineColor: nextRide?.leg.color, lineTextColor: nextRide?.leg.textColor,
                         kind: "walk", progress: progress, arrive: arrive, live: nextRide?.live ?? false)
        case .wait:
            // The loops have no end: the platform ("Andén 1") is the direction, and the displays' label says which.
            let title = leg.isLoop
                ? String(localized: "Board \(modeName(leg.mode)) \(leg.line ?? "") · \(leg.headsign ?? "")")
                : String(localized: "Board \(modeName(leg.mode)) \(leg.line ?? "") to \(leg.headsign ?? "")")
            return .init(title: title,
                         detail: [String(localized: "at \(leg.from ?? "")"), signedNote(leg), leg.carriage.map(boardZone),
                                  s.live ? String(localized: "live") : nil]
                            .compactMap { $0 }.joined(separator: " · "),
                         countdownTo: realDate(s.end), line: leg.line, lineColor: leg.color,
                         lineTextColor: leg.textColor, kind: "wait", progress: progress, arrive: arrive, live: s.live)
        case .ride:
            let left = stopsLeft(s, now: now)
            return .init(title: left <= 1 ? String(localized: "Next stop: \(leg.to ?? "")") : String(localized: "\(left) stops to \(leg.to ?? "")"),
                         detail: String(localized: "\(rideWay(leg)) · off at \(clock(s.end))"),
                         countdownTo: realDate(s.end), line: leg.line, lineColor: leg.color,
                         lineTextColor: leg.textColor, kind: "ride", progress: progress, arrive: arrive, live: s.live)
        case .change where leg.isBike:
            let to = leg.to ?? ""
            let km = ((leg.bikeMetres ?? 0) / 1000).formatted(.number.precision(.fractionLength(1)))
            return .init(title: String(localized: "Cycle to \(to)"),
                         detail: String(localized: "BiciMAD · \(km) km · dock by \(clock(s.end))"),
                         countdownTo: realDate(s.end), line: nil, lineColor: nil, lineTextColor: nil, kind: "bike",
                         progress: progress, arrive: arrive, live: false)
        case .change:
            let next = nextRide?.leg
            let title = leg.kind == "walk" ? String(localized: "Walk to \(leg.to ?? "")")
                : changesTrainsOnly(i) ? String(localized: "Change trains here")
                : String(localized: "Change to \(modeName(next?.mode)) \(next?.line ?? "")")
            return .init(title: title,
                         detail: leg.kind == "walk" ? "\(Int(leg.metres ?? 0)) m"
                            : (leg.metres ?? 0) < 1 ? String(localized: "at \(leg.from ?? "")")
                            : String(localized: "\(Int(leg.metres ?? 0)) m inside \(leg.from ?? "")"),
                         countdownTo: realDate(nextRide?.start ?? s.end), line: next?.line, lineColor: next?.color,
                         lineTextColor: next?.textColor, kind: "change", progress: progress, arrive: arrive, live: nextRide?.live ?? false)
        }
    }

    /// Step `i` (a change) is between two rides of the same line: 9 -> 9B at Puerta de Arganda.
    func changesTrainsOnly(_ i: Int) -> Bool {
        guard steps[i].kind == .change,
              let before = steps[..<i].last(where: { $0.kind == .ride })?.leg,
              let after = steps[(i + 1)...].first(where: { $0.kind == .ride })?.leg,
              let line = before.line else { return false }
        return before.mode == after.mode && line == after.line
    }

    /// What the platform says, when it isn't the train's own destination: "signed Arganda del Rey" (Line 9's trunk
    /// trains end at Puerta de Arganda), "displays say Lucero" (Line 6, Andén 1).
    private func signedNote(_ leg: Leg) -> String? {
        guard let d = leg.direction else { return nil }
        return leg.isLoop ? String(localized: "displays say \(d)") : String(localized: "signed \(d)")
    }

    /// Where along the train to stand, short: "board near the front".
    private func boardZone(_ c: Carriage) -> String {
        switch c.zone {
        case "front": String(localized: "board near the front")
        case "middle": String(localized: "board in the middle")
        case "rear": String(localized: "board near the rear")
        default: String(localized: "board near \(c.zone ?? "")")
        }
    }

    /// A trip time as a real date, for the Live Activity and its timers (they differ only while replaying).
    private func realDate(_ t: Double) -> Date { Date(timeIntervalSince1970: t - AppClock.offset) }

    func stopsLeft(_ s: Step, now: Double) -> Int {
        let stops = max(1, s.leg.stops ?? 1)
        let f = min(1, max(0, (now - s.start) / max(1, s.end - s.start)))
        return max(1, Int((Double(stops) * (1 - f)).rounded(.up)))
    }

    // MARK: surviving the app being closed

    private struct Saved: Codable {
        let itinerary: Itinerary
        let destination: String
        let deltas: [Double]
        let notBefore: [Int: Double]
        var share: ShareLinkInfo?
    }
    /// The file the trip is kept in (tests use their own).
    static var savedName = "trip.json"
    private static var savedURL: URL { URL.applicationSupportDirectory.appending(path: savedName) }

    /// Keep the trip on disk, so reopening the app after iOS closed it picks the trip up again.
    func save() {
        let s = Saved(itinerary: itinerary, destination: destination, deltas: steps.map(\.delta), notBefore: notBefore,
                      share: share)
        guard let data = try? JSONEncoder().encode(s) else { return }
        try? FileManager.default.createDirectory(at: .applicationSupportDirectory, withIntermediateDirectories: true)
        try? data.write(to: Self.savedURL, options: .atomic)
    }

    static func clearSaved() { try? FileManager.default.removeItem(at: savedURL) }

    /// The saved trip, if it isn't over yet.
    static func restore(now: Double) -> TripSession? {
        guard let data = try? Data(contentsOf: savedURL), let s = try? JSONDecoder().decode(Saved.self, from: data) else { return nil }
        let trip = TripSession(itinerary: s.itinerary, destination: s.destination)
        guard trip.steps.count == s.deltas.count else { return nil }
        for i in trip.steps.indices { trip.steps[i].delta = s.deltas[i] }
        trip.fixWaits(from: 0)
        trip.notBefore = s.notBefore
        if let sh = s.share, sh.expiresAt > now { trip.share = sh }
        guard now < trip.arriveAt + 60 else { clearSaved(); return nil }
        return trip
    }

    /// Carry on with the Live Activity the trip already had on the lock screen.
    func adoptActivity() -> Bool {
        guard let a = Activity<TripAttributes>.activities.first(where: { $0.activityState == .active }) else { return false }
        activity = a
        return true
    }

    // MARK: Live Activity

    func startActivity(now: Double) {
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let state = contentState(now: now)
        lastState = state
        activity = try? Activity.request(
            attributes: TripAttributes(destination: destination, summary: summaryText(itinerary.summary)),
            content: ActivityContent(state: state, staleDate: realDate(arriveAt + 600)),
            pushType: nil)
    }

    private func syncActivity(_ state: TripAttributes.ContentState) {
        guard let activity, state != lastState else { return }
        // Countdowns tick on their own; only send an update when what's shown actually changes.
        if let last = lastState, last.title == state.title, last.detail == state.detail, last.live == state.live,
           abs((last.countdownTo?.timeIntervalSince1970 ?? 0) - (state.countdownTo?.timeIntervalSince1970 ?? 0)) < 20,
           abs(last.progress - state.progress) < 0.05 {
            return
        }
        lastState = state
        Task { await activity.update(ActivityContent(state: state, staleDate: realDate(arriveAt + 600))) }
    }

    func end(now: Double) {
        TripAlerts.cancelAll()
        if !finished { TripShare.post(self, now: now, ended: true) } // the link says the trip was ended
        guard let activity else { return }
        let state = finished ? contentState(now: now) : (lastState ?? contentState(now: now))
        Task { await activity.end(ActivityContent(state: state, staleDate: nil), dismissalPolicy: finished ? .after(Date().addingTimeInterval(120)) : .immediate) }
        self.activity = nil
    }
}
