import MapKit
import SwiftUI

/// What the sheet is showing, on top of home.
enum SheetPage: Hashable {
    case search(SearchPurpose)
    case place(Place)
    case station(String)
    case line(String)
    case route
    case routeDetail(Int)
    case prefs
    case trip
    case commutes
    case reach(ReachOrigin)
    case settings
}

enum SearchPurpose: Hashable {
    case whereTo
    case from
    case to
    case save(SavedPlaces.Slot)
}

extension PresentationDetent {
    static let peek = PresentationDetent.height(176)
    static let half = PresentationDetent.fraction(0.45)
}

/// Navigation for the one sheet over the map.
@Observable
final class SheetRouter {
    var path: [SheetPage] = []
    var detent: PresentationDetent = .half

    func open(_ page: SheetPage, detent: PresentationDetent? = nil) {
        path = [page]
        if let detent { self.detent = detent }
    }

    func push(_ page: SheetPage) { path.append(page) }

    func home() {
        path = []
        detent = .half
    }

    /// Directions from where you are to a place, leaving now.
    func directions(to place: Place, planner: RoutePlanner) {
        planner.from = .here
        planner.to = .place(place)
        #if DEBUG
        let d = UserDefaults.standard // keep a -planDepart / -planArrive test time
        if d.double(forKey: "planDepart") == 0 && d.double(forKey: "planArrive") == 0 { planner.time = .now }
        #else
        planner.time = .now
        #endif
        planner.clear()
        open(.route, detent: .half)
    }
}

/// Always the map, with one glass sheet over it (like Apple Maps).
struct RootView: View {
    @Environment(AppModel.self) private var model
    @State private var map = MapController()
    @State private var router = SheetRouter()
    @State private var centredOnYou = false
    @State private var taps = 0

    var body: some View {
        GeometryReader { geo in
            MetroMapView(model: model, controller: map) { station in
                router.open(.station(station.key), detent: .half)
                map.show([station.coordinate], minSpanMetres: 700)
            }
            .ignoresSafeArea()
            .overlay(alignment: .topTrailing) { mapButtons.padding(.trailing, 12) }
            .overlay(alignment: .topLeading) { settingsButton.padding(.leading, 12) }
            .overlay(alignment: .top) {
                if model.offline {
                    Label("Offline · times aren't live", systemImage: "wifi.slash")
                        .font(.footnote.weight(.semibold))
                        .padding(.horizontal, 14)
                        .frame(height: 36)
                        .glassEffect(.regular.tint(.orange.opacity(0.35)), in: .capsule)
                        .padding(.top, 4)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .animation(.snappy, value: model.offline)
            .sheet(isPresented: .constant(true)) {
                SheetView()
                    .environment(map)
                    .environment(router)
                    .presentationDetents([.peek, .half, .large], selection: $router.detent)
                    .presentationBackgroundInteraction(.enabled(upThrough: .half))
                    .presentationContentInteraction(.scrolls)
                    .presentationDragIndicator(.visible)
                    .interactiveDismissDisabled()
                    .sensoryFeedback(.selection, trigger: router.detent)
            }
            .onChange(of: router.detent, initial: true) { _, detent in
                map.bottomInset = sheetHeight(detent, screen: geo.size.height + geo.safeAreaInsets.top + geo.safeAreaInsets.bottom)
            }
            .onAppear { IntroPresenter.showAtLaunch(map: map, model: model) }
            #if DEBUG
            .task { await debugPlan() }
            #endif
            .onOpenURL { url in
                // madridmetro://trip (the Live Activity), madridmetro://home and madridmetro://work (Shortcuts).
                switch url.host() {
                case "trip" where model.trip != nil: router.open(.trip, detent: .half)
                case "home", "work": openSaved(url.host() == "home" ? .home : .work)
                case "station":
                    let key = url.lastPathComponent.removingPercentEncoding ?? ""
                    if let st = model.stationsByKey[key] {
                        router.open(.station(key), detent: .half)
                        map.show([st.coordinate], minSpanMetres: 700)
                    }
                default: break
                }
            }
            .onChange(of: model.trip != nil) { _, running in
                // A trip that just started, or came back after iOS closed the app: show it.
                if running, router.path.last != .trip { router.open(.trip, detent: .half) }
            }
            .onChange(of: IntentRouter.shared.pending, initial: true) { _, slot in
                guard let slot else { return }
                IntentRouter.shared.pending = nil // first, so the same shortcut works again next time
                openSaved(slot == "home" ? .home : .work)
            }
            .onReceive(NotificationCenter.default.publisher(for: .playIntro)) { _ in
                IntroPresenter.show(.full, map: map, model: model)
            }
            .onChange(of: model.location.location == nil, initial: true) { _, missing in
                // Centre on you once, when the first fix arrives.
                guard !missing, !centredOnYou, let here = model.location.location else { return }
                centredOnYou = true
                map.show([here.coordinate], minSpanMetres: 1400)
            }
        }
    }

    #if DEBUG
    /// Testing a trip without typing it: `-planFrom "lat,lon,Name" -planTo "lat,lon,Name"` plans it at launch (with
    /// `-planDepart <unix>` for a daytime trip), and `-planDetail <n>` then opens option n's step-by-step page.
    private func debugPlan() async {
        let d = UserDefaults.standard
        func place(_ key: String) -> Place? {
            guard let parts = d.string(forKey: key)?.split(separator: ",", maxSplits: 2), parts.count >= 2,
                  let lat = Double(parts[0]), let lon = Double(parts[1]) else { return nil }
            return Place(name: parts.count > 2 ? String(parts[2]) : key, detail: nil, lat: lat, lon: lon, kind: "station")
        }
        guard let from = place("planFrom"), let to = place("planTo") else { return }
        let planner = model.planner
        planner.from = .place(from)
        planner.to = .place(to)
        planner.clear()
        router.open(.route, detent: .large)
        guard let n = d.object(forKey: "planDetail") as? Int ?? (d.string(forKey: "planDetail").flatMap { Int($0) }) else { return }
        for _ in 0..<240 where planner.status != .done { try? await Task.sleep(for: .milliseconds(500)) }
        if let its = planner.result?.itineraries, n < its.count { router.push(.routeDetail(n)) }
    }
    #endif

    /// Directions to Home or Work, or (not saved yet) the search to save it.
    private func openSaved(_ slot: SavedPlaces.Slot) {
        if let p = model.places.saved[slot] { router.directions(to: p, planner: model.planner) }
        else { router.open(.search(.save(slot)), detent: .large) }
    }

    /// How much of the screen the sheet covers at a detent (the map centres things in the rest). Large
    /// covers it all, so the map keeps the half-sheet framing underneath.
    private func sheetHeight(_ detent: PresentationDetent, screen: CGFloat) -> CGFloat {
        detent == .peek ? 176 : screen * 0.45
    }

    private var mapButtons: some View {
        GlassEffectContainer(spacing: 8) {
            VStack(spacing: 8) {
                Button {
                    taps += 1
                    guard let here = model.location.location else { model.location.start(); return }
                    map.show([here.coordinate], minSpanMetres: 1000)
                } label: {
                    Image(systemName: model.location.denied ? "location.slash" : "location.fill")
                        .frame(width: 44, height: 44)
                }
                .accessibilityLabel("Show my location")
                Button {
                    taps += 1
                    map.showNetwork()
                } label: {
                    Image(systemName: "map").frame(width: 44, height: 44)
                }
                .accessibilityLabel("Show the whole network")
            }
            .font(.system(size: 17, weight: .semibold))
            .buttonStyle(.glass)
            .buttonBorderShape(.circle)
        }
        .sensoryFeedback(.impact(weight: .light), trigger: taps)
    }

    private var settingsButton: some View {
        Button {
            taps += 1
            router.open(.settings, detent: .large)
        } label: {
            Image(systemName: "gearshape.fill")
                .font(.system(size: 17, weight: .semibold))
                .frame(width: 44, height: 44)
        }
        .buttonStyle(.glass)
        .buttonBorderShape(.circle)
        .sensoryFeedback(.impact(weight: .light), trigger: taps)
        .accessibilityLabel("Settings")
    }
}

/// The sheet: home at the root, the other pages pushed over it.
struct SheetView: View {
    @Environment(SheetRouter.self) private var router

    var body: some View {
        @Bindable var router = router
        NavigationStack(path: $router.path) {
            HomeSheet()
                .navigationDestination(for: SheetPage.self) { page in
                    switch page {
                    case .search(let purpose): SearchView(purpose: purpose)
                    case .place(let place): PlaceView(place: place)
                    case .station(let key): StationView(key: key)
                    case .line(let name): LineDiagramView(line: name)
                    case .route: RouteView()
                    case .routeDetail(let i): RouteDetailView(index: i)
                    case .prefs: PrefsView()
                    case .trip: TripView()
                    case .commutes: CommutesView()
                    case .reach(let o): ReachView(origin: o)
                    case .settings: SettingsView()
                    }
                }
        }
    }
}
