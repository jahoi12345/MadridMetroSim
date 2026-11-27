import Foundation

// /api/commute (how saved trips came out day by day), /api/commute/track and /api/reach. Decoded with
// .convertFromSnakeCase.

struct CommuteReport: Decodable {
    let trips: [CommuteTrip]
    let notes: [String]?
    let maxTracked: Int?
    let nTracked: Int?
}

struct CommutePoint: Codable, Hashable {
    let lat: Double
    let lon: Double
    let name: String
}

struct CommuteTrip: Decodable, Identifiable {
    var id: String { key }
    let key: String
    let label: String
    let from: CommutePoint
    let to: CommutePoint
    let tracked: Tracked?
    let state: String?
    let headline: String?
    let message: String?
    let note: String?
    let summary: CommuteSummary?
    let history: [CommuteDay]
}

struct Tracked: Decodable {
    let atTime: String
    let mode: String
    let days: [Int]
}

struct CommuteSummary: Decodable {
    let days: Int?
    let lateDays: Int?
    let hindsight: Hindsight?
}

struct Hindsight: Decodable {
    let sentence: String?
}

struct CommuteDay: Decodable, Identifiable {
    var id: String { "\(date)|\(planId ?? 0)" }
    let date: String
    let planId: Int?
    let status: String // scored, pending, unscorable...
    let summary: String?
    let predicted: Predicted?
    let actualMinutes: Double?
    let late: Bool?
}

struct Predicted: Decodable {
    let p10: Double?
    let p50: Double?
    let p90: Double?
}

/// /api/reach: whole minutes per 200 m cell from an origin, one raster per quantile (the median, then 9 in 10).
struct ReachResponse: Decodable {
    let grid: ReachGrid
    let rasters: [String] // base64 bytes, row 0 the southern edge
    let unreached: Int
    let origin: ReachOrigin
    let max: Double
    let bands: [Double]
    let depart: Double?
    let assumptions: [String]?
}

struct ReachGrid: Decodable {
    let lat0: Double
    let lon0: Double
    let dlat: Double
    let dlon: Double
    let rows: Int
    let cols: Int
}

struct ReachOrigin: Codable, Hashable {
    let lat: Double
    let lon: Double
    let name: String?
    let station: String?
}
