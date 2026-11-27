import CoreLocation
import Foundation

// The server's JSON, as the app reads it. Coordinates arrive as [lat, lon] pairs.

typealias LatLon = [Double]

extension Array where Element == Double {
    var coordinate: CLLocationCoordinate2D { CLLocationCoordinate2D(latitude: self[0], longitude: self[1]) }
}

// MARK: /api/network

struct Network: Decodable {
    let stations: [Station]
    let lines: [Line]
}

struct Station: Decodable, Identifiable, Hashable {
    let key: String
    let name: String
    let lat: Double
    let lon: Double
    let lines: [String]
    let points: [StationPoint]?
    /// Platform floors (CRTM levels: -2 is two floors below the street).
    let levels: [Int]?
    var id: String { key }
    var coordinate: CLLocationCoordinate2D { CLLocationCoordinate2D(latitude: lat, longitude: lon) }
    var location: CLLocation { CLLocation(latitude: lat, longitude: lon) }
}

struct StationPoint: Decodable, Hashable {
    let line: String
    let lat: Double
    let lon: Double
}

struct Line: Decodable, Identifiable {
    let name: String
    let longName: String?
    let color: String
    let textColor: String?
    let paths: [[LatLon]]
    var id: String { name }
    /// The colour to draw it in on the map: the R (Ópera–Príncipe Pío) is white with blue text, so it's
    /// drawn in its text colour.
    var drawColor: String { color.uppercased() == "#FFFFFF" ? (textColor ?? "#005AA9") : color }

    enum CodingKeys: String, CodingKey {
        case name, color, paths
        case longName = "long_name"
        case textColor = "text_color"
    }
}

// MARK: /api/live

struct LiveResponse: Decodable {
    let polledAt: Double?
    let boards: [Board]
    enum CodingKeys: String, CodingKey {
        case boards
        case polledAt = "polled_at"
    }
}

/// One platform display: the next two trains for one line and direction at one station.
struct Board: Decodable, Hashable {
    let line: String
    let stationKey: String
    let platform: String?
    let destination: String
    let nextMin: Double?
    let followingMin: Double?
    let issuedAt: Double?
    let status: String?
    let nextNow: Double?
    let followingNow: Double?

    enum CodingKeys: String, CodingKey {
        case line, platform, destination, status
        case stationKey = "station_key"
        case nextMin = "next_min"
        case followingMin = "following_min"
        case issuedAt = "issued_at"
        case nextNow = "next_now"
        case followingNow = "following_now"
    }

    static let expireS = 120.0

    /// Minutes to the next two trains at `now` (nil when there's no current prediction). Mirrors the web's
    /// boardTimes: a blank "próximo" leaves the nearest train in "siguiente".
    func times(at now: Double) -> (first: Int?, second: Int?) {
        guard let issuedAt else {
            if status == "arriving" || status == "countdown" { return (nextNow.map { Int($0) }, followingNow.map { Int($0) }) }
            return (nil, nil)
        }
        guard let nearest = nextMin ?? followingMin else { return (nil, nil) }
        let at = issuedAt + nearest * 60
        if now - at > Board.expireS { return (nil, nil) }
        func mins(_ t: Double) -> Int { max(0, Int(((t - now) / 60).rounded())) }
        let second = (nextMin != nil && followingMin != nil) ? mins(issuedAt + followingMin! * 60) : nil
        return (mins(at), second)
    }
}

// MARK: /api/routes and /api/trains

struct RoutesResponse: Decodable {
    let routes: [RouteJSON]
}

struct RouteJSON: Decodable {
    let id: String
    let line: String
    let destination: String
    let circular: Bool
    let stations: [String]
    let cumS: [Double]
    let segments: [[LatLon]]
    let sectionBreaks: [Int]?

    enum CodingKeys: String, CodingKey {
        case id, line, destination, circular, stations, segments
        case cumS = "cum_s"
        case sectionBreaks = "section_breaks"
    }
}

struct TrainsResponse: Decodable {
    let at: Double
    let live: Bool?
    let trains: [TrainEstimate]
}

/// A train's estimated position: `x` seconds of running time from the route's start, approaching
/// station index `nextStation`.
struct TrainEstimate: Decodable {
    let route: String
    let line: String
    let x: Double
    let nextStation: Int
    enum CodingKeys: String, CodingKey {
        case route, line, x
        case nextStation = "next_station"
    }
}

// MARK: /api/places

struct PlacesResponse: Decodable {
    let results: [Place]
}

struct Place: Codable, Hashable, Identifiable {
    let name: String
    let detail: String?
    let lat: Double
    let lon: Double
    let kind: String?
    var id: String { "\(name)|\(lat)|\(lon)" }
    var coordinate: CLLocationCoordinate2D { CLLocationCoordinate2D(latitude: lat, longitude: lon) }
}

// MARK: /api/exits

struct ExitsResponse: Decodable {
    let exits: [StationExit]
}

struct StationExit: Decodable, Hashable, Identifiable {
    let stationKey: String
    let name: String
    let street: String?
    let corner: String?
    let lat: Double
    let lon: Double
    let opens: String?
    let closes: String?
    let access: String?
    let accessCode: String?
    var id: String { "\(stationKey)|\(name)|\(lat)" }
    var coordinate: CLLocationCoordinate2D { CLLocationCoordinate2D(latitude: lat, longitude: lon) }
    var stepFree: Bool { access?.hasPrefix("step-free") == true }

    enum CodingKeys: String, CodingKey {
        case name, street, corner, lat, lon, opens, closes, access
        case stationKey = "station_key"
        case accessCode = "access_code"
    }
}

// MARK: /api/buses (EMT estimates at the stops the server polls)

struct BusesResponse: Decodable {
    let stops: [BusStop]
}

struct BusStop: Decodable {
    let id: String
    let polledAt: Double
    let arrivals: [BusArrival]
}

struct BusArrival: Decodable {
    let line: String
    let etaS: Double
}
