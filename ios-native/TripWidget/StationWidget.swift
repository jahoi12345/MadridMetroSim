import AppIntents
import SwiftUI
import WidgetKit

/// A home-screen widget: a station you pick, with its next trains from the live platform displays. It counts down
/// minute by minute from one fetch and asks for a fresh one every 15 minutes (WidgetKit's budget allows about that).

private enum WidgetAPI {
    #if targetEnvironment(simulator)
    static let base = URL(string: "http://localhost:8000")!
    #else
    static let base = URL(string: "http://localhost:8000")!
    #endif

    static func get<T: Decodable>(_ type: T.Type, _ path: String) async throws -> T {
        var r = URLRequest(url: base.appending(path: path))
        r.timeoutInterval = 12
        let (data, _) = try await URLSession.shared.data(for: r)
        return try JSONDecoder().decode(T.self, from: data)
    }
}

private struct WNetwork: Decodable {
    struct S: Decodable { let key: String; let name: String; let lines: [String] }
    let stations: [S]
}

private struct WLive: Decodable {
    struct B: Decodable {
        let line: String
        let station_key: String
        let platform: String?
        let destination: String
        let next_min: Double?
        let following_min: Double?
        let issued_at: Double?
        let status: String?
        let next_now: Double?
        let following_now: Double?
        let polled_at: Double?
    }
    let boards: [B]
}

/// The lines' badge colours (from /api/network), so the widget needn't fetch the whole network to draw them.
private let lineColors: [String: (String, String)] = [
    "1": ("#2DBEF0", "#FFFFFF"), "2": ("#ED1C24", "#FFFFFF"), "3": ("#FFD000", "#000000"), "4": ("#B65518", "#FFFFFF"),
    "5": ("#8FD400", "#FFFFFF"), "6": ("#98989B", "#FFFFFF"), "7": ("#EE7518", "#FFFFFF"), "8": ("#EC82B1", "#FFFFFF"),
    "9": ("#A60084", "#FFFFFF"), "10": ("#005AA9", "#FFFFFF"), "11": ("#009B3A", "#FFFFFF"), "12": ("#A49800", "#FFFFFF"),
    "R": ("#FFFFFF", "#005AA9"), "ML1": ("#3A7DDA", "#FFFFFF"), "ML2": ("#A60084", "#FFFFFF"), "ML3": ("#ED1C24", "#FFFFFF"),
    "ML4": ("#7DB713", "#FFFFFF"),
]

struct StationEntity: AppEntity {
    /// "KEY|Name": the name travels with the id, so a configured widget resolves without the server.
    let id: String
    let name: String
    var key: String { String(id.split(separator: "|", maxSplits: 1).first ?? "") }
    init(key: String, name: String) {
        id = "\(key)|\(name)"
        self.name = name
    }
    init(id: String) {
        self.id = id
        let parts = id.split(separator: "|", maxSplits: 1).map(String.init)
        name = parts.count > 1 ? parts[1] : parts.first ?? id
    }
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Station"
    static let defaultQuery = StationQuery()
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(name)") }
}

struct StationQuery: EntityStringQuery {
    private func all() async -> [StationEntity] {
        guard let n = try? await WidgetAPI.get(WNetwork.self, "/api/network") else { return [] }
        return n.stations.map { StationEntity(key: $0.key, name: $0.name) }.sorted { $0.name < $1.name }
    }
    func entities(for identifiers: [String]) async throws -> [StationEntity] {
        identifiers.map { StationEntity(id: $0) }
    }
    func entities(matching string: String) async throws -> [StationEntity] {
        let q = string.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
        return await all().filter { $0.name.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil).contains(q) }
    }
    func suggestedEntities() async throws -> [StationEntity] { await all() }
    func defaultResult() async -> StationEntity? { StationEntity(key: "SOL", name: "Sol") }
}

struct SelectStationIntent: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "Station"
    static let description = IntentDescription("The next trains at a station, from the platform displays.")
    @Parameter(title: "Station") var station: StationEntity?
}

struct Departure: Hashable {
    let line: String
    let destination: String
    let first: Int
    let second: Int?
}

struct StationEntry: TimelineEntry {
    let date: Date
    let station: String
    var key = ""

    let departures: [Departure]
    let live: Bool
}

struct StationProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> StationEntry {
        StationEntry(date: .now, station: "Sol", departures: [
            Departure(line: "1", destination: "Valdecarros", first: 2, second: 6),
            Departure(line: "2", destination: "Cuatro Caminos", first: 4, second: 9),
            Departure(line: "3", destination: "Moncloa", first: 1, second: 5),
        ], live: true)
    }

    func snapshot(for configuration: SelectStationIntent, in context: Context) async -> StationEntry {
        context.isPreview ? placeholder(in: context) : await entries(for: configuration).first ?? placeholder(in: context)
    }

    func timeline(for configuration: SelectStationIntent, in context: Context) async -> Timeline<StationEntry> {
        var list = await entries(for: configuration)
        // Each display only knows its next two trains: stop at the last minute that still has some, and ask for a fresh
        // fetch from there, rather than show "no trains" from old data.
        if let last = list.lastIndex(where: { !$0.departures.isEmpty }) { list = Array(list.prefix(last + 1)) }
        let next = list.count > 1 ? list[list.count - 1].date.addingTimeInterval(60) : Date().addingTimeInterval(15 * 60)
        return Timeline(entries: list, policy: .after(next))
    }

    /// One fetch, then an entry a minute for the next 15 minutes with the countdowns moved on.
    private func entries(for config: SelectStationIntent) async -> [StationEntry] {
        let station = config.station ?? StationEntity(key: "SOL", name: "Sol")
        let now = Date()
        guard let live = try? await WidgetAPI.get(WLive.self, "/api/live") else {
            return [StationEntry(date: now, station: station.name, key: station.key, departures: [], live: false)]
        }
        let boards = live.boards.filter { $0.station_key == station.key }
        return (0..<15).map { k in
            let at = now.addingTimeInterval(Double(k) * 60)
            let t = at.timeIntervalSince1970
            let deps: [Departure] = boards.compactMap { b in
                // Each display's trains as times; as the first one goes, the one after moves up.
                let times = trainTimes(b).filter { $0 >= t - 30 }.sorted()
                guard let first = times.first else { return nil }
                let mins = { (x: Double) in max(0, Int(((x - t) / 60).rounded())) }
                return Departure(line: b.line, destination: b.destination, first: mins(first), second: times.dropFirst().first.map(mins))
            }
            .sorted { lineRank($0.line) != lineRank($1.line) ? lineRank($0.line) < lineRank($1.line) : $0.first < $1.first }
            return StationEntry(date: at, station: station.name, key: station.key, departures: deps, live: true)
        }
    }

    /// A display's next two trains as times (a blank "próximo" leaves the nearest in "siguiente"; a display without
    /// an issue time counts from when it was polled).
    private func trainTimes(_ b: WLive.B) -> [Double] {
        if let issued = b.issued_at {
            if b.next_min == nil, let f = b.following_min { return [issued + f * 60] }
            return [b.next_min, b.following_min].compactMap { $0 }.map { issued + $0 * 60 }
        }
        guard let polled = b.polled_at, b.status == "arriving" || b.status == "countdown" else { return [] }
        return [b.next_now, b.following_now].compactMap { $0 }.map { polled + $0 * 60 }
    }

    /// Lines in their usual order: 1–12, then R, then Metro Ligero.
    private func lineRank(_ n: String) -> (Int, Int) {
        (n.hasPrefix("ML") ? 1 : 0, n == "R" ? 99 : Int(n.replacingOccurrences(of: "ML", with: "")) ?? 0)
    }
}

struct StationWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: StationEntry

    var body: some View {
        switch family {
        case .accessoryInline: inline
        case .accessoryRectangular: rectangular
        default: home
        }
    }

    /// Lock screen, one line above the clock: "Sol · L1 3′ · L2 5′".
    private var inline: some View {
        let parts = entry.departures.prefix(2).map { "\(Int($0.line) != nil ? "L" : "")\($0.line) \($0.first)′" }
        return Text(([entry.station] + parts).joined(separator: " · "))
            .containerBackground(.clear, for: .widget)
            .widgetURL(link)
    }

    /// Lock screen, under the clock: the station and its next three trains.
    private var rectangular: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(entry.station).font(.headline).widgetAccentable().lineLimit(1)
            if entry.departures.isEmpty {
                Text(entry.live ? "No trains on the displays right now." : "Can't reach the server.").font(.caption).lineLimit(2)
            }
            ForEach(entry.departures.prefix(3), id: \.self) { d in
                HStack(spacing: 4) {
                    Text(d.line).font(.caption.weight(.bold)).frame(minWidth: 18, alignment: .leading)
                    Text(d.destination).font(.caption).lineLimit(1)
                    Spacer(minLength: 2)
                    Text(d.first == 0 ? String(localized: "now") : "\(d.first)′").font(.caption.weight(.semibold)).monospacedDigit()
                }
            }
        }
        .containerBackground(.clear, for: .widget)
        .widgetURL(link)
    }

    private var link: URL? {
        URL(string: "madridmetro://station/\(entry.key.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? "")")
    }

    private var home: some View {
        let rows = family == .systemSmall ? 3 : family == .systemLarge ? 10 : 4
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(entry.station).font(.headline).lineLimit(1)
                Spacer(minLength: 4)
                if entry.live && !entry.departures.isEmpty {
                    Image(systemName: "dot.radiowaves.left.and.right").font(.caption2.weight(.bold)).foregroundStyle(.green)
                }
            }
            if entry.departures.isEmpty {
                Text(entry.live ? "No trains on the displays right now." : "Can't reach the server.")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer(minLength: 0)
            } else {
                ForEach(entry.departures.prefix(rows), id: \.self) { d in
                    HStack(spacing: 6) {
                        badge(d.line)
                        Text(d.destination).font(.caption).lineLimit(1)
                        Spacer(minLength: 2)
                        Text(d.first == 0 ? String(localized: "now") : "\(d.first)′")
                            .font(.callout.weight(.bold)).monospacedDigit().foregroundStyle(.green)
                        if family != .systemSmall, let s = d.second {
                            Text("\(s)′").font(.caption).monospacedDigit().foregroundStyle(.secondary)
                        }
                    }
                }
                Spacer(minLength: 0)
            }
        }
        .containerBackground(.fill.tertiary, for: .widget)
        .widgetURL(link)
    }

    private func badge(_ line: String) -> some View {
        let c = lineColors[line] ?? ("#888888", "#FFFFFF")
        return Text(line)
            .font(.system(size: 11, weight: .bold, design: .rounded))
            .foregroundStyle(Color(hex: c.1))
            .frame(minWidth: 20, minHeight: 20)
            .padding(.horizontal, line.count > 2 ? 2 : 0)
            .background(Color(hex: c.0), in: .rect(cornerRadius: 5))
            .overlay { if c.0 == "#FFFFFF" { RoundedRectangle(cornerRadius: 5).strokeBorder(Color(hex: c.1), lineWidth: 1) } }
    }
}

struct StationWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "StationWidget", intent: SelectStationIntent.self, provider: StationProvider()) { entry in
            StationWidgetView(entry: entry)
        }
        .configurationDisplayName("Station departures")
        .description("The next trains at a station, from the platform displays.")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .accessoryRectangular, .accessoryInline])
    }
}
