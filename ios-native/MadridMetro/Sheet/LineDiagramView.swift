import SwiftUI

/// A line as a vertical diagram: its stations top to bottom, with the live trains in two lanes either side of
/// the track (left: going down the list, right: going up). The map's train loop moves them; this redraws a few
/// times a second. Tapping a station opens it.
struct LineDiagramView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    let line: String

    static let rowH: CGFloat = 46
    static let trackX: CGFloat = 46
    static let laneOffset: CGFloat = 17
    /// Light rail lines 2–4 aren't in Metro's live display feed.
    static let noFeed: Set<String> = ["ML2", "ML3", "ML4"]

    var body: some View {
        let _ = model.routesVersion // redraw once the routes arrive
        let routes = model.trains.routes(for: line)
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                header(routes)
                if let base = routes.first {
                    diagram(base: base, routes: routes)
                } else {
                    HStack(spacing: 8) { ProgressView(); Note(text: "Loading the line…") }
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
        .navigationTitle("Line \(line)")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            map.focusLine = line
            if let l = model.line(line) { map.show(l.paths.flatMap { $0.map(\.coordinate) }, minSpanMetres: 0) }
        }
        .onDisappear { if map.focusLine == line { map.focusLine = nil } }
    }

    private func baseStations(_ base: TrainSim.Route) -> [String] {
        base.circular ? Array(base.stations.dropLast()) : base.stations
    }

    private func header(_ routes: [TrainSim.Route]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                LineChip(line: line, size: 32)
                Text(model.line(line)?.longName ?? "").font(.headline).lineLimit(2)
            }
            if Self.noFeed.contains(line) {
                Note(text: "This line isn't in Metro's live display feed, so no trains can be shown.")
            } else if let base = routes.first {
                let stations = baseStations(base)
                HStack(spacing: 14) {
                    Label(base.circular ? String(localized: "Down the list") : String(localized: "To \(model.stationsByKey[stations.last ?? ""]?.name ?? base.destination)"),
                          systemImage: "arrowtriangle.down.fill")
                    Label(base.circular ? String(localized: "Up the list") : String(localized: "To \(model.stationsByKey[stations.first ?? ""]?.name ?? "")"),
                          systemImage: "arrowtriangle.up.fill")
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(model.color(for: line))
                if base.circular { Note(text: "A loop: the last station joins back to the first.") }
            }
        }
    }

    private func diagram(base: TrainSim.Route, routes: [TrainSim.Route]) -> some View {
        let stations = baseStations(base)
        let index = Dictionary(stations.enumerated().map { ($1, $0) }, uniquingKeysWith: { a, _ in a })
        let breaks = Set(base.sectionBreaks.compactMap { $0 < base.stations.count ? base.stations[$0] : nil })
        let colour = model.color(for: line)
        let height = CGFloat(stations.count) * Self.rowH
        return ZStack(alignment: .topLeading) {
            // The track, from the first stop to the last (a loop runs off both ends).
            Rectangle()
                .fill(colour)
                .frame(width: 6, height: base.circular ? height : height - Self.rowH)
                .offset(x: Self.trackX - 3, y: base.circular ? 0 : Self.rowH / 2)
            VStack(spacing: 0) {
                ForEach(stations, id: \.self) { key in
                    stationRow(key, isBreak: breaks.contains(key))
                }
            }
            if !Self.noFeed.contains(line) {
                TimelineView(.periodic(from: .now, by: 0.25)) { _ in
                    trains(routes: routes, index: index, count: stations.count, circular: base.circular, colour: colour)
                }
                .allowsHitTesting(false)
            }
        }
        .frame(height: height, alignment: .top)
        .padding(.vertical, 6)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
    }

    private func stationRow(_ key: String, isBreak: Bool) -> some View {
        let st = model.stationsByKey[key]
        let others = (st?.lines ?? []).filter { $0 != line }.sorted(by: lineOrder)
        return Button {
            router.push(.station(key))
        } label: {
            HStack(spacing: 8) {
                Circle()
                    .fill(.white)
                    .strokeBorder(Color.primary.opacity(0.85), lineWidth: others.isEmpty ? 2 : 3)
                    .frame(width: others.isEmpty ? 12 : 16, height: others.isEmpty ? 12 : 16)
                    .frame(width: Self.trackX * 2) // centred on the track
                VStack(alignment: .leading, spacing: 1) {
                    Text(st?.name ?? key).font(.body.weight(others.isEmpty ? .regular : .semibold)).foregroundStyle(.primary).lineLimit(1)
                    if isBreak { Text("Change trains here").font(.caption2).foregroundStyle(.secondary) }
                }
                Spacer(minLength: 4)
                HStack(spacing: 3) {
                    ForEach(others.prefix(4), id: \.self) { LineChip(line: $0, size: 18) }
                }
                .padding(.trailing, 12)
            }
            .frame(height: Self.rowH)
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
    }

    /// The trains: a line-coloured arrowhead in the lane for its direction.
    private func trains(routes: [TrainSim.Route], index: [String: Int], count: Int, circular: Bool, colour: Color) -> some View {
        let byId = Dictionary(routes.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        let placed: [(id: Int, y: CGFloat, down: Bool)] = model.trains.diagramPositions(line: line).compactMap { t in
            guard let r = byId[t.route] else { return nil }
            let i = Int(t.at.rounded(.down)), f = t.at - Double(i)
            guard i + 1 < r.stations.count, let a = index[r.stations[i]], let b0 = index[r.stations[i + 1]] else { return nil }
            var b = Double(b0)
            if circular { // across the join between the last stop and the first
                if b - Double(a) > Double(count) / 2 { b -= Double(count) }
                if Double(a) - b > Double(count) / 2 { b += Double(count) }
            }
            var pos = Double(a) + (b - Double(a)) * f
            if circular { pos = (pos.truncatingRemainder(dividingBy: Double(count)) + Double(count)).truncatingRemainder(dividingBy: Double(count)) }
            return (t.id, CGFloat(pos) * Self.rowH + Self.rowH / 2, b > Double(a))
        }
        return ZStack(alignment: .topLeading) {
            ForEach(placed, id: \.id) { t in
                Image(systemName: "arrowtriangle.down.fill")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(colour)
                    .shadow(color: .black.opacity(0.25), radius: 1, y: 0.5)
                    .rotationEffect(.degrees(t.down ? 0 : 180))
                    .position(x: Self.trackX + (t.down ? -Self.laneOffset : Self.laneOffset), y: t.y)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .animation(.linear(duration: 0.25), value: placed.map(\.y))
    }
}

/// Every line as a chip, for opening its diagram.
struct LinesSection: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router

    var body: some View {
        if let lines = model.network?.lines, !lines.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text("Lines").font(.footnote.weight(.bold)).textCase(.uppercase).foregroundStyle(.secondary).padding(.top, 6)
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 6), spacing: 8) {
                    ForEach(lines.map(\.name).sorted(by: lineOrder), id: \.self) { name in
                        Button { router.push(.line(name)) } label: { LineChip(line: name, size: 38) }
                            .buttonStyle(.plain)
                    }
                }
            }
        }
    }
}
