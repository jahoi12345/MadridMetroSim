import CoreLocation
import SwiftUI

/// Home: "Where to?", Home and Work one tap away, and live departures from the stations nearest you.
struct HomeSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    @State private var taps = 0

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let trip = model.trip {
                    Button {
                        router.open(.trip, detent: .half)
                    } label: {
                        Label("Back to your trip to \(trip.destination)", systemImage: "location.north.fill")
                            .font(.headline)
                            .frame(maxWidth: .infinity, minHeight: 48)
                    }
                    .buttonStyle(.glassProminent)
                }
                Button {
                    taps += 1
                    router.open(.search(.whereTo), detent: .large)
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: "magnifyingglass").fontWeight(.semibold)
                        Text("Where to?").font(.title3.weight(.semibold))
                        Spacer()
                    }
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16)
                    .frame(height: 52)
                    .background(.fill.tertiary, in: .rect(cornerRadius: 16))
                }
                .buttonStyle(.plain)

                HStack(spacing: 10) {
                    ForEach(SavedPlaces.Slot.allCases) { slot in placeButton(slot) }
                }
                HStack(spacing: 8) {
                    shortcut("Your commutes", systemImage: "chart.xyaxis.line") { router.open(.commutes, detent: .large) }
                    shortcut("How far in 30 min?", systemImage: "circle.dashed") {
                        if let here = model.location.location {
                            router.open(.reach(ReachOrigin(lat: here.coordinate.latitude, lon: here.coordinate.longitude,
                                                           name: String(localized: "your location"), station: nil)), detent: .peek)
                        }
                    }
                    .disabled(model.location.location == nil)
                }

                Ticking { now in
                    if let opens = model.metroClosed(at: now) {
                        Label("The Metro is closed until \(opens.formatted(date: .omitted, time: .shortened)). Night buses (búhos) run; Directions plans with them.",
                              systemImage: "moon.zzz.fill")
                            .font(.subheadline)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(12)
                            .background(.indigo.opacity(0.12), in: .rect(cornerRadius: 14))
                    }
                }
                FavouritesSection()
                NearbySection()
                LinesSection()
            }
            .padding(.horizontal, 16)
            .padding(.top, 18)
            .padding(.bottom, 24)
        }
        .scrollBounceBehavior(.basedOnSize)
        .task(id: model.location.location == nil) {
            // Home and Work, one glance: keep the times fresh while home shows.
            while !Task.isCancelled {
                await model.refreshQuickTrips()
                try? await Task.sleep(for: .seconds(60))
            }
        }
        .toolbar(.hidden, for: .navigationBar)
        .sensoryFeedback(.impact(weight: .medium), trigger: taps)
        .onAppear {
            map.pin = nil
            map.route = nil
        }
    }

    private func shortcut(_ title: LocalizedStringKey, systemImage: String, action: @escaping () -> Void) -> some View {
        Button {
            taps += 1
            action()
        } label: {
            Label(title, systemImage: systemImage)
                .font(.subheadline.weight(.semibold))
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .frame(maxWidth: .infinity, minHeight: 38)
                .background(.fill.quaternary, in: .capsule)
        }
        .buttonStyle(.plain)
    }

    private func placeButton(_ slot: SavedPlaces.Slot) -> some View {
        let saved = model.places.saved[slot]
        return Button {
            taps += 1
            if let saved {
                router.directions(to: saved, planner: model.planner)
            } else {
                router.open(.search(.save(slot)), detent: .large)
            }
        } label: {
            HStack(spacing: 8) {
                Image(systemName: slot.symbol).foregroundStyle(.tint)
                Text(slot.title).fontWeight(.semibold)
                if saved == nil {
                    Text("Set").foregroundStyle(.secondary)
                } else if let q = model.quickTrips[slot] {
                    Text("\(q.minutes) min").foregroundStyle(.secondary).monospacedDigit()
                        .contentTransition(.numericText())
                }
            }
            .animation(.snappy, value: model.quickTrips[slot])
            .frame(maxWidth: .infinity, minHeight: 46)
            .background(.fill.quaternary, in: .rect(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .contextMenu {
            if saved != nil {
                Button("Show on map", systemImage: "mappin") { router.open(.place(saved!), detent: .half) }
                Button("Change", systemImage: "pencil") { router.open(.search(.save(slot)), detent: .large) }
                Button("Remove", systemImage: "trash", role: .destructive) { model.places.set(slot, nil) }
            }
        }
    }
}

/// The three nearest stations within 1.5 km, each with its live departures.
struct NearbySection: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Nearby").font(.footnote.weight(.bold)).textCase(.uppercase).foregroundStyle(.secondary)
                .padding(.top, 6)
            content
        }
    }

    @ViewBuilder private var content: some View {
        if model.location.denied {
            Note(text: "Turn on location for Madrid Metro in Settings to see the stations near you.")
        } else if let here = model.location.location {
            let near = model.stations(near: here, limit: 3, maxMetres: 1500).filter { !model.places.favourites.contains($0.station.key) }
            if model.network == nil {
                ProgressView().frame(maxWidth: .infinity)
            } else if near.isEmpty {
                Note(text: "No Metro station within 1.5 km.")
            } else {
                Ticking { now in
                    VStack(spacing: 10) {
                        ForEach(near, id: \.station.key) { item in
                            StationCard(station: item.station, metres: item.metres, now: now)
                        }
                    }
                }
            }
        } else {
            HStack(spacing: 8) { ProgressView(); Note(text: "Finding where you are…") }
        }
    }
}

/// Your starred stations, with their live departures, above the nearby ones.
struct FavouritesSection: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let stations = model.places.favourites.compactMap { model.stationsByKey[$0] }
        if !stations.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text("Your stations").font(.footnote.weight(.bold)).textCase(.uppercase).foregroundStyle(.secondary).padding(.top, 6)
                Ticking { now in
                    VStack(spacing: 10) {
                        ForEach(stations) { s in
                            StationCard(station: s, metres: model.location.location.map { $0.distance(from: s.location) }, now: now)
                        }
                    }
                }
            }
        }
    }
}

/// A nearby station: name, walk, and its next trains. Tapping opens the station.
struct StationCard: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    let station: Station
    let metres: Double?
    let now: Double

    var body: some View {
        let boards = activeBoards(model.boardsByStation[station.key] ?? [], now: now)
        VStack(alignment: .leading, spacing: 0) {
            Button {
                router.push(.station(station.key))
                map.show([station.coordinate], minSpanMetres: 700)
            } label: {
                HStack(spacing: 8) {
                    Text(station.name).font(.headline).lineLimit(1)
                    Spacer()
                    if let metres, metres < 3000 {
                        Label("\(walkMinutes(metres)) min", systemImage: "figure.walk")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
                }
                .frame(minHeight: 44)
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            if boards.isEmpty {
                Note(text: model.offline ? "Offline: no live times." : model.liveAt == nil ? "Loading live times…" : "No live times right now.")
                    .padding(.bottom, 8)
            } else {
                ForEach(boards, id: \.self) { b in
                    Divider()
                    DepartureRow(board: b, now: now)
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 4)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
    }
}
