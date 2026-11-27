import Foundation
import Testing
@testable import MadridMetro

// The app's own logic, without the server: platform display countdowns, a plan turned into trip steps, re-timing
// from the live displays, a missed train, and the small helpers the sheets use.

private func plan() throws -> PlanResponse {
    let url = try #require(Bundle(for: Marker.self).url(forResource: "plan_sol_nuevos", withExtension: "json"))
    let d = JSONDecoder()
    d.keyDecodingStrategy = .convertFromSnakeCase
    return try d.decode(PlanResponse.self, from: Data(contentsOf: url))
}
private final class Marker {}

private func board(line: String, station: String, dest: String, issued: Double?, next: Double?, following: Double?,
                   status: String? = "countdown", nextNow: Double? = nil) -> Board {
    let json: [String: Any?] = [
        "line": line, "station_key": station, "platform": "1", "destination": dest, "next_min": next,
        "following_min": following, "issued_at": issued, "status": status, "next_now": nextNow, "following_now": nil,
    ]
    let data = try! JSONSerialization.data(withJSONObject: json.mapValues { $0 ?? NSNull() })
    return try! JSONDecoder().decode(Board.self, from: data)
}

@Suite("Platform displays")
struct BoardTests {
    @Test func countsDownFromIssue() {
        let b = board(line: "1", station: "SOL", dest: "Valdecarros", issued: 1000, next: 3, following: 7)
        let t = b.times(at: 1000 + 60)
        #expect(t.first == 2)
        #expect(t.second == 6)
    }

    @Test func blankProximoMeansSiguienteIsNearest() {
        let b = board(line: "1", station: "SOL", dest: "Valdecarros", issued: 1000, next: nil, following: 4)
        let t = b.times(at: 1000)
        #expect(t.first == 4)
        #expect(t.second == nil)
    }

    @Test func expiresTwoMinutesAfterTheTrain() {
        let b = board(line: "1", station: "SOL", dest: "Valdecarros", issued: 1000, next: 1, following: nil)
        #expect(b.times(at: 1000 + 60 + 119).first == 0)
        #expect(b.times(at: 1000 + 60 + 121).first == nil)
    }

    @Test func noIssueTimeUsesLiveMinutes() {
        let b = board(line: "1", station: "SOL", dest: "Valdecarros", issued: nil, next: nil, following: nil, status: "arriving", nextNow: 0)
        #expect(b.times(at: 0).first == 0)
    }
}

@Suite("Trips")
@MainActor
struct TripTests {
    @Test func planBecomesSteps() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let kinds = trip.steps.map(\.kind)
        // walk, (wait), ride L1, change, (wait), ride L10, walk
        #expect(kinds.first == .walk)
        #expect(kinds.last == .walk)
        #expect(kinds.filter { $0 == .ride }.count == 2)
        #expect(kinds.contains(.change))
        // Steps run back to back.
        for (a, b) in zip(trip.steps, trip.steps.dropFirst()) { #expect(abs(a.end - b.start) < 1) }
        #expect(abs(trip.leaveAt - it.planned.depart) < 1)
    }

    @Test func liveDisplayRetimesTheNextRide() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let planned = trip.steps[r].start
        // Line 1 at Sol shows a train two minutes after the planned one.
        model.boardsByStation["SOL"] = [board(line: "1", station: "SOL", dest: "Pinar de Chamartín", issued: planned - 60, next: 3, following: 8)]
        trip.update(now: trip.leaveAt, model: model)
        #expect(abs(trip.steps[r].start - (planned + 120)) < 1)
        #expect(trip.steps[r].live)
        // Everything after it moves with it.
        #expect(abs(trip.arriveAt - (it.legs.last!.arrive! + 120)) < 1)
    }

    @Test func missedTrainRollsOnToTheNext() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let gone = trip.steps[r].start
        trip.missed(now: gone + 10, model: model)
        // No display: a headway later.
        let headway = trip.steps[r].leg.headway ?? 300
        #expect(trip.steps[r].start >= gone + headway - 1)
    }

    @Test func missedTrainStaysMissedWhileTheDisplayStillListsIt() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let gone = trip.steps[r].start
        // The display (polled before it left) still shows that train, then one 4 min later.
        model.boardsByStation["SOL"] = [board(line: "1", station: "SOL", dest: "Pinar de Chamartín", issued: gone - 60, next: 1, following: 5)]
        trip.missed(now: gone + 10, model: model)
        trip.update(now: gone + 15, model: model)
        #expect(abs(trip.steps[r].start - (gone + 240)) < 1) // the next one, not the one that left
    }

    @Test func boardedRideIsNotMovedWhenTheDisplayDropsIt() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let start = trip.steps[r].start
        // Just after it left, the display shows only the next train.
        model.boardsByStation["SOL"] = [board(line: "1", station: "SOL", dest: "Pinar de Chamartín", issued: start + 5, next: 4, following: 8)]
        trip.update(now: start + 10, model: model)
        #expect(abs(trip.steps[r].start - start) < 1)
        #expect(trip.current.map { trip.steps[$0].kind } == .ride)
    }

    @Test func noStepChangesBeforeLeaving() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        trip.update(now: trip.leaveAt - 300, model: model)
        let v = trip.stepVersion
        trip.update(now: trip.leaveAt - 295, model: model)
        trip.update(now: trip.leaveAt - 290, model: model)
        #expect(trip.stepVersion == v) // no haptic every 5 s
        #expect(trip.current == nil)
    }

    @Test func busRideRetimesFromEMTEstimates() throws {
        // A one-bus trip, built by hand: walk to stop 742, NC1 to Cuatro Caminos, walk.
        let json = """
        {"legs":[{"type":"walk","from":"Start","to":"Jardines De Sabatini","depart":1000,"arrive":1300},
                 {"type":"ride","mode":"emt","line":"NC1","from_stop":"E:742","from":"Jardines De Sabatini","to":"Cuatro Caminos",
                  "headsign":"Cuatro Caminos","stops":9,"ready":1300,"depart":1500,"arrive":2500,"kind":"frequency","headway":2100},
                 {"type":"walk","from":"Cuatro Caminos","to":"Destination","depart":2500,"arrive":2800}],
         "summary":"NC1","planned":{"depart":1000,"arrive":2800,"minutes":30}}
        """
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let it = try d.decode(Itinerary.self, from: Data(json.utf8))
        let trip = TripSession(itinerary: it, destination: "Cuatro Caminos")
        let model = AppModel()
        #expect(trip.hasBusAhead(now: 1000))
        // EMT says the NC1 reaches stop 742 at 1400 + 260 = 1660 (planned 1500).
        let stops = try d.decode(BusesResponse.self, from: Data("""
            {"stops":[{"id":"742","polled_at":1400,"arrivals":[{"line":"NC1","eta_s":260},{"line":"N24","eta_s":30}]}]}
            """.utf8))
        model.busStops = Dictionary(uniqueKeysWithValues: stops.stops.map { ($0.id, $0) })
        trip.update(now: 1000, model: model)
        let r = try #require(trip.nextRide(after: 1000))
        #expect(abs(trip.steps[r].start - 1660) < 1)
        #expect(trip.steps[r].live)
    }

    @Test func savedTripComesBackRetimed() throws {
        TripSession.savedName = "trip-test.json" // not the app's own saved trip
        defer { TripSession.savedName = "trip.json" }
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        trip.missed(now: trip.steps[r].start + 10, model: model)
        trip.save()
        let back = try #require(TripSession.restore(now: trip.leaveAt))
        #expect(back.destination == "Nuevos Ministerios")
        #expect(abs(back.steps[r].start - trip.steps[r].start) < 1)
        #expect(abs(back.steps[r - 1].end - back.steps[r].start) < 1) // the wait still ends when the train comes
        #expect(abs(back.arriveAt - trip.arriveAt) < 1)
        TripSession.clearSaved()
        #expect(TripSession.restore(now: trip.leaveAt) == nil)
    }

    @Test func waitsStayInStepWhenAnEarlierRideIsMissed() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let rides = trip.steps.indices.filter { trip.steps[$0].kind == .ride }
        try #require(rides.count == 2)
        // Ride 2 (Line 10 at Tribunal) is shown 3 min later than planned; then you miss ride 1.
        let r2 = trip.steps[rides[1]].start
        model.boardsByStation["TRIBUNAL"] = [board(line: "10", station: "TRIBUNAL", dest: "Hospital Infanta Sofía",
                                                   issued: r2 - 60, next: 4, following: 9)]
        // Ride 1 has left (you're on it, or so the trip thinks), so ride 2 is the one being re-timed.
        let gone = trip.steps[rides[0]].start
        trip.update(now: gone + 40, model: model)
        #expect(abs(trip.steps[rides[1]].start - (r2 + 180)) < 1)
        #expect(trip.steps[rides[1]].live)
        trip.missed(now: gone + 45, model: model)
        for (i, s) in trip.steps.enumerated() where s.kind == .wait && i + 1 < trip.steps.count {
            #expect(abs(s.end - trip.steps[i + 1].start) < 1)
        }
        #expect(!trip.steps[rides[1]].live) // its display's time was for the train before
    }

    @Test func movedTrainIsNoticedOnceItMovesTwoMinutes() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let planned = trip.steps[r].start
        let now = trip.leaveAt - 600
        model.boardsByStation["SOL"] = [board(line: "1", station: "SOL", dest: "Pinar de Chamartín", issued: planned - 120, next: 2, following: 6)]
        trip.update(now: now, model: model)
        #expect(abs(trip.steps[r].start - planned) < 1)
        // The display now shows it 3 minutes later.
        model.boardsByStation["SOL"] = [board(line: "1", station: "SOL", dest: "Pinar de Chamartín", issued: planned - 120, next: 5, following: 9)]
        trip.update(now: now + 5, model: model)
        #expect(abs(trip.steps[r].start - (planned + 180)) < 1)
    }

    @Test func everyRideHasAWaitBeforeIt() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        for (i, s) in trip.steps.enumerated() where s.kind == .ride {
            #expect(i > 0 && trip.steps[i - 1].kind == .wait)
        }
    }

    @Test func stopsLeftCountsDown() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let ride = try #require(trip.steps.first { $0.kind == .ride })
        let stops = ride.leg.stops ?? 1
        #expect(trip.stopsLeft(ride, now: ride.start) == stops)
        #expect(trip.stopsLeft(ride, now: ride.end - 1) == 1)
    }

    @Test func alertsCoverTheThreeMoments() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let alerts = TripAlerts.alerts(for: trip, now: trip.leaveAt - 600)
        #expect(alerts.contains { $0.id == "trip.leave" && $0.sound == "leave.caf" })
        #expect(alerts.filter { $0.sound == "arriving.caf" }.count == 2)
        #expect(alerts.filter { $0.sound == "stopnext.caf" }.count == 2)
        #expect(!TripAlerts.differ(alerts, alerts))
    }
}

@Suite("Helpers")
@MainActor
struct HelperTests {
    @Test func prefsSendOnlyWhatDiffers() {
        #expect(RoutePrefs().params.isEmpty)
        var p = RoutePrefs()
        p.avoidBus = true
        p.avoidCercanias = true
        p.walkSpeed = 1.6
        #expect(p.params["avoid"] == "bus,cercanias")
        #expect(p.params["walk_speed"] == "1.60")
    }

    @Test func platformDepth() {
        #expect(MadridMetro.platformDepth([]) == nil)
        #expect(MadridMetro.platformDepth([0]) == nil) // "not recorded", not street level
        #expect(MadridMetro.platformDepth([-2])?.contains("2") == true)
        #expect(MadridMetro.platformDepth([1]) != nil)
    }

    @Test func lineOrder() {
        let sorted = ["ML1", "10", "R", "2", "1"].sorted(by: MadridMetro.lineOrder)
        #expect(sorted == ["1", "2", "10", "R", "ML1"])
    }

    @Test func walkingMinutes() {
        #expect(walkMinutes(10) == 1)
        #expect(walkMinutes(1000) == 16) // 1.25 detour at 1.3 m/s
    }

    @Test func stationKeyFromStop() throws {
        let it = try #require(try plan().itineraries.first)
        #expect(it.rides.first?.fromStationKey == "SOL")
    }
}

// Plans from the 2026-11-11 planner: Lines 7, 9 and 10 split where trains change (two rides, a change between),
// `direction` (what the platform signs say) and `circular` (the loops), section stops ("M:PUERTA DE ARGANDA|9B").
// Vicálvaro -> Rivas Urbanizaciones (9 -> 9B), Oporto -> Legazpi (Line 6, Andén 1), Barrio del Puerto -> Estadio
// Metropolitano (7, getting off at the 7b platform).
private func sectionPlans() throws -> [Itinerary] {
    let url = try #require(Bundle(for: Marker.self).url(forResource: "plan_sections", withExtension: "json"))
    let d = JSONDecoder()
    d.keyDecodingStrategy = .convertFromSnakeCase
    return try d.decode(PlanResponse.self, from: Data(contentsOf: url)).itineraries
}

private func platformBoard(line: String, station: String, platform: String?, dest: String, issued: Double, next: Double) -> Board {
    let json: [String: Any] = ["line": line, "station_key": station, "platform": platform ?? NSNull(), "destination": dest,
                               "next_min": next, "following_min": NSNull(), "issued_at": issued, "status": "countdown"]
    return try! JSONDecoder().decode(Board.self, from: JSONSerialization.data(withJSONObject: json))
}

@Suite("Sections and loops")
@MainActor
struct SectionTests {
    @Test func decodesDirectionCircularAndCarriageLabel() throws {
        let its = try sectionPlans()
        let nine = its[0].rides
        #expect(nine.count == 2)
        #expect(nine[0].headsign == "Puerta de Arganda")
        #expect(nine[0].direction == "Arganda del Rey")
        #expect(nine[0].signedAs == "Arganda del Rey")
        #expect(nine[1].direction == nil && nine[1].signedAs == "Arganda del Rey")
        let six = try #require(its[1].firstRide)
        #expect(six.headsign == "Andén 1" && six.direction == "Lucero" && six.circular == "anticlockwise")
        #expect(six.isLoop && six.loopPlatform == "1")
        #expect(six.carriage?.label == "car 2 of 6 (front)")
        #expect(six.carriage?.weak == false)
        #expect(!nine[0].isLoop && nine[0].loopPlatform == nil)
    }

    @Test func sectionStopsKeepTheStation() throws {
        #expect(Leg.stationKey("M:PUERTA DE ARGANDA|9B") == "PUERTA DE ARGANDA")
        #expect(Leg.stationKey("M:ESTADIO METROPOLITANO|7b") == "ESTADIO METROPOLITANO")
        #expect(Leg.stationKey("M:SOL|1") == "SOL")
        #expect(Leg.stationKey("ML:COLONIA JARDIN|ML2") == "COLONIA JARDIN")
        #expect(Leg.stationKey("M:SOL") == "SOL")
        #expect(Leg.stationKey("E:742") == nil)
        #expect(Leg.stationKey("C:18000") == nil)
        #expect(Leg.stationKey("M:|9") == nil)
        let its = try sectionPlans()
        #expect(its[0].rides[1].fromStationKey == "PUERTA DE ARGANDA")
        #expect(its[2].firstRide?.toStationKey == "ESTADIO METROPOLITANO")
    }

    @Test func sameLineChangeIsChangingTrains() throws {
        let its = try sectionPlans()
        let i = try #require(its[0].legs.firstIndex { $0.type == "transfer" })
        #expect(its[0].changesTrainsOnly(at: i))
        #expect(!its[0].changesTrainsOnly(at: 0)) // a walk
        let trip = TripSession(itinerary: its[0], destination: "Rivas")
        let c = try #require(trip.steps.firstIndex { $0.kind == .change })
        #expect(trip.changesTrainsOnly(c))
        // Sol -> Tribunal -> Nuevos Ministerios changes lines (1 -> 10).
        let other = try #require(try plan().itineraries.first)
        let j = try #require(other.legs.firstIndex { $0.type == "transfer" })
        #expect(!other.changesTrainsOnly(at: j))
        // The step shows "Change trains here".
        trip.update(now: trip.steps[c].start + 1, model: AppModel())
        let state = trip.contentState(now: trip.steps[c].start + 1)
        #expect(state.kind == "change")
        #expect(state.title == "Change trains here")
    }

    @Test func trunkRideMatchesTheSignedDirection() throws {
        let it = try sectionPlans()[0]
        let trip = TripSession(itinerary: it, destination: "Rivas")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let planned = trip.steps[r].start
        // Vicálvaro's displays say "Arganda del Rey" (the line's end), never the train's "Puerta de Arganda"; the other
        // platform's "Paco de Lucía" must not count.
        model.boardsByStation["VICALVARO"] = [
            platformBoard(line: "9", station: "VICALVARO", platform: "1", dest: "Paco de Lucía", issued: planned - 60, next: 1),
            platformBoard(line: "9", station: "VICALVARO", platform: "2", dest: "Arganda del Rey", issued: planned - 60, next: 4),
        ]
        trip.update(now: trip.leaveAt - 300, model: model)
        #expect(abs(trip.steps[r].start - (planned + 180)) < 1)
        #expect(trip.steps[r].live)
    }

    @Test func loopRideMatchesByPlatform() throws {
        let it = try sectionPlans()[1]
        let trip = TripSession(itinerary: it, destination: "Legazpi")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let planned = trip.steps[r].start
        // Platform 2 (Laguna) has a train sooner; Andén 1 is platform 1 whatever its label says.
        model.boardsByStation["OPORTO"] = [
            platformBoard(line: "6", station: "OPORTO", platform: "2", dest: "Laguna", issued: planned - 60, next: 2),
            platformBoard(line: "6", station: "OPORTO", platform: "1", dest: "Laguna", issued: planned - 60, next: 5),
        ]
        trip.update(now: trip.leaveAt - 300, model: model)
        #expect(abs(trip.steps[r].start - (planned + 240)) < 1)
        // A display without a platform falls back to the label the leg gives (Lucero).
        model.boardsByStation["OPORTO"] = [
            platformBoard(line: "6", station: "OPORTO", platform: nil, dest: "Laguna", issued: planned - 60, next: 2),
            platformBoard(line: "6", station: "OPORTO", platform: nil, dest: "Lucero", issued: planned - 60, next: 3),
        ]
        trip.update(now: trip.leaveAt - 290, model: model)
        #expect(abs(trip.steps[r].start - (planned + 120)) < 1)
    }

    @Test func loopWordingNamesThePlatform() throws {
        let it = try sectionPlans()[1]
        let trip = TripSession(itinerary: it, destination: "Legazpi")
        let w = try #require(trip.steps.firstIndex { $0.kind == .wait })
        trip.update(now: trip.steps[w].start + 1, model: AppModel())
        let state = trip.contentState(now: trip.steps[w].start + 1)
        #expect(state.kind == "wait")
        #expect(state.title.contains("Andén 1"))
        #expect(!state.title.contains(" to "))
        #expect(state.detail.contains("Lucero"))
        #expect(rideWay(it.firstRide!).contains("anticlockwise"))
    }
}

@Suite("Shared live ETA and BiciMAD")
@MainActor
struct ShareAndBikeTests {
    private func info(expires: Double) -> ShareLinkInfo {
        ShareLinkInfo(token: "tok", url: "https://example.ts.net/static/share.html?t=tok", expiresAt: expires, note: nil)
    }

    @Test func progressFollowsTheTrip() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let before = TripShare.progress(trip, now: trip.leaveAt - 60)
        #expect(before.phase == "leave" && before.leg == 0)
        #expect(before.times.count == it.legs.count)
        #expect(abs(before.times[0][0] - it.legs[0].depart!) < 1 && abs(before.eta - trip.arriveAt) < 1)
        // On the platform for the first ride: its wait, on that ride's leg.
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let model = AppModel()
        trip.update(now: trip.steps[r - 1].start + 1, model: model)
        let waiting = TripShare.progress(trip, now: trip.steps[r - 1].start + 1)
        #expect(waiting.phase == "wait" && waiting.leg == trip.steps[r].legIndex)
        #expect(it.legs[waiting.leg].type == "ride")
        // Missed it: the ride and everything after it are later, and the post says so.
        let gone = trip.steps[r].start
        trip.missed(now: gone + 10, model: model)
        let after = TripShare.progress(trip, now: gone + 10, missed: true)
        #expect(after.missed && after.times[trip.steps[r].legIndex][0] > gone + 30)
        #expect(after.eta > before.eta + 30)
        let done = TripShare.progress(trip, now: trip.arriveAt + 1)
        #expect(done.phase == "arrived")
    }

    @Test func postsOnChangesAndHeartbeatOnly() throws {
        let it = try #require(try plan().itineraries.first)
        let trip = TripSession(itinerary: it, destination: "Nuevos Ministerios")
        let now = trip.leaveAt - 60
        let p = TripShare.progress(trip, now: now)
        #expect(!TripShare.shouldPost(trip, p, now: now)) // not shared
        trip.share = info(expires: now + 3600)
        #expect(TripShare.shouldPost(trip, p, now: now))
        trip.lastProgress = (now, p)
        #expect(!TripShare.shouldPost(trip, p, now: now + 30))
        #expect(TripShare.shouldPost(trip, p, now: now + TripShare.heartbeatS + 1))
        let moved = TripShare.Progress(leg: p.leg, phase: p.phase, eta: p.eta + 90, missed: false, ended: false, times: p.times)
        #expect(TripShare.shouldPost(trip, moved, now: now + 30))
        trip.share = info(expires: now - 1)
        #expect(!TripShare.shouldPost(trip, moved, now: now + 30)) // expired link
    }

    @Test func shareBodyUsesThePlansFieldNames() throws {
        let it = try #require(try plan().itineraries.first)
        let data = try TripShare.createBody(it, destination: "Nuevos Ministerios")
        let obj = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(obj["source"] as? String == "app" && obj["destination"] as? String == "Nuevos Ministerios")
        let legs = try #require((obj["itinerary"] as? [String: Any])?["legs"] as? [[String: Any]])
        let ride = try #require(legs.first { $0["type"] as? String == "ride" })
        #expect(ride["from_stop"] is String && ride["text_color"] is String && ride["depart"] is Double)
        #expect(ride["fromStop"] == nil)
    }

    @Test func longCountdownShowsTheTime() {
        #expect(countdownText(seconds: 30, kind: "leave", at: 0) == "30 s")
        #expect(countdownText(seconds: 600, kind: "leave", at: 0) == "10 min")
        let at = Date(timeIntervalSince1970: 1_800_000_000)
        let t = at.formatted(date: .omitted, time: .shortened)
        #expect(countdownText(seconds: 623 * 60, kind: "leave", at: at.timeIntervalSince1970) == "Leaves at \(t)")
        #expect(countdownText(seconds: 2 * 3600, kind: "ride", at: at.timeIntervalSince1970) == "At \(t)")
    }

    @Test func oldSavedPrefsStillLoad() throws {
        let old = #"{"walkSpeed":1.6,"fewerChanges":true,"lessWalking":false,"avoidBus":false,"avoidCercanias":false,"stepFree":false}"#
        let p = try JSONDecoder().decode(RoutePrefs.self, from: Data(old.utf8))
        #expect(p.walkSpeed == 1.6 && p.fewerChanges && !p.bicimad)
        #expect(p.params["bicimad"] == nil)
        var q = RoutePrefs()
        q.bicimad = true
        #expect(q.params["bicimad"] == "true" && !q.isDefault)
        let back = try JSONDecoder().decode(RoutePrefs.self, from: JSONEncoder().encode(q))
        #expect(back == q)
    }

    @Test func bikeLegsBecomeSteps() throws {
        let json = """
        {"legs":[{"type":"walk","from":"Start","to":"33 - Puerta del Sol","depart":1000,"arrive":1060,"bike_station":"33"},
                 {"type":"transfer","kind":"bike","mode":"bicimad","from":"33 - Puerta del Sol","to":"149 - Plaza de Quito",
                  "from_station":"33","to_station":"149","metres":0,"bike_metres":4233,"seconds":1362,"ride_s":1242,
                  "bikes":3,"docks":12,"depart":1060,"arrive":2422},
                 {"type":"walk","from":"149 - Plaza de Quito","to":"Destination","depart":2422,"arrive":2876}],
         "summary":"BiciMAD","planned":{"depart":1000,"arrive":2876,"minutes":31.3},"bike":{"availability":"live","at":990},
         "warnings":["Only 1 bike at BiciMAD 33 - Puerta del Sol right now"]}
        """
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let it = try d.decode(Itinerary.self, from: Data(json.utf8))
        #expect(it.legs[1].isBike && it.legs[1].bikeMetres == 4233 && it.legs[1].bikes == 3)
        #expect(it.bike?.availability == "live" && it.warnings?.count == 1)
        let trip = TripSession(itinerary: it, destination: "Bernabéu")
        #expect(trip.steps.map(\.kind) == [.walk, .change, .walk])
        trip.update(now: 1500, model: AppModel())
        #expect(trip.contentState(now: 1500).kind == "bike")
        #expect(TripShare.progress(trip, now: 1500).phase == "bike")
    }
}

// Where trains change, each platform serves one section: at Puerta de Arganda "Arganda del Rey" (platform 1) counts
// down to the 9B trains, "Paco de Lucía" (platform 2) to the trunk trains, which end there and turn back (measured
// on the logged arrivals, trains._arriving_at_break). A ride is matched by what its platform says.
@Suite("Where trains change")
@MainActor
struct SectionBreakTests {
    private func rideFromPuertaDeArganda() throws -> Itinerary {
        let json = """
        {"legs":[{"type":"walk","from":"Start","to":"Puerta de Arganda","depart":1000,"arrive":1120},
                 {"type":"ride","from":"Puerta de Arganda","to":"Vicálvaro","depart":1300,"arrive":1600,"ready":1120,
                  "mode":"metro","line":"9","headsign":"Paco de Lucía","from_stop":"M:PUERTA DE ARGANDA|9",
                  "to_stop":"M:VICALVARO|9","kind":"frequency","headway":330,"stops":2},
                 {"type":"walk","from":"Vicálvaro","to":"Destination","depart":1600,"arrive":1700}],
         "summary":"Metro 9","planned":{"depart":1000,"arrive":1700,"minutes":11.7}}
        """
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(Itinerary.self, from: Data(json.utf8))
    }

    @Test func theBranchRideTakesTheArgandaDelReyDisplay() throws {
        let it = try sectionPlans()[0] // Vicálvaro -> Puerta de Arganda (trunk), change, -> Rivas Urbanizaciones (9B)
        let trip = TripSession(itinerary: it, destination: "Rivas")
        let model = AppModel()
        let rides = trip.steps.indices.filter { trip.steps[$0].kind == .ride }
        #expect(rides.count == 2)
        let branch = rides[1]
        #expect(trip.steps[branch].leg.fromStop == "M:PUERTA DE ARGANDA|9B")
        let planned = trip.steps[branch].start
        // The trunk trains turning back (platform 2) come sooner; they don't go to Rivas.
        model.boardsByStation["PUERTA DE ARGANDA"] = [
            platformBoard(line: "9", station: "PUERTA DE ARGANDA", platform: "2", dest: "Paco de Lucía", issued: planned - 60, next: 2),
            platformBoard(line: "9", station: "PUERTA DE ARGANDA", platform: "1", dest: "Arganda del Rey", issued: planned - 60, next: 5),
        ]
        let onTrunk = trip.steps[rides[0]].start + 60
        #expect(trip.nextRide(after: onTrunk) == branch)
        trip.update(now: onTrunk, model: model)
        #expect(abs(trip.steps[branch].start - (planned + 240)) < 1)
        #expect(trip.steps[branch].live)
    }

    @Test func theTrunkRideBackTakesThePacoDeLuciaDisplay() throws {
        let it = try rideFromPuertaDeArganda()
        #expect(it.firstRide?.signedAs == "Paco de Lucía")
        let trip = TripSession(itinerary: it, destination: "Vicálvaro")
        let model = AppModel()
        let r = try #require(trip.nextRide(after: trip.leaveAt))
        let planned = trip.steps[r].start
        // The 9B train (platform 1, "Arganda del Rey") comes sooner but leaves the other way.
        model.boardsByStation["PUERTA DE ARGANDA"] = [
            platformBoard(line: "9", station: "PUERTA DE ARGANDA", platform: "1", dest: "Arganda del Rey", issued: planned - 60, next: 2),
            platformBoard(line: "9", station: "PUERTA DE ARGANDA", platform: "2", dest: "Paco de Lucía", issued: planned - 60, next: 5),
        ]
        trip.update(now: trip.leaveAt - 300, model: model)
        #expect(abs(trip.steps[r].start - (planned + 240)) < 1)
        #expect(trip.steps[r].live)
    }

    @Test func aTrainLostFromViewEndsItsRunWhereTrainsChange() {
        let r = TrainSim.Route(id: "9:ARGANDA_DEL_REY", line: "9", destination: "Arganda del Rey", circular: false,
                               stations: ["A", "B", "C", "D", "E"], sectionBreaks: [2], cumS: [0, 100, 200, 300, 400],
                               segments: [], segLens: [], stationPoints: [])
        #expect(TrainSim.runEndIndex(r, next: 1) == 2) // a trunk train runs no further than Puerta de Arganda
        #expect(TrainSim.runEndIndex(r, next: 2) == 2)
        #expect(TrainSim.runEndIndex(r, next: 3) == 4) // a 9B train runs on to Arganda del Rey
        let plain = TrainSim.Route(id: "1:X", line: "1", destination: "X", circular: false, stations: ["A", "B", "C"],
                                   sectionBreaks: [], cumS: [0, 100, 200], segments: [], segLens: [], stationPoints: [])
        #expect(TrainSim.runEndIndex(plain, next: 1) == 2)
    }
}

@Suite("No connection at this time")
@MainActor
struct NoServiceTests {
    // /api/plan Sol -> Getafe leaving Saturday 14 Nov 2026 02:30 (the local backend, 2026-11-12): nothing to ride.
    private func noServicePlan() throws -> PlanResponse {
        let url = try #require(Bundle(for: Marker.self).url(forResource: "plan_no_service", withExtension: "json"))
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(PlanResponse.self, from: Data(contentsOf: url))
    }

    @Test func decodesTheLastTheNextAndHowFar() throws {
        let p = try noServicePlan()
        #expect(p.itineraries.isEmpty)
        let ns = try #require(p.noService)
        #expect(!ns.isEmpty)
        let last = try #require(ns.last), next = try #require(ns.next), reach = try #require(ns.reach)
        #expect(last.leave < p.depart && p.depart < next.leave && next.leave < next.arrive)
        #expect(last.lines?.map(\.line) == ["3", "12"] && last.lines?.first?.mode == "metro")
        #expect(next.lines?.last?.mode == "cercanias" && next.lines?.last?.textColor == "#FFFFFF")
        #expect(reach.name == "Villaverde Alto Cercanías" && reach.rides?.first?.line == "N14")
        #expect(reach.rides?.first?.from == "Neptuno" && (reach.leftM ?? 0) > 1200 && (reach.startM ?? 0) > (reach.leftM ?? 0))
        #expect(ns.text?.count == 3)
    }

    @Test func theCardSaysWhatToDo() throws {
        let ns = try #require(try noServicePlan().noService)
        let s = noServiceSentences(ns)
        #expect(s.count == 3)
        #expect(s[0].contains(clock(ns.last!.leave)) && s[0].contains(clock(ns.last!.arrive)))
        #expect(s[0].contains("Line 3 → Line 12"))
        #expect(s[1].contains(clock(ns.next!.leave)) && s[1].contains("C4"))
        #expect(s[2].contains("Villaverde Alto Cercanías") && s[2].contains("N14") && s[2].contains("4 km"))
    }

    @Test func plansWithoutItAndEmptyFallbacksDecode() throws {
        // Older servers (and plans with options) leave no_service out; a fallback that found nothing has all nulls.
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let old = try d.decode(PlanResponse.self, from: Data(#"{"depart":1,"itineraries":[]}"#.utf8))
        #expect(old.noService == nil)
        let none = try d.decode(PlanResponse.self, from: Data(#"{"depart":1,"itineraries":[],"no_service":{"last":null,"next":null,"reach":null,"text":[]}}"#.utf8))
        #expect(none.noService?.isEmpty == true)
        #expect(noServiceSentences(none.noService!).isEmpty)
    }
}
