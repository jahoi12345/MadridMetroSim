import ActivityKit
import Foundation

/// The trip's Live Activity, shared by the app (which starts and updates it) and the widget extension (which
/// draws it on the lock screen and in the Dynamic Island).
nonisolated struct TripAttributes: ActivityAttributes, Sendable {
    nonisolated struct ContentState: Codable, Hashable, Sendable {
        /// What to do now: "Walk to Sol", "Board Line 1 to Pinar de Chamartín", "3 stops to Tribunal".
        var title: String
        /// One line under it: "exit Preciados · 2 min", "next train live".
        var detail: String
        /// What the countdown counts to (leave, the train, the stop); nil shows no timer.
        var countdownTo: Date?
        /// The line badge for the current step (rides and waits), and its colours as "#RRGGBB".
        var line: String?
        var lineColor: String?
        var lineTextColor: String?
        /// "walk", "wait", "ride", "change", "leave", "arrive": picks the icon.
        var kind: String
        /// Progress through the trip, 0...1, and the expected arrival.
        var progress: Double
        var arrive: Date
        /// True when the times come from live displays.
        var live: Bool
    }

    var destination: String
    var summary: String
}
