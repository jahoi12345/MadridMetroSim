import CoreLocation
import Foundation

// /api/plan, decoded with .convertFromSnakeCase (so `arrive_p50` is `arriveP50`). Almost everything is optional:
// the planner adds fields only when they apply (live timing, a backup plan, carriage advice, alerts...).

struct PlanResponse: Codable {
    let depart: Double
    let arriveBy: Double?
    let itineraries: [Itinerary]
    let assumptions: [String]?
    let leaveBy: Double?
    let leaveCurve: LeaveCurveSummary?
    /// Only when no option has a ride (after the last train, a suburb with no night bus): what you could do instead.
    let noService: NoService?
}

/// /api/plan `no_service` (routing/no_service.py, docs/features_2026-11.md section 7): the last departure that still
/// got there, the next one, and how far you can get tonight. Times are the planned (expected) ones.
struct NoService: Codable {
    let last: NoServiceTrip?
    let next: NoServiceTrip?
    let reach: NoServiceReach?
    /// The server's own sentences, in the request's language (the app words the card itself from the fields).
    let text: [String]?

    /// Nothing to say (no departure found either way, nowhere nearer to get to): the plain "no journey" note.
    var isEmpty: Bool { last == nil && next == nil && reach == nil }
}

struct NoServiceTrip: Codable {
    let leave: Double
    let arrive: Double
    let summary: String?
    let lines: [NoServiceLine]?
}

struct NoServiceLine: Codable {
    let mode: String?
    let line: String?
    let color: String?
    let textColor: String?
}

struct NoServiceReach: Codable {
    let stop: String?
    let name: String
    let lat: Double?
    let lon: Double?
    let arrive: Double
    let rides: [NoServiceRide]?
    /// Straight-line metres still left to the destination from there, and from the start.
    let leftM: Double?
    let startM: Double?
}

struct NoServiceRide: Codable {
    let mode: String?
    let line: String?
    let color: String?
    let textColor: String?
    let from: String?
    let to: String?
    let depart: Double?
    let arrive: Double?
}

/// For arrive-by plans: the latest time to leave for each chance of arriving on time (80/90/95/99 %).
struct LeaveCurveSummary: Codable {
    let targets: [Int]?
    let runs: Int?
    let best: [String: BestLeave]?
}

struct BestLeave: Codable {
    let option: Int
    let leave: Double
}

struct Itinerary: Codable, Identifiable {
    var id: String { "\(summary)|\(planned.depart)|\(planned.arrive)" }
    let legs: [Leg]
    let summary: String
    let planned: Planned
    let walkM: Double?
    let vehicles: Int?
    let sim: Sim?
    let stepFree: StepFreeSummary?
    let leaveCurve: LeaveCurve?
    let alertNote: String?
    let prefPenaltyMin: Double?
    let prefReason: String?
    /// Warnings for the option as a whole (a long walk; few BiciMAD bikes or docks right now).
    let warnings: [String]?
    /// A BiciMAD option (routing/bicimad.py): whether the bike and dock counts are live.
    let bike: BikeInfo?

    var rides: [Leg] { legs.filter { $0.type == "ride" } }
    var firstRide: Leg? { legs.first { $0.type == "ride" } }
    /// When it's typically there: the simulated median, else the plan.
    var arriveTypical: Double { sim?.arriveP50 ?? planned.arrive }
    var minutesTypical: Int { Int((sim?.p50 ?? planned.minutes).rounded()) }

    /// Leg `i` is a change between two rides of the same line: trains change there, not lines (7 -> 7B at Estadio
    /// Metropolitano, 9 -> 9B at Puerta de Arganda, 10A -> 10B at Tres Olivos are two rides since 2026-11-11).
    func changesTrainsOnly(at i: Int) -> Bool {
        guard legs.indices.contains(i), legs[i].type == "transfer", legs[i].kind != "walk",
              let before = legs[..<i].last(where: \.isRide), let after = legs[(i + 1)...].first(where: \.isRide),
              let line = before.line else { return false }
        return before.mode == after.mode && line == after.line
    }
}

struct BikeInfo: Codable {
    let availability: String? // live, unknown (a plan for later), unavailable (no live counts right now)
    let at: Double?
}

struct Planned: Codable {
    let depart: Double
    let arrive: Double
    let minutes: Double
}

struct Sim: Codable {
    let runs: Int?
    let p10: Double?
    let p50: Double?
    let p90: Double?
    let arriveP50: Double?
    let arriveP90: Double?
    let onTime: Double?
    let histogram: Histogram?
}

struct Histogram: Codable {
    let counts: [Int]
    let edges: [Double] // trip minutes
}

struct LeaveCurve: Codable {
    let times: [Double]
    let onTime: [Double]
}

struct StepFreeSummary: Codable {
    let verified: Bool?
    let possible: Bool?
    let unverified: [String]?
    let penaltyMin: Double?
}

struct Leg: Codable, Identifiable {
    var id: String { "\(type)|\(from ?? "")|\(to ?? "")|\(depart ?? 0)" }
    let type: String // walk, ride, transfer
    let from: String?
    let to: String?
    let metres: Double?
    let seconds: Double?
    let depart: Double?
    let arrive: Double?
    let path: [LatLon]?
    let via: String?
    let entryS: Double?
    // rides
    let mode: String?
    let line: String?
    let color: String?
    let textColor: String?
    let headsign: String? // where the train goes; on the loops (Lines 6, 12) the platform, "Andén 1" / "Andén 2"
    let direction: String? // Metro: what the platform signs and displays say, when not the headsign (Line 9 trunk: "Arganda del Rey")
    let circular: String? // Metro loops: "clockwise" / "anticlockwise"
    let stops: Int?
    let ready: Double? // rides: when you're on the platform, ready to board
    let fromStop: String? // rides: "M:SOL|1" (Metro), "M:PUERTA DE ARGANDA|9B" (a section's own platform), "E:742" (EMT)...
    let toStop: String?
    let kind: String? // frequency, timetable (rides); interchange... (transfers)
    let headway: Double?
    let wait: Double?
    let rideSeconds: Double?
    let live: Bool?
    let liveWait: Double?
    let liveReason: String?
    let also: [String]?
    let carriage: Carriage?
    let backup: Backup?
    let alerts: [LegAlert]?
    let roadworks: [Roadwork]?
    // transfers
    let source: String?
    // walks and changes
    let stepFree: LegStepFree?
    // BiciMAD (a transfer of kind "bike", routing/bicimad.py): the ride's street metres and time, the stations, and the
    // live bikes at the start / free docks at the end (nil when not known). Walks to and from a bike station: its id.
    let bikeMetres: Double?
    let rideS: Double?
    let fromStation: String?
    let toStation: String?
    let bikes: Int?
    let docks: Int?
    let bikeStation: String?

    /// A BiciMAD bike ride.
    var isBike: Bool { type == "transfer" && kind == "bike" }

    var isRide: Bool { type == "ride" }
    /// A ride round one of the loops (Metro 6, 12).
    var isLoop: Bool { circular != nil }
    /// What the platform signs and displays say for this ride: the line's end (`direction`), else the headsign. On the
    /// loops, the display label ("Lucero").
    var signedAs: String? { direction ?? headsign }
    /// On the loops, the platform the ride leaves from ("Andén 1" -> "1"): the direction at every station.
    var loopPlatform: String? {
        guard isLoop, let h = headsign else { return nil }
        return h.split(separator: " ").last.map(String.init)
    }
    /// The EMT stop id of a bus boarding stop ("E:742" -> "742").
    var fromBusStop: String? {
        guard mode == "emt", let s = fromStop, s.hasPrefix("E:") else { return nil }
        return String(s.dropFirst(2))
    }

    /// The station key of a Metro / Metro Ligero boarding stop ("M:SOL|1" -> "SOL"), for its live displays. Where
    /// trains change, a section has its own stop: "M:PUERTA DE ARGANDA|9B" -> "PUERTA DE ARGANDA".
    var fromStationKey: String? { Self.stationKey(fromStop) }
    var toStationKey: String? { Self.stationKey(toStop) }

    /// "M:<station>|<line or section>" (or "ML:...") -> the station; nil for other stops (EMT, Cercanías).
    static func stationKey(_ stop: String?) -> String? {
        guard let s = stop, s.hasPrefix("M:") || s.hasPrefix("ML:"),
              let rest = s.split(separator: ":", maxSplits: 1).last,
              let key = rest.split(separator: "|", maxSplits: 1, omittingEmptySubsequences: false).first, !key.isEmpty
        else { return nil }
        return String(key)
    }
    var durationS: Double { (arrive ?? 0) - (depart ?? 0) }
    var coordinates: [CLLocationCoordinate2D] { (path ?? []).filter { $0.count >= 2 }.map(\.coordinate) }
}

struct Carriage: Codable {
    /// The server's short text, "car 2 of 6 (front)" (English only: the app words it itself, carriageText).
    let label: String?
    let zone: String?
    let car: Int?
    let cars: Int?
    let savingS: Double?
    let target: String?
    let targetName: String?
    let station: String?
    let weak: Bool?
    let weakReason: String?
    /// A station without a walking graph: a likely zone from CRTM's map of exits, no car, no saving.
    let estimated: Bool?
}

struct Backup: Codable {
    let pMiss: Double
    let planned: Double?
    let next: BackupNext?
    let missAt: Double?
    let extraMin: Double?
    let alternative: BackupAlternative?
    let hurry: Hurry?
}

struct BackupNext: Codable {
    let depart: Double?
    let line: String?
    let everyMin: Double?
}

struct BackupAlternative: Codable {
    let summary: String
    let arriveP50: Double
    let savesMin: Double
}

struct Hurry: Codable {
    let at: String
    let pCatch: Double
    let pFast: Double
}

struct LegAlert: Codable, Identifiable {
    var id: String { alertId }
    let alertId: String
    let summary: String?
    let header: String?
    let description: String?
    let url: String?
    let severity: String?
    let start: Double?
    let end: Double?
}

struct Roadwork: Codable, Identifiable {
    let id: String
    let type: String?
    let description: String?
}

struct LegStepFree: Codable {
    let level: String
    let text: String?
}
