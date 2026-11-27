import CoreLocation
import MapKit

/// Live train positions between the server's estimates — a port of the web's trains/trainLayer.js.
///
/// `/api/trains` gives each train as a "time coordinate" x along a route (seconds of running time from its
/// start). Between estimates a train advances at running speed but never past the station it's
/// approaching; it runs faster or slower (within limits) to catch up with each new estimate instead of
/// jumping, and stands at each station for the first `dwellS` seconds of the next segment. A train missing
/// from a snapshot is dead-reckoned until an estimate picks it up again or `deadReckonS` passes; past the
/// last board it runs on to the terminus and is retired there. Where trains change (the section breaks of Lines 7, 9
/// and 10) a run ends the same way: the server reports the train again on the other direction's route as it leaves.
final class TrainSim {
    struct Route {
        let id: String
        let line: String
        let destination: String
        let circular: Bool
        let stations: [String]
        let sectionBreaks: [Int]
        let cumS: [Double]
        let segments: [[MKMapPoint]]
        let segLens: [[Double]]
        let stationPoints: [MKMapPoint?]
        var total: Double { cumS.last ?? 0 }
    }

    struct Marker {
        var route: String
        var d0: Double
        var at: Double
        var next: Int
        var xDisp: Double
        var missedAt: Double?
        var drFrom: Double?
    }

    struct Position: Identifiable {
        let id: Int
        let line: String
        let destination: String
        let point: MKMapPoint
        let heading: Double? // radians, map-north up, clockwise; nil while standing
        /// The station it's approaching (key) and the running time to it.
        let nextStation: String
        let etaS: Double
    }

    static let matchMaxS = 180.0
    static let deadReckonS = 240.0
    static let rematchMaxS = 300.0
    static let dwellS = 20.0
    static let catchupS = 45.0
    static let maxRate = 2.5
    static let jumpS = 240.0
    static let headingAheadS = 20.0

    private(set) var routes: [String: Route] = [:]
    private(set) var markers: [Int: Marker] = [:]
    private var nextId = 1
    private var appliedAt: Double?
    private var snapshot: TrainsResponse?
    private var clockOffset = 0.0

    var hasRoutes: Bool { !routes.isEmpty }

    func load(routes json: [RouteJSON], stations: [String: Station]) {
        var out: [String: Route] = [:]
        for r in json {
            let segs = r.segments.map { $0.map { MKMapPoint($0.coordinate) } }
            let lens = segs.map { seg -> [Double] in
                var acc = [0.0]
                for k in 1..<max(1, seg.count) { acc.append(acc[k - 1] + seg[k - 1].distance(to: seg[k])) }
                return acc
            }
            out[r.id] = Route(id: r.id, line: r.line, destination: r.destination, circular: r.circular,
                              stations: r.stations, sectionBreaks: r.sectionBreaks ?? [], cumS: r.cumS,
                              segments: segs, segLens: lens,
                              stationPoints: r.stations.map { stations[$0].map { MKMapPoint($0.coordinate) } })
        }
        routes = out
    }

    func receive(_ snap: TrainsResponse) {
        clockOffset = snap.at - Date().timeIntervalSince1970
        snapshot = snap
    }

    /// The server's clock, which estimates are timed against.
    var now: Double { Date().timeIntervalSince1970 + clockOffset }

    // MARK: geometry

    private func wrap(_ r: Route, _ x: Double) -> Double {
        r.circular ? (x.truncatingRemainder(dividingBy: r.total) + r.total).truncatingRemainder(dividingBy: r.total)
            : min(max(x, 0), r.total)
    }

    /// Index i >= 1 of the station a train at x is approaching (cumS[i-1] <= x <= cumS[i]).
    private func segIndex(_ r: Route, _ x: Double) -> Int {
        var lo = 1, hi = r.cumS.count - 1
        while lo < hi {
            let mid = (lo + hi) / 2
            if r.cumS[mid] < x { lo = mid + 1 } else { hi = mid }
        }
        return lo
    }

    /// How far along segment i (0...1) a train at x has moved: it stands at the previous station first.
    private func segFraction(_ r: Route, _ x: Double, _ i: Int) -> Double {
        let a = r.cumS[i - 1], run = r.cumS[i] - a
        if run <= 0 { return 1 }
        let dwell = min(Self.dwellS, run * 0.35)
        return min(1, max(0, (x - a - dwell) / (run - dwell)))
    }

    private func point(_ r: Route, _ xIn: Double) -> MKMapPoint? {
        guard r.cumS.count >= 2 else { return nil }
        let x = wrap(r, xIn)
        let i = segIndex(r, x)
        let f = segFraction(r, x, i)
        guard i - 1 < r.segments.count, r.segments[i - 1].count >= 2 else {
            guard let a = r.stationPoints[i - 1], let b = r.stationPoints[i] else { return nil }
            return MKMapPoint(x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f)
        }
        let seg = r.segments[i - 1], lens = r.segLens[i - 1]
        let target = f * (lens.last ?? 0)
        var k = 1
        while k < lens.count - 1 && lens[k] < target { k += 1 }
        let span = lens[k] - lens[k - 1], g = span > 0 ? (target - lens[k - 1]) / span : 0
        return MKMapPoint(x: seg[k - 1].x + (seg[k].x - seg[k - 1].x) * g, y: seg[k - 1].y + (seg[k].y - seg[k - 1].y) * g)
    }

    // MARK: snapshots -> markers

    private func circDelta(_ r: Route, _ from: Double, _ to: Double) -> Double {
        var d = to - from
        if r.circular {
            d = (d.truncatingRemainder(dividingBy: r.total) + r.total).truncatingRemainder(dividingBy: r.total)
            if d > r.total / 2 { d -= r.total }
        }
        return d
    }

    private func targetX(_ m: Marker, _ tau: Double) -> Double {
        let r = routes[m.route]!
        if let missedAt = m.missedAt, let drFrom = m.drFrom {
            let x = drFrom + max(0, tau - missedAt)
            return r.circular ? x : min(x, runEnd(r, m))
        }
        return r.cumS[m.next] - max(0, m.d0 - max(0, tau - m.at))
    }

    /// Where a train's run ends on a linear route: the first section break at or after the station it was last seen
    /// approaching (trains change there: Estadio Metropolitano, Puerta de Arganda, Tres Olivos), else the terminus.
    static func runEndIndex(_ r: Route, next: Int) -> Int {
        r.sectionBreaks.sorted().first { $0 >= next } ?? (r.cumS.count - 1)
    }
    private func runEnd(_ r: Route, _ m: Marker) -> Double { r.cumS[min(Self.runEndIndex(r, next: m.next), r.cumS.count - 1)] }

    /// Past the last station with a board before the end of its run: no estimate can pick the train up again.
    private func pastLastBoard(_ r: Route, _ m: Marker, _ x: Double) -> Bool {
        let e = min(Self.runEndIndex(r, next: m.next), r.cumS.count - 1)
        return !r.circular && e >= 1 && x > r.cumS[e - 1]
    }

    private func state(_ r: Route, _ t: TrainEstimate, _ at: Double) -> (d0: Double, at: Double, next: Int) {
        let next = min(max(t.nextStation, 0), r.cumS.count - 1)
        var d0 = r.cumS[next] - t.x
        if d0 < 0 && r.circular { d0 += r.total }
        return (max(0, d0), at, next)
    }

    private func apply(_ snap: TrainsResponse) {
        if appliedAt == snap.at { return }
        appliedAt = snap.at
        var byRoute: [String: [TrainEstimate]] = [:]
        for t in snap.trains where routes[t.route] != nil { byRoute[t.route, default: []].append(t) }
        var unmatched = Set(markers.keys)
        for (rid, list) in byRoute {
            let r = routes[rid]!
            let existing = markers.filter { $0.value.route == rid && !($0.value.missedAt != nil && pastLastBoard(r, $0.value, $0.value.xDisp)) }
            var pairs: [(Double, Int, Int)] = []
            for (ti, t) in list.enumerated() {
                for (id, m) in existing {
                    let d = abs(circDelta(r, m.xDisp, t.x))
                    if d <= (m.missedAt != nil ? Self.rematchMaxS : Self.matchMaxS) { pairs.append((d, ti, id)) }
                }
            }
            pairs.sort { $0.0 < $1.0 }
            var usedT = Set<Int>(), usedM = Set<Int>()
            for (_, ti, id) in pairs where !usedT.contains(ti) && !usedM.contains(id) {
                usedT.insert(ti); usedM.insert(id); unmatched.remove(id)
                let s = state(r, list[ti], snap.at)
                markers[id]?.d0 = s.d0; markers[id]?.at = s.at; markers[id]?.next = s.next
                markers[id]?.missedAt = nil; markers[id]?.drFrom = nil
            }
            for (ti, t) in list.enumerated() where !usedT.contains(ti) {
                let s = state(r, t, snap.at)
                markers[nextId] = Marker(route: rid, d0: s.d0, at: s.at, next: s.next, xDisp: t.x)
                nextId += 1
            }
        }
        for id in unmatched {
            guard var m = markers[id], let r = routes[m.route] else { continue }
            if m.missedAt == nil { m.drFrom = targetX(m, snap.at); m.missedAt = snap.at; markers[id] = m }
            if snap.at - m.missedAt! >= Self.deadReckonS && !pastLastBoard(r, m, targetX(m, snap.at)) { markers[id] = nil }
        }
    }

    /// A line's routes (one per direction, in a stable order).
    func routes(for line: String) -> [Route] {
        routes.values.filter { $0.line == line }.sorted { $0.id < $1.id }
    }

    /// Where a line's trains are now, as a station position along their route: 2.5 is halfway between the
    /// route's third and fourth stations. For the line diagram; the map's loop moves them.
    func diagramPositions(line: String) -> [(id: Int, route: String, at: Double)] {
        markers.compactMap { id, m in
            guard let r = routes[m.route], r.line == line, r.cumS.count >= 2 else { return nil }
            let x = wrap(r, m.xDisp)
            let i = segIndex(r, x)
            return (id, m.route, Double(i - 1) + segFraction(r, x, i))
        }
    }

    /// Advance every train by `dt` seconds and return where they are now.
    func step(dt: Double) -> [Position] {
        guard let snap = snapshot, hasRoutes else { return [] }
        apply(snap)
        let tau = now
        var out: [Position] = []
        out.reserveCapacity(markers.count)
        for (id, var m) in markers {
            guard let r = routes[m.route] else { markers[id] = nil; continue }
            let target = targetX(m, tau)
            let err = circDelta(r, m.xDisp, target)
            if abs(err) > Self.jumpS {
                m.xDisp = target
            } else {
                // Run at normal speed, faster when behind the estimate, slower (down to a stop) when ahead.
                m.xDisp += min(Self.maxRate, max(0, 1 + err / Self.catchupS)) * dt
                // Never past the station it's estimated to be approaching (a dead-reckoned train runs on).
                let cap: Double? = m.missedAt == nil ? r.cumS[m.next] : (r.circular ? nil : runEnd(r, m))
                if let cap, circDelta(r, m.xDisp, cap) < 0 { m.xDisp = cap }
            }
            if m.missedAt != nil && !r.circular && m.xDisp >= runEnd(r, m) { markers[id] = nil; continue }
            markers[id] = m
            guard let p = point(r, m.xDisp) else { continue }
            var heading: Double?
            if let ahead = point(r, m.xDisp + Self.headingAheadS), ahead.distance(to: p) > 1 {
                heading = atan2(ahead.x - p.x, -(ahead.y - p.y)) // map points grow southwards
            }
            let xw = wrap(r, m.xDisp), i = segIndex(r, xw)
            out.append(Position(id: id, line: r.line, destination: r.destination, point: p, heading: heading,
                                nextStation: r.stations[min(i, r.stations.count - 1)], etaS: max(0, r.cumS[i] - xw)))
        }
        return out
    }
}
