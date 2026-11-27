import CoreLocation
import Observation
import SwiftUI

/// One end of a trip: where you are, or a chosen place.
enum Endpoint: Hashable {
    case here
    case place(Place)

    var title: String {
        switch self {
        case .here: String(localized: "My location")
        case .place(let p): p.name
        }
    }
}

/// When the trip is: now, leaving at a time, or arriving by one.
enum TripTime: Hashable {
    case now
    case depart(Date)
    case arrive(Date)
}

/// Travel preferences, sent with every plan (only what differs from the defaults), kept on the phone.
struct RoutePrefs: Codable, Hashable {
    static let defaultSpeed = 1.3 // m/s, the planner's (routing/prefs.py)
    var walkSpeed = defaultSpeed
    var fewerChanges = false
    var lessWalking = false
    var avoidBus = false
    var avoidCercanias = false
    var stepFree = false
    /// Also offer BiciMAD bike legs (bike all the way, or to and from the train). Off by default.
    var bicimad = false

    init() {}

    /// Saved preferences from before a preference existed still load (a missing one keeps its default).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        walkSpeed = try c.decodeIfPresent(Double.self, forKey: .walkSpeed) ?? Self.defaultSpeed
        fewerChanges = try c.decodeIfPresent(Bool.self, forKey: .fewerChanges) ?? false
        lessWalking = try c.decodeIfPresent(Bool.self, forKey: .lessWalking) ?? false
        avoidBus = try c.decodeIfPresent(Bool.self, forKey: .avoidBus) ?? false
        avoidCercanias = try c.decodeIfPresent(Bool.self, forKey: .avoidCercanias) ?? false
        stepFree = try c.decodeIfPresent(Bool.self, forKey: .stepFree) ?? false
        bicimad = try c.decodeIfPresent(Bool.self, forKey: .bicimad) ?? false
    }

    var isDefault: Bool { self == RoutePrefs() }

    var params: [String: String] {
        var out: [String: String] = [:]
        if abs(walkSpeed - Self.defaultSpeed) > 0.001 { out["walk_speed"] = String(format: "%.2f", walkSpeed) }
        if fewerChanges { out["fewer_changes"] = "true" }
        if lessWalking { out["less_walking"] = "true" }
        let avoid = [avoidBus ? "bus" : nil, avoidCercanias ? "cercanias" : nil].compactMap { $0 }
        if !avoid.isEmpty { out["avoid"] = avoid.joined(separator: ",") }
        if stepFree { out["step_free"] = "true" }
        if bicimad { out["bicimad"] = "true" }
        return out
    }
}

/// Planning a trip with /api/plan: the two ends, when, preferences, the options and the one chosen.
@Observable
final class RoutePlanner {
    enum Status: Equatable {
        case idle
        case planning
        case done
        case failed(String)
    }

    var from: Endpoint = .here
    var to: Endpoint?
    var time: TripTime = .now
    var prefs: RoutePrefs {
        didSet {
            guard prefs != oldValue else { return }
            UserDefaults.standard.set(try? JSONEncoder().encode(prefs), forKey: Self.prefsKey)
        }
    }
    var result: PlanResponse?
    var selected = 0
    var status: Status = .idle
    /// Bumped on every new set of options (haptic, map redraw).
    var resultsVersion = 0
    /// When the options were planned, for "updated x ago" and refreshing leave-now plans.
    var plannedAt: Date?
    /// The options on show are a saved copy (the server couldn't be reached), from `plannedAt`.
    var fromCache = false

    @ObservationIgnored private var seq = 0
    private static let prefsKey = "routePrefs"

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.prefsKey),
           let p = try? JSONDecoder().decode(RoutePrefs.self, from: data) {
            prefs = p
        } else {
            prefs = RoutePrefs()
        }
        #if DEBUG
        // Testing daytime trips at night: launch with `-planDepart <unix time>` or `-planArrive <unix time>`.
        let d = UserDefaults.standard
        if d.double(forKey: "planDepart") > 0 { time = .depart(Date(timeIntervalSince1970: d.double(forKey: "planDepart"))) }
        if d.double(forKey: "planArrive") > 0 { time = .arrive(Date(timeIntervalSince1970: d.double(forKey: "planArrive"))) }
        #endif
    }

    var chosen: Itinerary? {
        guard let its = result?.itineraries, selected < its.count else { return nil }
        return its[selected]
    }

    func coordinate(_ e: Endpoint, here: CLLocation?) -> CLLocationCoordinate2D? {
        switch e {
        case .here: here?.coordinate
        case .place(let p): p.coordinate
        }
    }

    func swap() {
        guard let to else { return }
        let f = from
        from = to
        self.to = f
    }

    /// Plan again. `quiet` keeps the options showing (and the chosen one) while it refreshes.
    func plan(here: CLLocation?, quiet: Bool = false) async {
        guard let to, let a = coordinate(from, here: here), let b = coordinate(to, here: here) else {
            status = .failed(from == .here && here == nil
                ? String(localized: "Waiting for your location…")
                : String(localized: "Choose a start and a destination."))
            return
        }
        seq += 1
        let mine = seq
        if !quiet { status = .planning }
        var q = [
            "from_lat": String(a.latitude), "from_lon": String(a.longitude),
            "to_lat": String(b.latitude), "to_lon": String(b.longitude),
        ]
        switch time {
        case .now: if AppClock.offset != 0 { q["depart"] = String(Int(AppClock.now)) } // replaying (debug)
        case .depart(let d): q["depart"] = String(Int(d.timeIntervalSince1970))
        case .arrive(let d): q["arrive_by"] = String(Int(d.timeIntervalSince1970))
        }
        q.merge(prefs.params) { a, _ in a }
        // Only leave-now plans are kept for offline use, one per trip and set of preferences.
        let cacheName = time == .now ? Self.cacheName(a, b, prefs: prefs) : nil
        do {
            let (r, data) = try await API.get(PlanResponse.self, "/api/plan", q, snakeCase: true, timeout: 45)
            guard mine == seq else { return }
            if let cacheName { DiskCache.save(data, as: cacheName) }
            // A quiet re-plan that replaces a saved copy (or a failure) is news: redraw the map too.
            let recovered = fromCache || result == nil
            fromCache = false
            let keep = quiet ? chosen?.summary : nil
            result = r
            selected = keep.flatMap { s in r.itineraries.firstIndex { $0.summary == s } } ?? 0
            status = .done
            plannedAt = Date()
            if !quiet || recovered { resultsVersion += 1 }
        } catch {
            // Cancelled because the trip changed (a new plan is on its way): not a failure.
            if Task.isCancelled || (error as? URLError)?.code == .cancelled || error is CancellationError { return }
            guard mine == seq, !quiet else { return }
            // Offline: the last plan for this trip, if there is one, clearly marked as not live.
            if let cacheName, let data = DiskCache.data(cacheName), let r = try? Self.decoder.decode(PlanResponse.self, from: data) {
                result = r
                selected = 0
                status = .done
                fromCache = true
                plannedAt = DiskCache.date(cacheName)
                resultsVersion += 1
                return
            }
            status = .failed(String(localized: "Couldn't plan the trip. Planning needs the server: check that Tailscale is on."))
        }
    }

    private static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    /// One saved plan per trip, by its ends rounded to about 100 m (so "from here" still matches nearby), and per set
    /// of preferences.
    private static func cacheName(_ a: CLLocationCoordinate2D, _ b: CLLocationCoordinate2D, prefs: RoutePrefs) -> String {
        let r = { (x: Double) in String(format: "%.3f", x) }
        let p = prefs.params.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ",")
        // Spelled out (hashValue changes every launch): "walk_speed-1.60.avoid-bus".
        let tag = p.isEmpty ? "" : "_" + p.replacingOccurrences(of: "=", with: "-").replacingOccurrences(of: ",", with: ".")
        return "plan_\(r(a.latitude))_\(r(a.longitude))_\(r(b.latitude))_\(r(b.longitude))\(tag).json"
    }

    func clear() {
        seq += 1
        result = nil
        status = .idle
        selected = 0
    }
}
