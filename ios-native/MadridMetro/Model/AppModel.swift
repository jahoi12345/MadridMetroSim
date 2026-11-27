import ActivityKit
import CoreLocation
import Observation
import SwiftUI

/// The app's live state: the network, the platform boards, train positions and where you are.
@Observable
final class AppModel {
    var network: Network?
    /// Bumped each time the network is replaced, so the map redraws it only then.
    var networkVersion = 0
    var stationsByKey: [String: Station] = [:]
    var lineColors: [String: Color] = [:]
    var boardsByStation: [String: [Board]] = [:]
    var exitsByStation: [String: [StationExit]] = [:]
    /// EMT estimates by stop id, at the stops the server polls (fetched only while a trip has a bus ride ahead).
    var busStops: [String: BusStop] = [:]
    var liveAt: Date?
    var lastError: String?
    /// True once the server has answered since launch (otherwise the screen shows cached data).
    var connected = false
    /// The live displays haven't been reached for over a minute: times on screen aren't live. Set by the polling loop
    /// (a computed check wouldn't update as time passes).
    private(set) var offline = false

    let trains = TrainSim()
    /// Bumped whenever the train snapshot or routes change, so the map knows to keep its loop running.
    var trainsReady = false
    /// Bumped when the routes load (the line diagram needs them).
    var routesVersion = 0

    let location = LocationModel()
    let places = SavedPlaces()
    let planner = RoutePlanner()
    /// The trip in progress (Go), if any.
    var trip: TripSession?
    /// Live ETA links made for options (by itinerary id), so a trip started from a shared option keeps feeding it.
    var shares: [String: ShareLinkInfo] = [:]
    @ObservationIgnored private var tripTask: Task<Void, Never>?

    @ObservationIgnored private var pollTask: Task<Void, Never>?

    static let livePollS: Double = 20
    static let trainsPollS: Double = 15

    init() {
        #if DEBUG
        // Testing at night: launch with `-replayAt <unix time>` to show what the displays and trains did then.
        let replayAt = UserDefaults.standard.double(forKey: "replayAt")
        if replayAt > 0 { AppClock.offset = replayAt - Date().timeIntervalSince1970 }
        #endif
        if let cached = DiskCache.load(Network.self, "network.json") { setNetwork(cached) }
        if let cached = DiskCache.load(ExitsResponse.self, "exits.json") { setExits(cached) }
    }

    private func setNetwork(_ n: Network) {
        network = n
        networkVersion += 1
        stationsByKey = Dictionary(n.stations.map { ($0.key, $0) }, uniquingKeysWith: { a, _ in a })
        lineColors = Dictionary(n.lines.map { ($0.name, Color(hex: $0.drawColor)) }, uniquingKeysWith: { a, _ in a })
    }

    private func setExits(_ e: ExitsResponse) {
        exitsByStation = Dictionary(grouping: e.exits, by: \.stationKey)
    }

    func color(for line: String) -> Color { lineColors[line] ?? .gray }
    func line(_ name: String) -> Line? { network?.lines.first { $0.name == name } }

    /// Start (or restart, e.g. when the app comes back to the front) polling the server.
    func start() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            // The live times first, so coming back to the app shows straight away whether they're live.
            await self?.loadLive()
            await self?.loadStatic()
            var lastLive = Date(), lastTrains = Date.distantPast
            while !Task.isCancelled {
                guard let self else { return }
                let now = Date()
                if now.timeIntervalSince(lastLive) >= Self.livePollS { lastLive = now; await self.loadLive() }
                if now.timeIntervalSince(lastTrains) >= Self.trainsPollS {
                    lastTrains = now
                    await self.loadTrains()
                    if self.trip?.hasBusAhead(now: AppClock.now) == true { await self.loadBuses() }
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    func stop() { pollTask?.cancel(); pollTask = nil }

    // MARK: trips

    /// Start following an option: notifications, the Live Activity, and (so all of it stays live with the phone
    /// locked) location in the background until the trip ends.
    func startTrip(_ it: Itinerary, destination: String) {
        endTrip()
        let trip = TripSession(itinerary: it, destination: destination)
        if let sh = shares[it.id], sh.expiresAt > AppClock.now { trip.share = sh }
        TripAlerts.requestPermission { [weak self] in
            // The first time, the prompt was still up when the alerts were scheduled.
            self?.trip?.rescheduleAlerts(now: AppClock.now)
        }
        run(trip)
        trip.startActivity(now: AppClock.now)
    }

    /// Follow a trip: every 5 s re-time it from the live displays, refresh the Live Activity and the chimes, and save it.
    private func run(_ trip: TripSession) {
        self.trip = trip
        location.setTripMode(true)
        trip.update(now: AppClock.now, model: self)
        trip.save()
        tripTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(5))
                guard let self, let trip = self.trip else { return }
                trip.update(now: AppClock.now, model: self)
                trip.save()
                // Let the arrival show for a minute, then end on its own.
                if trip.finished, AppClock.now > trip.arriveAt + 60 { self.endTrip(); return }
            }
        }
    }

    /// At launch with no trip running: resume a trip iOS closed the app in the middle of, else clear what an old trip
    /// left behind (its Live Activity and its chimes).
    func resumeOrClearTrip() {
        guard trip == nil else { return }
        // iOS closed the app mid-trip: pick it up again, with the Live Activity it had.
        // Its Live Activity outlives the app, so if it's gone you dismissed it: don't bring it back.
        if let saved = TripSession.restore(now: AppClock.now) {
            _ = saved.adoptActivity()
            run(saved)
            return
        }
        TripAlerts.cancelAll()
        // A trip that ended itself keeps its "You've arrived" card for a couple of minutes: leave those.
        for a in Activity<TripAttributes>.activities where a.activityState == .active || a.activityState == .stale {
            Task { await a.end(nil, dismissalPolicy: .immediate) }
        }
    }

    func endTrip() {
        tripTask?.cancel()
        tripTask = nil
        trip?.end(now: AppClock.now)
        trip = nil
        TripSession.clearSaved()
        location.setTripMode(false)
    }

    private func loadStatic() async {
        if let (n, data) = try? await API.get(Network.self, "/api/network") {
            setNetwork(n)
            DiskCache.save(data, as: "network.json")
            connected = true
        }
        let routes: RoutesResponse?
        if let (r, data) = try? await API.get(RoutesResponse.self, "/api/routes") {
            routes = r
            DiskCache.save(data, as: "routes.json")
        } else {
            routes = DiskCache.load(RoutesResponse.self, "routes.json")
        }
        if let routes, !stationsByKey.isEmpty {
            trains.load(routes: routes.routes, stations: stationsByKey)
            routesVersion += 1
        }
        if let (e, data) = try? await API.get(ExitsResponse.self, "/api/exits") {
            setExits(e)
            DiskCache.save(data, as: "exits.json")
        }
    }

    private func loadLive() async {
        do {
            let (live, _) = AppClock.offset == 0
                ? try await API.get(LiveResponse.self, "/api/live")
                : try await API.get(LiveResponse.self, "/api/boards", ["at": String(AppClock.now)])
            boardsByStation = Dictionary(grouping: live.boards, by: \.stationKey)
            liveAt = Date()
            connected = true
            lastError = nil
            offline = false
        } catch {
            lastError = error.localizedDescription
            let stale = liveAt.map { Date().timeIntervalSince($0) > 70 } ?? true
            if stale != offline { offline = stale }
        }
    }

    private func loadBuses() async {
        guard let (b, _) = try? await API.get(BusesResponse.self, "/api/buses", snakeCase: true) else { return }
        busStops = Dictionary(b.stops.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
    }

    private func loadTrains() async {
        let query = AppClock.offset == 0 ? [:] : ["at": String(AppClock.now)]
        guard let (snap, _) = try? await API.get(TrainsResponse.self, "/api/trains", query) else { return }
        trains.receive(snap)
        if !trainsReady && trains.hasRoutes { trainsReady = true }
    }

    // MARK: Home and Work, one glance

    struct QuickTrip: Equatable {
        let minutes: Int
        let arrive: Double
        let from: CLLocation
        let to: CLLocation
        let at: Date
    }
    /// How long it is from here to Home and Work right now (the best option, leaving now).
    var quickTrips: [SavedPlaces.Slot: QuickTrip] = [:]
    @ObservationIgnored private var quickBusy = false

    /// Plan Home and Work from where you are, when the last answer is old or you've moved.
    func refreshQuickTrips() async {
        guard !quickBusy, let here = location.location else { return }
        quickBusy = true
        defer { quickBusy = false }
        for slot in SavedPlaces.Slot.allCases {
            guard let p = places.saved[slot] else { quickTrips[slot] = nil; continue }
            let place = CLLocation(latitude: p.lat, longitude: p.lon)
            // A time for a place you've since changed is no use, even for a moment.
            if let q = quickTrips[slot], q.to.distance(from: place) > 50 { quickTrips[slot] = nil }
            if let q = quickTrips[slot], Date().timeIntervalSince(q.at) < 180, q.from.distance(from: here) < 200 { continue }
            // Already there: nothing to plan.
            if here.distance(from: place) < 250 { quickTrips[slot] = nil; continue }
            var q = ["from_lat": String(here.coordinate.latitude), "from_lon": String(here.coordinate.longitude),
                     "to_lat": String(p.lat), "to_lon": String(p.lon)]
            if AppClock.offset != 0 { q["depart"] = String(Int(AppClock.now)) }
            q.merge(planner.prefs.params) { a, _ in a }
            guard let (r, _) = try? await API.get(PlanResponse.self, "/api/plan", q, snakeCase: true, timeout: 40),
                  let best = r.itineraries.first else {
                // Couldn't plan: drop a time that's old or from somewhere else, rather than show it.
                if let old = quickTrips[slot], Date().timeIntervalSince(old.at) > 600 || old.from.distance(from: here) > 200 {
                    quickTrips[slot] = nil
                }
                continue
            }
            quickTrips[slot] = QuickTrip(minutes: best.minutesTypical, arrive: best.arriveTypical, from: here, to: place, at: Date())
        }
    }

    /// The Metro is closed (01:30 to 06:00, Madrid time) and no display shows a train: say so, rather than
    /// "no live times". Returns when it opens.
    func metroClosed(at now: Double) -> Date? {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "Europe/Madrid")!
        let date = Date(timeIntervalSince1970: now)
        let c = cal.dateComponents([.hour, .minute], from: date)
        let minutes = (c.hour ?? 0) * 60 + (c.minute ?? 0)
        guard minutes >= 90, minutes < 360 else { return nil }
        let anyTrain = boardsByStation.values.contains { $0.contains { $0.times(at: now).first != nil } }
        guard !anyTrain else { return nil }
        return cal.date(bySettingHour: 6, minute: 0, second: 0, of: date)
    }

    /// Stations within `maxMetres` of a point, nearest first.
    func stations(near location: CLLocation, limit: Int, maxMetres: Double) -> [(station: Station, metres: Double)] {
        guard let network else { return [] }
        return network.stations
            .map { ($0, $0.location.distance(from: location)) }
            .filter { $0.1 <= maxMetres }
            .sorted { $0.1 < $1.1 }
            .prefix(limit)
            .map { (station: $0.0, metres: $0.1) }
    }
}

// MARK: - location

@Observable
final class LocationModel: NSObject, CLLocationManagerDelegate {
    var location: CLLocation?
    var authorization: CLAuthorizationStatus
    @ObservationIgnored private let manager = CLLocationManager()

    override init() {
        authorization = manager.authorizationStatus
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        manager.distanceFilter = 15
    }

    var denied: Bool { authorization == .denied || authorization == .restricted }

    func start() {
        if authorization == .notDetermined { manager.requestWhenInUseAuthorization() }
        manager.startUpdatingLocation()
    }

    func stop() { manager.stopUpdatingLocation() }

    /// During a trip the app keeps getting your location with the phone locked (the blue pill shows it), which
    /// also keeps it running to follow the live displays and update the Live Activity.
    func setTripMode(_ on: Bool) {
        manager.allowsBackgroundLocationUpdates = on
        manager.showsBackgroundLocationIndicator = on
        manager.desiredAccuracy = on ? kCLLocationAccuracyBest : kCLLocationAccuracyNearestTenMeters
        manager.distanceFilter = on ? 10 : 15
        if on { manager.startUpdatingLocation() }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let last = locations.last else { return }
        Task { @MainActor in self.location = last }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        let status = manager.authorizationStatus
        Task { @MainActor in
            self.authorization = status
            if status == .authorizedWhenInUse || status == .authorizedAlways { self.manager.startUpdatingLocation() }
        }
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}
}

// MARK: - Home and Work

@Observable
final class SavedPlaces {
    enum Slot: String, CaseIterable, Identifiable {
        case home, work
        var id: String { rawValue }
        var title: LocalizedStringKey { self == .home ? "Home" : "Work" }
        var symbol: String { self == .home ? "house.fill" : "briefcase.fill" }
    }

    private(set) var saved: [Slot: Place] = [:]
    /// Places searched for lately, newest first.
    private(set) var recents: [Place] = UserDefaults.standard.data(forKey: "recentPlaces")
        .flatMap { try? JSONDecoder().decode([Place].self, from: $0) } ?? []
    /// Stations starred on their page: their departures come first on the home sheet.
    private(set) var favourites: [String] = UserDefaults.standard.stringArray(forKey: "favouriteStations") ?? []
    private static let key = "savedPlaces"

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.key),
           let d = try? JSONDecoder().decode([String: Place].self, from: data) {
            for (k, v) in d { if let s = Slot(rawValue: k) { saved[s] = v } }
        }
    }

    func remember(_ p: Place) {
        recents.removeAll { $0.name == p.name && abs($0.lat - p.lat) < 1e-5 && abs($0.lon - p.lon) < 1e-5 }
        recents.insert(p, at: 0)
        recents = Array(recents.prefix(8))
        UserDefaults.standard.set(try? JSONEncoder().encode(recents), forKey: "recentPlaces")
    }

    func forget(_ p: Place) {
        recents.removeAll { $0 == p }
        UserDefaults.standard.set(try? JSONEncoder().encode(recents), forKey: "recentPlaces")
    }

    func toggleFavourite(_ key: String) {
        if favourites.contains(key) { favourites.removeAll { $0 == key } } else { favourites.append(key) }
        UserDefaults.standard.set(favourites, forKey: "favouriteStations")
    }

    func set(_ slot: Slot, _ place: Place?) {
        saved[slot] = place
        let d = Dictionary(uniqueKeysWithValues: saved.map { ($0.key.rawValue, $0.value) })
        UserDefaults.standard.set(try? JSONEncoder().encode(d), forKey: Self.key)
    }
}

// MARK: - helpers

extension Color {
    /// "#RRGGBB" from the network's line colours.
    init(hex: String) {
        let s = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        let v = UInt64(s, radix: 16) ?? 0x888888
        self.init(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }
}

extension UIColor {
    convenience init(hex: String) {
        let s = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        let v = UInt64(s, radix: 16) ?? 0x888888
        self.init(red: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255, blue: CGFloat(v & 0xFF) / 255, alpha: 1)
    }
}

/// Walking minutes for a straight-line distance: the router's 1.3 m/s over a typical street detour of 1.25.
func walkMinutes(_ metres: Double) -> Int { max(1, Int((metres * 1.25 / 1.3 / 60).rounded())) }

/// Lines in their usual order: 1–12, then R, then Metro Ligero.
func lineOrder(_ a: String, _ b: String) -> Bool {
    func k(_ n: String) -> (Int, Int) {
        (n.hasPrefix("ML") ? 1 : 0, n == "R" ? 99 : Int(n.replacingOccurrences(of: "ML", with: "")) ?? 0)
    }
    return k(a) < k(b)
}

/// The time the app shows: now, or (debug replay) a moment in the past that keeps running.
enum AppClock {
    static var offset: Double = 0
    static var now: Double { Date().timeIntervalSince1970 + offset }
}
