import Foundation
import UserNotifications

/// The trip's three moments as local notifications with the piano chimes: leave now, your train is arriving,
/// your stop is next. Scheduled ahead so they come with the phone locked, and follow the ring/silent switch.
/// While the app is open they show as banners too (with the sound), via the delegate.
final class TripAlerts: NSObject, UNUserNotificationCenterDelegate {
    struct Alert: Equatable {
        let id: String
        let at: Double
        let title: String
        let body: String
        let sound: String
    }

    static let shared = TripAlerts()
    /// The piano chimes, or iOS's own alert sound (Settings).
    static var pianoSounds: Bool { UserDefaults.standard.object(forKey: "pianoSounds") as? Bool ?? true }
    private static let prefix = "trip."

    static func requestPermission(then done: @escaping @MainActor () -> Void) {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in
            Task { @MainActor in done() }
        }
    }

    /// What should be scheduled for the trip as it now stands.
    static func alerts(for trip: TripSession, now: Double) -> [Alert] {
        var out: [Alert] = []
        let steps = trip.steps
        if let first = steps.first, trip.leaveAt > now + 20 {
            let to = first.kind == .walk ? (first.leg.to ?? trip.destination) : (first.leg.from ?? trip.destination)
            out.append(Alert(id: prefix + "leave", at: trip.leaveAt, title: String(localized: "Leave now"),
                             body: String(localized: "Walk to \(to) for your trip to \(trip.destination)."), sound: "leave.caf"))
        }
        for s in steps where s.kind == .ride {
            let leg = s.leg
            let lineName = "\(modeName(leg.mode)) \(leg.line ?? "")"
            if s.start - 60 > now + 5 {
                out.append(Alert(id: prefix + "arr.\(s.id)", at: s.start - 60, title: String(localized: "Your train is coming"),
                                 body: String(localized: "\(lineName) to \((leg.isLoop ? leg.signedAs : leg.headsign) ?? "") at \(leg.from ?? ""): about 1 min."),
                                 sound: "arriving.caf"))
            }
            let perStop = (s.end - s.start) / Double(max(1, leg.stops ?? 1))
            let at = s.end - perStop
            if at > now + 5, (leg.stops ?? 0) >= 1 {
                let last = steps.last { $0.kind == .ride }?.id == s.id
                out.append(Alert(id: prefix + "next.\(s.id)", at: at, title: String(localized: "Next stop: \(leg.to ?? "")"),
                                 body: last ? String(localized: "Get ready to get off.") : String(localized: "Get off there to change."),
                                 sound: "stopnext.caf"))
            }
        }
        return out
    }

    /// Whether the schedule changed enough to be worth replacing (times within 20 s count as the same).
    static func differ(_ a: [Alert], _ b: [Alert]) -> Bool {
        guard a.count == b.count else { return true }
        return zip(a, b).contains { $0.id != $1.id || $0.title != $1.title || abs($0.at - $1.at) > 20 }
    }

    static func schedule(_ alerts: [Alert], now: Double) {
        let center = UNUserNotificationCenter.current()
        center.getPendingNotificationRequests { pending in
            let old = pending.map(\.identifier).filter { $0.hasPrefix(prefix) }
            center.removePendingNotificationRequests(withIdentifiers: old)
            for a in alerts {
                let content = UNMutableNotificationContent()
                content.title = a.title
                content.body = a.body
                content.sound = pianoSounds ? UNNotificationSound(named: UNNotificationSoundName(a.sound)) : .default
                content.interruptionLevel = .active
                let trigger = UNTimeIntervalNotificationTrigger(timeInterval: max(1, a.at - now), repeats: false)
                center.add(UNNotificationRequest(identifier: a.id, content: content, trigger: trigger))
            }
        }
    }

    /// A quiet notification now (no sound).
    static func notifyNow(title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.interruptionLevel = .passive
        // Delivered at once, under its own prefix: rescheduling the trip's alerts (which happens in the same tick when a
        // train moves) clears everything pending under "trip.".
        let req = UNNotificationRequest(identifier: "tripinfo.moved", content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req)
    }

    static func cancelAll() {
        let center = UNUserNotificationCenter.current()
        center.getPendingNotificationRequests { pending in
            center.removePendingNotificationRequests(withIdentifiers: pending.map(\.identifier).filter { $0.hasPrefix(prefix) })
        }
    }

    // Show trip notifications (with their chime) while the app is open, too.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions {
        [.banner, .sound, .list]
    }
}
