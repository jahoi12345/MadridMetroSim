import CoreLocation
import SwiftUI

/// A station: its lines (each opens the line diagram), how deep the platforms are, the platform displays
/// as Metro draws them, and its exits (shown on the map while this is open).
struct StationView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    let key: String
    @State private var starred = 0

    var body: some View {
        let station = model.stationsByKey[key]
        ScrollView {
            if let station {
                VStack(alignment: .leading, spacing: 14) {
                    header(station)
                    boards
                    exits(station)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
            }
        }
        .navigationTitle(station?.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { map.exits = model.exitsByStation[key] ?? [] }
        .onDisappear { map.exits = [] }
    }

    private func header(_ station: Station) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                ForEach(station.lines.sorted(by: lineOrder), id: \.self) { line in
                    Button { router.push(.line(line)) } label: { LineChip(line: line, size: 28) }
                        .buttonStyle(.plain)
                        .accessibilityHint("Shows the line diagram")
                }
                Spacer()
                if let here = model.location.location {
                    Label("\(walkMinutes(here.distance(from: station.location))) min", systemImage: "figure.walk")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                Button(model.places.favourites.contains(key) ? "Remove from your stations" : "Add to your stations",
                       systemImage: model.places.favourites.contains(key) ? "star.fill" : "star") {
                    model.places.toggleFavourite(key)
                    starred += 1
                }
                .buttonStyle(.glass)
                .labelStyle(.iconOnly)
                .tint(.yellow)
                .sensoryFeedback(.success, trigger: starred)
                Button("How far from here", systemImage: "circle.dashed") {
                    router.push(.reach(ReachOrigin(lat: station.lat, lon: station.lon, name: station.name, station: station.key)))
                    router.detent = .peek
                }
                .buttonStyle(.glass)
                .labelStyle(.iconOnly)
                Button("Directions", systemImage: "arrow.triangle.turn.up.right.diamond.fill") {
                    router.directions(to: Place(name: station.name, detail: "Station", lat: station.lat, lon: station.lon, kind: "station"),
                                      planner: model.planner)
                }
                .buttonStyle(.glassProminent)
                .labelStyle(.iconOnly)
                .accessibilityLabel("Directions to \(station.name)")
            }
            if let depth = platformDepth(station.levels ?? []) {
                Text(depth).font(.subheadline).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var boards: some View {
        let all = model.boardsByStation[key] ?? []
        let lines = Set(all.map(\.line)).sorted(by: lineOrder)
        Ticking(every: 5) { now in
            VStack(alignment: .leading, spacing: 10) {
                if lines.isEmpty {
                    Note(text: model.offline ? "Offline: no live times." : model.liveAt == nil ? "Loading live times…" : "No live displays for this station right now.")
                }
                ForEach(lines, id: \.self) { line in
                    LineDisplays(line: line, boards: all.filter { $0.line == line }, now: now) { router.push(.line(line)) }
                }
                if let at = model.liveAt {
                    Text("Platform displays as of \(at.formatted(date: .omitted, time: .shortened))")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    @ViewBuilder private func exits(_ station: Station) -> some View {
        let exits = model.exitsByStation[key] ?? []
        if !exits.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                Text("Exits (\(exits.count))").font(.headline).padding(.vertical, 10)
                ForEach(Array(exits.enumerated()), id: \.element.id) { i, e in
                    if i > 0 { Divider() }
                    Button {
                        map.show([e.coordinate], minSpanMetres: 160)
                    } label: {
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: e.stepFree ? "figure.roll" : "door.left.hand.open")
                                .font(.body.weight(.semibold))
                                .foregroundStyle(e.stepFree ? Color.blue : Color.secondary)
                                .frame(width: 26)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(e.name).font(.body.weight(.semibold)).foregroundStyle(.primary)
                                Text([e.street, e.corner].compactMap { $0 }.joined(separator: " · "))
                                    .font(.subheadline).foregroundStyle(.secondary)
                                Text(exitHours(e) + " · " + accessText(e)).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer(minLength: 0)
                        }
                        .padding(.vertical, 8)
                        .contentShape(.rect)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 14)
            .padding(.bottom, 4)
            .background(.background.secondary, in: .rect(cornerRadius: 18))
        }
    }

    private func exitHours(_ e: StationExit) -> String {
        if let o = e.opens, let c = e.closes { return "\(o)–\(c)" }
        return String(localized: "hours unknown")
    }

    private func accessText(_ e: StationExit) -> String {
        switch e.accessCode {
        case "S": String(localized: "step-free")
        case "A": String(localized: "step-free (lift)")
        case "R": String(localized: "restricted access")
        case "N": String(localized: "not step-free")
        default: e.access ?? String(localized: "access unknown")
        }
    }
}

/// Platform floors as a rider would say it (CRTM levels: -2 is two floors below the street). A lone 0 is left
/// out: 48 stations have it, Sol among them, so it reads as "not recorded" rather than street level.
func platformDepth(_ levels: [Int]) -> String? {
    guard !levels.isEmpty, levels.contains(where: { $0 != 0 }) else { return nil }
    let below = levels.filter { $0 < 0 }.map { -$0 }.sorted()
    guard let lo = below.first, let hi = below.last else {
        return levels.contains { $0 > 0 } ? String(localized: "Platforms above the street") : String(localized: "Platforms at street level")
    }
    if lo == hi { return String(localized: "Platforms \(lo) floors below the street") }
    return String(localized: "Platforms \(lo)–\(hi) floors below the street")
}

/// One line's platform displays, drawn like Metro de Madrid's: amber dot-matrix text on black, the next
/// train large and the one after ("Siguiente") below. The display text stays in Spanish, as on the real ones.
struct LineDisplays: View {
    @Environment(AppModel.self) private var model
    let line: String
    let boards: [Board]
    let now: Double
    var openLine: () -> Void

    private static let amber = Color(red: 1, green: 0.72, blue: 0.1)

    var body: some View {
        let sorted = boards.sorted { ($0.platform ?? "") < ($1.platform ?? "") }
        let dests = sorted.map(\.destination)
        let showPlatform = Set(dests).count < dests.count // e.g. Line 6, a loop: say which platform is which
        VStack(alignment: .leading, spacing: 8) {
            Button(action: openLine) {
                HStack(spacing: 8) {
                    LineChip(line: line)
                    Text(model.line(line)?.longName ?? "Line \(line)").font(.subheadline.weight(.semibold)).lineLimit(1)
                    Spacer()
                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            ForEach(sorted, id: \.self) { b in
                display(b, showPlatform: showPlatform)
            }
        }
        .padding(12)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
    }

    private func display(_ b: Board, showPlatform: Bool) -> some View {
        let t = b.times(at: now)
        return VStack(alignment: .leading, spacing: 4) {
            if showPlatform, let p = b.platform { Text("Andén \(p)").font(led(12)).opacity(0.7) }
            HStack(alignment: .firstTextBaseline) {
                Text(b.destination).font(led(17)).lineLimit(1).minimumScaleFactor(0.7)
                Spacer(minLength: 8)
                if let first = t.first {
                    if model.liveAt != nil { Image(systemName: "dot.radiowaves.left.and.right").font(.caption2.weight(.bold)) }
                    minutes(first, big: true)
                } else {
                    Text("Sin información").font(led(13)).opacity(0.6)
                }
            }
            if let second = t.second {
                HStack(alignment: .firstTextBaseline) {
                    Text("Siguiente").font(led(13)).opacity(0.75)
                    Spacer()
                    minutes(second, big: false).opacity(0.75)
                }
            }
        }
        .foregroundStyle(Self.amber)
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .background(Color.black, in: .rect(cornerRadius: 10))
        .opacity(t.first == nil ? 0.55 : 1)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spoken(b, t))
    }

    private func spoken(_ b: Board, _ t: (first: Int?, second: Int?)) -> String {
        guard let first = t.first else { return String(localized: "\(b.destination): no information") }
        var s = "\(b.destination): " + (first == 0 ? String(localized: "arriving now") : String(localized: "\(first) minutes"))
        if let second = t.second { s += ", " + String(localized: "then \(second)") }
        return s
    }

    @ViewBuilder private func minutes(_ m: Int, big: Bool) -> some View {
        if m == 0 {
            Text("Llegando").font(led(big ? 17 : 13))
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text("\(m)").font(led(big ? 22 : 14)).contentTransition(.numericText())
                Text("min").font(led(11))
            }
            .animation(.snappy, value: m)
        }
    }

    private func led(_ size: CGFloat) -> Font { .system(size: size, weight: .bold, design: .monospaced) }
}
