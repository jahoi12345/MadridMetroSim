import SwiftUI
import UserNotifications

@main
struct MadridMetroApp: App {
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    init() {
        UNUserNotificationCenter.current().delegate = TripAlerts.shared
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .onChange(of: scenePhase, initial: true) { _, phase in
                    // Poll and track location only while the app is on screen.
                    if phase == .active {
                        model.resumeOrClearTrip()
                        model.start()
                        model.location.start()
                    } else if phase == .background, model.trip == nil {
                        // A trip keeps running in the background (see AppModel.startTrip).
                        model.stop()
                        model.location.stop()
                    }
                }
        }
    }
}
