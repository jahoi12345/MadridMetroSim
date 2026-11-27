import Foundation

// The route card's sentences: ports of the web's route/legLabels.js and route/backupLabels.js.

func clock(_ ts: Double) -> String {
    Date(timeIntervalSince1970: ts).formatted(date: .omitted, time: .shortened)
}

func pct(_ p: Double) -> String { (p).formatted(.percent.precision(.fractionLength(0))) }

func mins(_ s: Double) -> Int { max(1, Int((s / 60).rounded())) }

func vehicleName(_ mode: String?) -> String {
    switch mode {
    case "metro", "metro_ligero": String(localized: "train")
    case "cercanias": String(localized: "train")
    case "emt": String(localized: "bus")
    default: String(localized: "vehicle")
    }
}

func modeName(_ mode: String?) -> String {
    switch mode {
    case "metro": "Metro"
    case "metro_ligero": "Metro Ligero"
    case "cercanias": "Cercanías"
    case "emt": String(localized: "Bus")
    default: ""
    }
}

/// Which way a ride goes, short: "towards Puerta de Arganda", or round a loop "Andén 1, anticlockwise".
func rideWay(_ l: Leg) -> String {
    switch l.circular {
    case "clockwise": String(localized: "\(l.headsign ?? ""), clockwise")
    case "anticlockwise": String(localized: "\(l.headsign ?? ""), anticlockwise")
    default: String(localized: "towards \(l.headsign ?? "")")
    }
}

/// An itinerary's summary is its lines ("Metro 1 → C5"); a walk-only one is "Walk".
func summaryText(_ summary: String) -> String { summary == "Walk" ? String(localized: "Walk") : summary }

/// Why a leave-now first ride isn't timed live (the planner's live_reason).
func noLiveNote(_ l: Leg) -> String? {
    guard l.live != true, let r = l.liveReason else { return nil }
    switch r {
    case "no_feed": return String(localized: "timetable, no live times for this line")
    case "no_reading": return l.mode == "emt" ? String(localized: "no live estimates at this stop") : String(localized: "no live display for this line here")
    case "after_listed": return String(localized: "the live times don't reach that far ahead")
    case "feed_down": return String(localized: "live times unavailable right now")
    default: return nil
    }
}

/// A ride's timing: the live next vehicle, the expected wait from the headway, or the timetabled departure.
func rideTiming(_ l: Leg) -> String {
    var parts: [String] = []
    if l.kind == "frequency", let headway = l.headway {
        let every = String(localized: "every \(mins(headway)) min")
        if l.live == true {
            parts.append("\(every) · " + String(localized: "next \(vehicleName(l.mode)) in ~\(mins(l.liveWait ?? l.wait ?? 0)) min (live)"))
        } else {
            parts.append("\(every) · " + String(localized: "expected wait ~\(mins(l.wait ?? 0)) min"))
        }
    } else if let d = l.depart {
        var s = String(localized: "departs \(clock(d))")
        if let w = l.wait, w > 30 { s += " " + String(localized: "(wait \(mins(w)) min)") }
        parts.append(s)
        if let also = l.also, !also.isEmpty { parts.append(String(localized: "or any \(also.joined(separator: ", ")) train")) }
    }
    if let note = noLiveNote(l) { parts.append(note) }
    return parts.joined(separator: " · ")
}

/// The headline for the first ride on a card: "L1 in 3 min (live)" / "departs 09:12".
func firstRideHeadline(_ l: Leg, now: Double) -> (text: String, live: Bool) {
    if l.live == true, let d = l.depart {
        let m = max(0, Int(((d - now) / 60).rounded()))
        return (m == 0 ? String(localized: "Leaving now from \(l.from ?? "")") : String(localized: "In \(m) min from \(l.from ?? "")"), true)
    }
    if l.kind == "frequency", let headway = l.headway {
        return (String(localized: "Every \(mins(headway)) min from \(l.from ?? "")"), false)
    }
    if let d = l.depart { return (String(localized: "\(clock(d)) from \(l.from ?? "")"), false) }
    return (l.from ?? "", false)
}

func changeSource(_ l: Leg) -> String {
    switch l.source {
    case "station_model": String(localized: "from the station model")
    case "timetable": String(localized: "official minimum")
    case "street": String(localized: "on the street")
    default: String(localized: "estimate")
    }
}

// MARK: backup plans

func missText(_ l: Leg, _ b: Backup) -> String {
    let later = b.extraMin.map { " " + String(localized: "and you'd arrive about \(max(1, Int($0.rounded()))) min later") } ?? ""
    if let every = b.next?.everyMin, let missAt = b.missAt {
        let v = vehicleName(l.mode)
        return String(localized: "Only one \(v) every \(Int(every)) min: if there's no \(v) by \(clock(missAt)) (\(pct(b.pMiss)) of trips), it may have just gone") + later + "."
    }
    var next = ""
    if let d = b.next?.depart {
        next = ", " + String(localized: "the next is \(clock(d))")
        if let line = b.next?.line, line != l.line { next += " (\(line))" }
    }
    return String(localized: "If you miss the \(clock(b.planned ?? l.depart ?? 0)) at \(l.from ?? "") (\(pct(b.pMiss)) of trips)") + next + later + "."
}

func alternativeText(_ a: BackupAlternative) -> String {
    String(localized: "Instead: \(a.summary), arriving ~\(clock(a.arriveP50)), \(max(1, Int(a.savesMin.rounded()))) min sooner than waiting.")
}

func hurryText(_ h: Hurry) -> String {
    String(localized: "Hurry at \(h.at): \(pct(h.pCatch)) → \(pct(h.pFast)) if you walk fast")
}

/// The card's one-line warning: a change worth hurrying for, else a likely miss.
func cardBackupText(_ it: Itinerary) -> String? {
    if let h = it.legs.compactMap({ $0.backup?.hurry }).first { return String(localized: "Tight change at \(h.at): walk fast") }
    let risky = it.legs
        .filter { ($0.backup?.pMiss ?? 0) >= 0.25 && ($0.kind == "timetable" || $0.live == true) }
        .max { ($0.backup?.pMiss ?? 0) < ($1.backup?.pMiss ?? 0) }
    guard let risky, let b = risky.backup else { return nil }
    let line = risky.line ?? "", from = risky.from ?? ""
    return b.next?.everyMin != nil
        ? String(localized: "\(pct(b.pMiss)) chance of a long wait for the \(line) at \(from)")
        : String(localized: "\(pct(b.pMiss)) chance of missing the \(line) at \(from)")
}

// MARK: carriage advice

func carriageText(_ c: Carriage) -> String {
    let zone: String = switch c.zone {
    case "front": String(localized: "the front")
    case "middle": String(localized: "the middle")
    case "rear": String(localized: "the rear")
    default: c.zone ?? ""
    }
    if c.estimated == true {
        return String(localized: "Probably near \(zone) (estimated)") + (c.station.map { " · " + String(localized: "at \($0)") } ?? "")
    }
    let car = (c.car != nil && c.cars != nil) ? " " + String(localized: "(car \(c.car!) of \(c.cars!))") : ""
    let saving = c.savingS.map { " · " + String(localized: "saves ~\(Int($0)) s at \(c.station ?? "")") } ?? ""
    return String(localized: "Board near \(zone)") + car + saving
}

func carriageDetail(_ c: Carriage) -> String {
    let what = c.target == "exit" ? String(localized: "the \(c.targetName ?? "") exit") : String(localized: "the change to \(c.targetName ?? "")")
    var s = c.estimated == true
        ? String(localized: "Estimated for \(what) from where the station's street exits are on the map, not checked on the platform yet. The front is the end the train is heading towards.")
        : String(localized: "Closest to \(what). The front is the end the train is heading towards.")
    if c.weak == true, let r = c.weakReason { s += " " + String(localized: "Weaker advice: \(r).") }
    return s
}

// MARK: alerts

func alertWhen(_ a: LegAlert, now: Double = Date().timeIntervalSince1970) -> String {
    func when(_ ts: Double) -> String {
        Calendar.current.isDate(Date(timeIntervalSince1970: ts), inSameDayAs: Date(timeIntervalSince1970: now))
            ? clock(ts) : Date(timeIntervalSince1970: ts).formatted(.dateTime.day().month(.abbreviated).hour().minute())
    }
    if let s = a.start, s > now {
        return a.end.map { String(localized: "from \(when(s)) until \(when($0))") } ?? String(localized: "from \(when(s))")
    }
    return a.end.map { String(localized: "until \(when($0))") } ?? String(localized: "until further notice")
}
