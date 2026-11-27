import AppIntents
import Observation

/// Siri and the Shortcuts app: "Directions home" / "Directions to work" open the app and plan the trip from
/// where you are, leaving now.
@Observable
final class IntentRouter {
    static let shared = IntentRouter()
    /// "home" or "work", waiting for the app to act on it.
    var pending: String?
}

struct DirectionsHomeIntent: AppIntent {
    static let title: LocalizedStringResource = "Directions home"
    static let description = IntentDescription("Plans the trip home from where you are, leaving now.")
    static let openAppWhenRun = true

    @MainActor
    func perform() async throws -> some IntentResult {
        IntentRouter.shared.pending = "home"
        return .result()
    }
}

struct DirectionsWorkIntent: AppIntent {
    static let title: LocalizedStringResource = "Directions to work"
    static let description = IntentDescription("Plans the trip to work from where you are, leaving now.")
    static let openAppWhenRun = true

    @MainActor
    func perform() async throws -> some IntentResult {
        IntentRouter.shared.pending = "work"
        return .result()
    }
}

struct MetroShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: DirectionsHomeIntent(), phrases: [
            "Take me home with \(.applicationName)",
            "Directions home in \(.applicationName)",
            "Llévame a casa con \(.applicationName)",
        ], shortTitle: "Directions home", systemImageName: "house.fill")
        AppShortcut(intent: DirectionsWorkIntent(), phrases: [
            "Take me to work with \(.applicationName)",
            "Directions to work in \(.applicationName)",
            "Llévame al trabajo con \(.applicationName)",
        ], shortTitle: "Directions to work", systemImageName: "briefcase.fill")
    }
}
