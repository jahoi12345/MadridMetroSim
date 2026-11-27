import CoreLocation
import SwiftUI

// MARK: - search

/// Place search (stations, streets, places). For "Where to?" a result opens the place; when setting
/// Home or Work it's saved straight away.
struct SearchView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    let purpose: SearchPurpose
    @State private var query = ""
    @State private var results: [Place] = []
    @State private var searching = false
    @State private var failed = false
    @State private var saved = 0
    @FocusState private var focused: Bool

    var body: some View {
        List {
            if purpose == .from, query.isEmpty {
                Button {
                    model.planner.from = .here
                    router.path.removeLast()
                } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "location.fill").font(.title3).foregroundStyle(.tint).frame(width: 28)
                        Text("My location").font(.body.weight(.semibold)).foregroundStyle(.primary)
                    }
                    .frame(minHeight: 44)
                }
            }
            if purpose != .from, query.isEmpty {
                ForEach(SavedPlaces.Slot.allCases) { slot in
                    if let p = model.places.saved[slot] {
                        row(p, symbol: slot.symbol, title: Text(slot.title), subtitle: p.name)
                    }
                }
            }
            if purpose != .from, query.isEmpty, !model.places.recents.isEmpty {
                Section("Recent") {
                    ForEach(model.places.recents) { p in
                        row(p, symbol: "clock.arrow.circlepath", title: Text(p.name), subtitle: p.detail)
                            .swipeActions { Button("Remove", role: .destructive) { model.places.forget(p) } }
                    }
                }
            }
            ForEach(shown) { p in
                row(p, symbol: p.kind == "station" ? "tram.fill" : "mappin.circle.fill", title: Text(p.name), subtitle: p.detail)
            }
            if failed && results.isEmpty && !query.isEmpty {
                Note(text: "Search needs the server. Showing stations only.")
            }
        }
        .listStyle(.plain)
        .scrollDismissesKeyboard(.immediately)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .top) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("Search a station, street or place", text: $query)
                    .focused($focused)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                    .submitLabel(.search)
                if searching { ProgressView().controlSize(.small) }
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.tertiary) }
                        .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 14)
            .frame(height: 46)
            .background(.fill.tertiary, in: .rect(cornerRadius: 14))
            .padding(.horizontal, 16)
            .padding(.bottom, 6)
        }
        .task(id: query) { await search() }
        .task {
            // After the push and the sheet growing to full height, or the keyboard doesn't come up.
            try? await Task.sleep(for: .milliseconds(450))
            focused = true
        }
        .sensoryFeedback(.success, trigger: saved)
    }

    private var title: LocalizedStringKey {
        switch purpose {
        case .whereTo, .to: "Where to?"
        case .from: "Start from"
        case .save(let slot): slot == .home ? "Set Home" : "Set Work"
        }
    }

    /// Server results, or matching station names while the server can't be reached.
    private var shown: [Place] {
        if !results.isEmpty || !failed { return results }
        let q = query.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
        guard q.count >= 2, let stations = model.network?.stations else { return [] }
        return stations
            .filter { $0.name.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil).contains(q) }
            .prefix(12)
            .map { Place(name: $0.name, detail: "Station", lat: $0.lat, lon: $0.lon, kind: "station") }
    }

    private func row(_ p: Place, symbol: String, title: Text, subtitle: String?) -> some View {
        Button {
            choose(p)
        } label: {
            HStack(spacing: 12) {
                Image(systemName: symbol).font(.title3).foregroundStyle(.tint).frame(width: 28)
                VStack(alignment: .leading, spacing: 2) {
                    title.font(.body.weight(.semibold)).foregroundStyle(.primary)
                    if let subtitle { Text(subtitle).font(.subheadline).foregroundStyle(.secondary).lineLimit(1) }
                }
            }
            .frame(minHeight: 44)
        }
    }

    private func choose(_ p: Place) {
        if purpose != .from { model.places.remember(p) }
        switch purpose {
        case .whereTo:
            router.directions(to: p, planner: model.planner)
        case .to:
            model.planner.to = .place(p)
            router.path.removeLast()
        case .from:
            model.planner.from = .place(p)
            router.path.removeLast()
        case .save(let slot):
            model.places.set(slot, p)
            saved += 1
            router.home()
        }
    }

    private func search() async {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard q.count >= 2 else { results = []; failed = false; return }
        try? await Task.sleep(for: .milliseconds(250)) // wait for typing to pause
        guard !Task.isCancelled else { return }
        searching = true
        defer { searching = false }
        do {
            let (r, _) = try await API.get(PlacesResponse.self, "/api/places", ["q": q])
            guard !Task.isCancelled else { return }
            results = r.results
            failed = false
        } catch {
            guard !Task.isCancelled else { return }
            results = []
            failed = true
        }
    }
}

// MARK: - place

/// A chosen place: where it is, the stations near it, and saving it as Home or Work.
/// (Routes to it arrive with the next phase of the app.)
struct PlaceView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    let place: Place
    @State private var saved = 0

    var body: some View {
        let loc = CLLocation(latitude: place.lat, longitude: place.lon)
        List {
            Section {
                VStack(alignment: .leading, spacing: 4) {
                    Text(place.name).font(.title2.weight(.bold))
                    if let detail = place.detail { Text(detail).foregroundStyle(.secondary) }
                    if let here = model.location.location {
                        let m = here.distance(from: loc)
                        Text(m < 1000 ? "\(Int(m.rounded())) m from you" : "\(String(format: "%.1f", m / 1000)) km from you")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                }
                Button {
                    router.directions(to: place, planner: model.planner)
                } label: {
                    Label("Directions", systemImage: "arrow.triangle.turn.up.right.diamond.fill").font(.headline)
                }
            }
            Section("Stations nearby") {
                ForEach(model.stations(near: loc, limit: 3, maxMetres: 1500), id: \.station.key) { item in
                    Button {
                        router.push(.station(item.station.key))
                        map.show([item.station.coordinate], minSpanMetres: 700)
                    } label: {
                        HStack {
                            Text(item.station.name).foregroundStyle(.primary)
                            Spacer()
                            ForEach(item.station.lines.sorted(by: lineOrder), id: \.self) { LineChip(line: $0, size: 20) }
                            Text("\(walkMinutes(item.metres)) min").font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            Section {
                ForEach(SavedPlaces.Slot.allCases) { slot in
                    Button {
                        model.places.set(slot, place)
                        saved += 1
                    } label: {
                        Label(model.places.saved[slot] == place ? "Saved as \(slot.rawValue.capitalized)" : "Save as \(slot.rawValue.capitalized)",
                              systemImage: slot.symbol)
                    }
                    .disabled(model.places.saved[slot] == place)
                }
            }
        }
        .listStyle(.insetGrouped)
        .listSectionSpacing(.compact)
        .contentMargins(.top, 4, for: .scrollContent)
        .scrollContentBackground(.hidden)
        .navigationBarTitleDisplayMode(.inline)
        .sensoryFeedback(.success, trigger: saved)
        .onAppear {
            map.pin = place
            var points = [place.coordinate]
            if let here = model.location.location, here.distance(from: loc) < 25_000 { points.append(here.coordinate) }
            map.show(points, minSpanMetres: 900)
        }
        .onDisappear { if map.pin == place { map.pin = nil } }
    }
}

// MARK: - settings

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(MapController.self) private var map
    @AppStorage("pianoSounds") private var pianoSounds = true
    @AppStorage("introMode") private var introMode = "short"

    var body: some View {
        @Bindable var map = map
        List {
            Section("Map") {
                Toggle("Trains on the map", isOn: $map.showTrains)
            }
            Section {
                Toggle("Piano chimes", isOn: $pianoSounds)
            } header: {
                Text("Trips")
            } footer: {
                Text("Leave now, your train is coming and your stop is next. Off uses the iOS alert sound. Both follow the ring/silent switch.")
            }
            Section {
                Picker("Intro", selection: $introMode) {
                    Text("Short").tag("short")
                    Text("Off").tag("off")
                }
                .pickerStyle(.segmented)
                Button("Play the full intro") { NotificationCenter.default.post(name: .playIntro, object: nil) }
            } header: {
                Text("Intro")
            } footer: {
                Text("The full intro plays the first time; after that the short one, unless it's off.")
            }
            Section("Server") {
                LabeledContent("Status", value: model.connected ? (model.offline ? String(localized: "Offline") : String(localized: "Connected")) : String(localized: "Not reached"))
                if let at = model.liveAt {
                    LabeledContent("Live times", value: at.formatted(date: .omitted, time: .shortened))
                }
                LabeledContent("Address", value: API.base.host() ?? "")
            }
            Section {
                LabeledContent("Version", value: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "")
                Text("Live times from Metro de Madrid's platform displays and EMT's bus estimates, planned on the Madrid Metro Sim server. Exits and station data: CRTM. Station drawings: Albert Guillaumes.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .navigationTitle("Settings")
        .navigationBarTitleDisplayMode(.inline)
        .sensoryFeedback(.selection, trigger: map.showTrains)
        .sensoryFeedback(.selection, trigger: pianoSounds)
        .sensoryFeedback(.selection, trigger: introMode)
    }
}

extension Notification.Name {
    /// Settings › Play the full intro.
    static let playIntro = Notification.Name("playIntro")
}
