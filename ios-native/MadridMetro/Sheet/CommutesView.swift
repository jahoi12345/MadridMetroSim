import Charts
import SwiftUI

/// Your commutes: how your Home ⇄ Work trips (and any others tracked) came out day by day, against what the
/// planner said, and "Track daily", which has the server plan the trip at your usual time every running day so it's
/// scored even when you don't open the app (/api/commute, analysis/commute.py).
struct CommutesView: View {
    @Environment(AppModel.self) private var model
    @State private var report: CommuteReport?
    @State private var failed = false
    @State private var editing: String? // the trip whose "Track daily" form is open
    @State private var saved = 0

    private struct TripBody: Encodable {
        let from: CommutePoint, to: CommutePoint, label: String
    }
    private struct ReportBody: Encodable {
        let trips: [TripBody], days: Int
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if model.places.saved[.home] == nil || model.places.saved[.work] == nil {
                    Note(text: "Set Home and Work to see how your commute does each day.")
                }
                if let report {
                    ForEach(report.trips) { trip in
                        CommuteCard(trip: trip, editing: $editing) { await load() }
                    }
                    if report.trips.isEmpty { Note(text: "No trips to show yet.") }
                    ForEach(report.notes ?? [], id: \.self) { Text($0).font(.caption).foregroundStyle(.secondary) }
                } else if failed {
                    Note(text: "Couldn't load your commutes. They need the server: check that Tailscale is on.")
                } else {
                    HStack(spacing: 8) { ProgressView(); Note(text: "Loading your commutes…") }
                }
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 24)
        }
        .navigationTitle("Your commutes")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    /// Home → Work and Work → Home, from the places saved on this phone; the server adds every tracked trip.
    private var trips: [TripBody] {
        guard let h = model.places.saved[.home], let w = model.places.saved[.work] else { return [] }
        let home = CommutePoint(lat: h.lat, lon: h.lon, name: h.name), work = CommutePoint(lat: w.lat, lon: w.lon, name: w.name)
        let hn = String(localized: "Home"), wn = String(localized: "Work")
        return [TripBody(from: home, to: work, label: "\(hn) → \(wn)"), TripBody(from: work, to: home, label: "\(wn) → \(hn)")]
    }

    private func load() async {
        do {
            report = try await API.send(CommuteReport.self, "POST", "/api/commute", body: ReportBody(trips: trips, days: 30))
            failed = false
        } catch {
            failed = report == nil
        }
    }
}

private struct Ack: Decodable {}

/// One trip: its headline, the days so far as a chart, and tracking.
struct CommuteCard: View {
    let trip: CommuteTrip
    @Binding var editing: String?
    var reload: () async -> Void
    @State private var time = Calendar.current.date(bySettingHour: 8, minute: 15, second: 0, of: .now) ?? .now
    @State private var arrive = false
    @State private var days: Set<Int> = [1, 2, 3, 4, 5]
    @State private var busy = false
    @State private var done = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(trip.label).font(.headline)
            if let h = trip.headline ?? trip.message { Text(h).font(.subheadline) }
            if let n = trip.note { Text(n).font(.caption).foregroundStyle(.secondary) }
            chart
            if let s = trip.summary?.hindsight?.sentence { Text(s).font(.caption).foregroundStyle(.secondary) }
            tracking
        }
        .padding(14)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
        .sensoryFeedback(.success, trigger: done)
    }

    @ViewBuilder private var chart: some View {
        let scored = trip.history.filter { $0.actualMinutes != nil && $0.predicted?.p90 != nil }
        if !scored.isEmpty {
            Chart {
                ForEach(scored) { d in
                    let day = Self.day(d.date)
                    if let p10 = d.predicted?.p10, let p90 = d.predicted?.p90 {
                        RuleMark(x: .value("Day", day, unit: .day), yStart: .value("1 in 10", p10), yEnd: .value("9 in 10", p90))
                            .lineStyle(StrokeStyle(lineWidth: 8, lineCap: .round))
                            .foregroundStyle(.gray.opacity(0.25))
                    }
                    if let p50 = d.predicted?.p50 {
                        PointMark(x: .value("Day", day, unit: .day), y: .value("Usual", p50))
                            .symbol(.circle).symbolSize(20).foregroundStyle(.gray)
                    }
                    PointMark(x: .value("Day", day, unit: .day), y: .value("Took", d.actualMinutes ?? 0))
                        .symbolSize(60)
                        .foregroundStyle(d.late == true ? Color.red : Color.green)
                }
            }
            .chartYAxis { AxisMarks(position: .leading) { v in AxisGridLine(); AxisValueLabel { Text("\(v.as(Int.self) ?? 0)′") } } }
            .chartXAxis { AxisMarks(values: .stride(by: .day, count: max(1, scored.count / 4))) { _ in AxisValueLabel(format: .dateTime.day().month(.abbreviated)) } }
            .frame(height: 130)
            HStack(spacing: 12) {
                Label("Took", systemImage: "circle.fill").foregroundStyle(.green)
                Label("Late", systemImage: "circle.fill").foregroundStyle(.red)
                Label("We said (1 in 10 – 9 in 10)", systemImage: "capsule.fill").foregroundStyle(.gray)
            }
            .font(.caption2)
        }
    }

    @ViewBuilder private var tracking: some View {
        if let t = trip.tracked {
            HStack {
                Label("Tracked daily: \(t.mode == "arrive" ? String(localized: "arrive by") : String(localized: "leave at")) \(t.atTime), \(dayList(t.days))",
                      systemImage: "calendar.badge.clock")
                    .font(.caption)
                Spacer()
                Button("Stop", role: .destructive) { Task { await untrack() } }.font(.caption.weight(.semibold)).disabled(busy)
            }
        } else if editing == trip.key {
            VStack(alignment: .leading, spacing: 8) {
                Picker("", selection: $arrive) {
                    Text("Leave at").tag(false)
                    Text("Arrive by").tag(true)
                }
                .pickerStyle(.segmented)
                DatePicker("Usual time", selection: $time, displayedComponents: .hourAndMinute)
                HStack(spacing: 6) {
                    ForEach(1...7, id: \.self) { d in
                        Button(Self.weekday(d)) { if days.contains(d) { days.remove(d) } else { days.insert(d) } }
                            .font(.caption.weight(.semibold))
                            .frame(width: 34, height: 30)
                            .background(days.contains(d) ? AnyShapeStyle(.tint) : AnyShapeStyle(.fill.tertiary), in: .rect(cornerRadius: 8))
                            .foregroundStyle(days.contains(d) ? .white : .primary)
                            .buttonStyle(.plain)
                    }
                }
                HStack {
                    Button("Cancel") { editing = nil }
                    Spacer()
                    Button("Track daily") { Task { await track() } }.buttonStyle(.glassProminent).disabled(days.isEmpty || busy)
                }
            }
        } else {
            Button("Track daily", systemImage: "calendar.badge.plus") {
                time = Calendar.current.date(bySettingHour: trip.label.hasPrefix(String(localized: "Work")) ? 18 : 8,
                                             minute: trip.label.hasPrefix(String(localized: "Work")) ? 0 : 15, second: 0, of: .now) ?? .now
                editing = trip.key
            }
            .font(.subheadline.weight(.semibold))
        }
    }

    private struct TrackBody: Encodable {
        let from: CommutePoint, to: CommutePoint, label: String, time: String, days: [Int], mode: String
    }

    private func track() async {
        busy = true
        defer { busy = false }
        let hhmm = time.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute(.twoDigits))
        let body = TrackBody(from: trip.from, to: trip.to, label: trip.label, time: hhmm, days: days.sorted(), mode: arrive ? "arrive" : "depart")
        if (try? await API.send(Ack.self, "POST", "/api/commute/track", body: body)) != nil {
            editing = nil
            done += 1
            await reload()
        }
    }

    private func untrack() async {
        busy = true
        defer { busy = false }
        if (try? await API.send(Ack.self, "DELETE", "/api/commute/track", query: ["trip_key": trip.key])) != nil {
            await reload()
        }
    }

    private func dayList(_ d: [Int]) -> String {
        if d == [1, 2, 3, 4, 5] { return String(localized: "weekdays") }
        if d.count == 7 { return String(localized: "every day") }
        return d.map(Self.weekday).joined(separator: " ")
    }

    /// A weekday's short name (ISO: 1 is Monday). 2026-01-05 was a Monday.
    static func weekday(_ d: Int) -> String {
        let date = Calendar(identifier: .gregorian).date(from: DateComponents(year: 2026, month: 1, day: 4 + d, hour: 12)) ?? .now
        return date.formatted(.dateTime.weekday(.abbreviated))
    }

    static func day(_ iso: String) -> Date {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        f.timeZone = TimeZone(identifier: "Europe/Madrid")
        return f.date(from: iso) ?? .now
    }
}
