import Foundation

/// A shared live ETA link (the server's api/share.py): `POST /api/share` makes it from an option, and while the trip
/// runs TripSession tells it how the trip is going (`POST /api/share/<token>/progress`): the step under way, every
/// leg's live re-timed times, the ETA, and "missed it". Whoever opens the link sees the trip on a map, where you
/// probably are and when you should arrive. The app is only on the tailnet, so the link only opens there for now.
struct ShareLinkInfo: Codable, Equatable {
    let token: String
    let url: String
    let expiresAt: Double
    let note: String?
}

enum TripShare {
    /// What one progress post says.
    struct Progress: Encodable, Equatable {
        let leg: Int
        let phase: String // leave, walk, wait, ride, change, bike, arrived
        let eta: Double
        let missed: Bool
        let ended: Bool
        /// Per leg of the itinerary: [depart, arrive] as the trip now stands.
        let times: [[Double]]
    }

    /// Post at least this often while the trip runs, and as soon as the step changes or the ETA moves this much.
    static let heartbeatS: Double = 120
    static let etaMoveS: Double = 60
    /// The first walk's first metres are left off the shared map (the server's HIDE_START_M).
    static let hiddenStartM = 200

    // MARK: making the link

    private struct CreateBody: Encodable {
        let itinerary: Itinerary
        let destination: String?
        let source: String
        let start: Double?
    }

    /// The JSON the server gets for an option: the plan's own field names (snake_case), as the plan came.
    static func createBody(_ it: Itinerary, destination: String?, start: Double? = nil) throws -> Data {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        return try e.encode(CreateBody(itinerary: it, destination: destination, source: "app", start: start))
    }

    static func create(_ it: Itinerary, destination: String?, start: Double? = nil) async throws -> ShareLinkInfo {
        let data = try await API.postJSON("/api/share", body: try createBody(it, destination: destination, start: start))
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(ShareLinkInfo.self, from: data)
    }

    // MARK: progress

    /// The trip as it stands at `now`, for the shared link.
    static func progress(_ trip: TripSession, now: Double, missed: Bool = false, ended: Bool = false) -> Progress {
        let n = trip.itinerary.legs.count
        var times = trip.itinerary.legs.map { [$0.depart ?? 0, $0.arrive ?? 0] }
        var seen = Set<Int>()
        // A ride leg runs from its train's departure (the wait before it is spent at its first stop, as the server reads it).
        for s in trip.steps where s.legIndex < n && s.kind != .wait {
            if seen.insert(s.legIndex).inserted { times[s.legIndex][0] = s.start }
            times[s.legIndex][1] = s.end
        }
        let leg: Int, phase: String
        if trip.finished || now >= trip.arriveAt {
            (leg, phase) = (max(0, n - 1), "arrived")
        } else if let i = trip.current {
            let s = trip.steps[i]
            leg = s.legIndex
            switch s.kind {
            case .walk: phase = "walk"
            case .wait: phase = "wait"
            case .ride: phase = "ride"
            case .change: phase = s.leg.isBike ? "bike" : "change"
            }
        } else {
            (leg, phase) = (0, "leave")
        }
        return Progress(leg: leg, phase: phase, eta: trip.arriveAt, missed: missed, ended: ended, times: times)
    }

    /// Is a post due: a new step, the ETA moved, or the heartbeat? (Not for a link that has expired.)
    static func shouldPost(_ trip: TripSession, _ p: Progress, now: Double) -> Bool {
        guard let share = trip.share, share.expiresAt > now else { return false }
        guard let last = trip.lastProgress else { return true }
        if last.payload.phase == "arrived" && p.phase == "arrived" { return false }
        return last.payload.leg != p.leg || last.payload.phase != p.phase || abs(last.payload.eta - p.eta) >= etaMoveS
            || now - last.at >= heartbeatS
    }

    static func postIfDue(_ trip: TripSession, now: Double) {
        let p = progress(trip, now: now)
        guard shouldPost(trip, p, now: now) else { return }
        send(trip, p, now: now)
    }

    /// Post now (missed it, ended), whatever was sent last.
    static func post(_ trip: TripSession, now: Double, missed: Bool = false, ended: Bool = false) {
        guard let share = trip.share, share.expiresAt > now else { return }
        send(trip, progress(trip, now: now, missed: missed, ended: ended), now: now)
    }

    private static func send(_ trip: TripSession, _ p: Progress, now: Double) {
        guard let token = trip.share?.token else { return }
        trip.lastProgress = (now, p) // once per change even if it fails: the heartbeat retries
        Task {
            let e = JSONEncoder()
            e.keyEncodingStrategy = .convertToSnakeCase
            guard let body = try? e.encode(p) else { return }
            _ = try? await API.postJSON("/api/share/\(token)/progress", body: body, timeout: 15)
        }
    }
}

extension API {
    /// POST a JSON body as it is; returns the answer's bytes (status 200 only).
    static func postJSON(_ path: String, body: Data, timeout: TimeInterval = 20) async throws -> Data {
        var comps = URLComponents(url: base.appending(path: path), resolvingAgainstBaseURL: false)!
        comps.queryItems = [URLQueryItem(name: "lang", value: language)]
        var request = URLRequest(url: comps.url!)
        request.httpMethod = "POST"
        request.timeoutInterval = timeout
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }
}
