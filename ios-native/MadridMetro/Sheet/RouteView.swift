import Charts
import SwiftUI

/// Planning a trip: from / to / when / preferences on top, the options below, most reliable first.
/// Plans again whenever any of those change, and every minute while it's "leave now".
struct RouteView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map
    @State private var taps = 0

    private struct PlanKey: Hashable {
        let from: Endpoint, to: Endpoint?, time: TripTime, prefs: RoutePrefs, hasHere: Bool
    }

    var body: some View {
        let planner = model.planner
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                endpoints
                whenAndPrefs
                results
            }
            .padding(.horizontal, 16)
            .padding(.top, 4)
            .padding(.bottom, 24)
        }
        .navigationTitle("Directions")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if case .place(let p) = planner.to {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        ForEach(SavedPlaces.Slot.allCases) { slot in
                            Button("Save destination as \(slot.rawValue.capitalized)", systemImage: slot.symbol) {
                                model.places.set(slot, p)
                                taps += 1
                            }
                        }
                    } label: { Image(systemName: "ellipsis") }
                }
            }
        }
        .task(id: PlanKey(from: planner.from, to: planner.to, time: planner.time, prefs: planner.prefs,
                          hasHere: model.location.location != nil)) {
            try? await Task.sleep(for: .milliseconds(150)) // settle (e.g. a preference toggled twice)
            guard !Task.isCancelled else { return }
            await planner.plan(here: model.location.location)
            // Leave now: the first train's live time moves, so plan again every minute while this shows.
            while !Task.isCancelled, planner.time == .now {
                try? await Task.sleep(for: .seconds(60))
                guard !Task.isCancelled else { return }
                await planner.plan(here: model.location.location, quiet: true)
            }
        }
        .onChange(of: planner.resultsVersion) { showChosen(fit: true) }
        .onChange(of: planner.selected) { showChosen(fit: false) }
        .onAppear { showChosen(fit: false) }
        .sensoryFeedback(.success, trigger: planner.resultsVersion)
        .sensoryFeedback(.impact(weight: .light), trigger: taps)
    }

    private func showChosen(fit: Bool) {
        let planner = model.planner
        map.route = planner.chosen
        if case .place(let p) = planner.to { map.pin = p } else { map.pin = nil }
        if fit, let it = planner.chosen {
            map.show(it.legs.flatMap(\.coordinates), minSpanMetres: 600)
        }
    }

    // MARK: from / to

    private var endpoints: some View {
        let planner = model.planner
        return HStack(spacing: 10) {
            VStack(spacing: 0) {
                endpointRow(icon: "circle.circle.fill", tint: .blue, text: planner.from.title, placeholder: "") {
                    router.push(.search(.from))
                }
                Divider().padding(.leading, 36)
                endpointRow(icon: "mappin.circle.fill", tint: .red, text: planner.to?.title, placeholder: "Choose destination") {
                    router.push(.search(.to))
                }
            }
            .background(.fill.quaternary, in: .rect(cornerRadius: 16))
            Button {
                taps += 1
                withAnimation(.snappy) { planner.swap() }
            } label: {
                Image(systemName: "arrow.up.arrow.down").font(.body.weight(.semibold)).frame(width: 40, height: 40)
            }
            .buttonStyle(.glass)
            .buttonBorderShape(.circle)
            .disabled(planner.to == nil)
            .accessibilityLabel("Swap start and destination")
        }
    }

    private func endpointRow(icon: String, tint: Color, text: String?, placeholder: LocalizedStringKey, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: icon).foregroundStyle(tint).frame(width: 26)
                if let text {
                    Text(text).foregroundStyle(.primary).lineLimit(1)
                } else {
                    Text(placeholder).foregroundStyle(.secondary)
                }
                Spacer()
            }
            .padding(.horizontal, 12)
            .frame(height: 46)
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
    }

    // MARK: when + preferences

    private var whenAndPrefs: some View {
        @Bindable var planner = model.planner
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Menu {
                    Button("Leave now", systemImage: "clock") { planner.time = .now }
                    Button("Depart at…", systemImage: "arrow.up.right") { planner.time = .depart(defaultTime) }
                    Button("Arrive by…", systemImage: "flag.checkered") { planner.time = .arrive(defaultTime) }
                } label: {
                    chip(whenLabel, systemImage: "clock", on: planner.time != .now)
                }
                Spacer(minLength: 0)
                Button {
                    router.push(.prefs)
                } label: {
                    chip(planner.prefs.isDefault ? "Options" : "Options on", systemImage: "slider.horizontal.3", on: !planner.prefs.isDefault)
                }
                .buttonStyle(.plain)
            }
            .fixedSize(horizontal: false, vertical: true)
            switch planner.time {
            case .now:
                EmptyView()
            case .depart(let d), .arrive(let d):
                DatePicker(planner.time == .arrive(d) ? "Arrive by" : "Leave at", selection: Binding(get: { d }, set: { new in
                    if case .arrive = planner.time { planner.time = .arrive(new) } else { planner.time = .depart(new) }
                }), in: Date().addingTimeInterval(-3600)..., displayedComponents: [.date, .hourAndMinute])
                .datePickerStyle(.compact)
                .font(.subheadline.weight(.semibold))
            }
        }
    }

    private var defaultTime: Date {
        // The next quarter hour, at least 15 minutes ahead.
        let t = Date().addingTimeInterval(15 * 60).timeIntervalSince1970
        return Date(timeIntervalSince1970: (t / 900).rounded(.up) * 900)
    }

    private var whenLabel: LocalizedStringKey {
        switch model.planner.time {
        case .now: "Leave now"
        case .depart: "Depart at"
        case .arrive: "Arrive by"
        }
    }

    private func chip(_ text: LocalizedStringKey, systemImage: String, on: Bool) -> some View {
        Label(text, systemImage: systemImage)
            .font(.subheadline.weight(.semibold))
            .lineLimit(1)
            .fixedSize()
            .padding(.horizontal, 12)
            .frame(height: 34)
            .foregroundStyle(on ? Color.white : Color.primary)
            .background(on ? AnyShapeStyle(.tint) : AnyShapeStyle(.fill.tertiary), in: .capsule)
    }

    // MARK: results

    /// "Plan for 05:40": leave at that time (the plan runs again because the time changed).
    private func planAt(_ leave: Double) {
        taps += 1
        model.planner.time = .depart(Date(timeIntervalSince1970: leave))
    }

    @ViewBuilder private var results: some View {
        let planner = model.planner
        switch planner.status {
        case .idle:
            EmptyView()
        case .planning where planner.result == nil:
            HStack(spacing: 8) { ProgressView(); Note(text: "Finding the best ways…") }.padding(.top, 8)
        case .failed(let text):
            Text(text).font(.subheadline).foregroundStyle(.secondary).padding(.top, 8)
        default:
            if let r = planner.result {
                if r.itineraries.isEmpty {
                    if let ns = r.noService, !ns.isEmpty {
                        NoServiceCard(noService: ns, planAt: planAt)
                    } else {
                        Note(text: "No journey found within walking range. Try points closer to a station or stop.")
                    }
                } else {
                    if planner.status == .planning { ProgressView().frame(maxWidth: .infinity) }
                    // Only a walk was found (nothing to ride): what you could do instead, over the options.
                    if let ns = r.noService, !ns.isEmpty { NoServiceCard(noService: ns, planAt: planAt) }
                    if planner.fromCache, let at = planner.plannedAt {
                        Label("Offline: the plan saved at \(at.formatted(date: .abbreviated, time: .shortened)). Times aren't live.",
                              systemImage: "wifi.slash")
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(.orange)
                    }
                    if let by = r.arriveBy { LeaveChart(result: r, arriveBy: by) }
                    Ticking { now in
                        VStack(spacing: 10) {
                            ForEach(Array(r.itineraries.enumerated()), id: \.element.id) { i, it in
                                Button {
                                    planner.selected = i
                                    router.push(.routeDetail(i))
                                } label: {
                                    RouteCard(itinerary: it, index: i, selected: i == planner.selected, now: now, arriveBy: r.arriveBy)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    if let at = planner.plannedAt, planner.time == .now, !planner.fromCache {
                        Text("Live times as of \(at.formatted(date: .omitted, time: .shortened)), updated every minute.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }
}

/// One option: duration and arrival, the lines, the first train, and any warning.
struct RouteCard: View {
    let itinerary: Itinerary
    let index: Int
    let selected: Bool
    let now: Double
    let arriveBy: Double?

    var body: some View {
        let it = itinerary
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                LegStrip(itinerary: it)
                Spacer(minLength: 8)
                Text("\(it.minutesTypical)").font(.title2.weight(.bold)).monospacedDigit()
                + Text(" min").font(.subheadline).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                if let first = it.firstRide {
                    let h = firstRideHeadline(first, now: now)
                    if h.live { Image(systemName: "dot.radiowaves.left.and.right").foregroundStyle(.green).font(.caption.weight(.bold)) }
                    Text(h.text).foregroundStyle(h.live ? .green : .secondary).lineLimit(1)
                } else {
                    Text("Walk \(Int(it.walkM ?? 0)) m").foregroundStyle(.secondary)
                }
                Spacer(minLength: 6)
                Text("Arrive ~\(clock(it.arriveTypical))").foregroundStyle(.secondary).monospacedDigit()
            }
            .font(.subheadline)
            if arriveBy != nil, let on = it.sim?.onTime {
                Label("\(pct(on)) on time", systemImage: "checkmark.seal").font(.footnote).foregroundStyle(on >= 0.9 ? .green : .orange)
            }
            if let warn = cardBackupText(it) {
                Label(warn, systemImage: "figure.run").font(.footnote).foregroundStyle(.orange)
            }
            if let note = it.alertNote {
                Label(note, systemImage: "exclamationmark.triangle.fill").font(.footnote).foregroundStyle(.orange)
            }
            if let p = it.prefPenaltyMin, p > 0, let why = it.prefReason {
                Text("Ranked as if \(Int(p.rounded())) min slower for your options (\(why))").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
        .overlay {
            RoundedRectangle(cornerRadius: 18).strokeBorder(selected ? Color.accentColor : .clear, lineWidth: 2)
        }
        .contentShape(.rect)
    }
}

/// "When should I leave?" for an arrive-by plan: each option's chance of arriving in time against the
/// minute you leave, and the latest time to leave for a chosen chance.
struct LeaveChart: View {
    let result: PlanResponse
    let arriveBy: Double
    @State private var target = 95
    private static let colours: [Color] = [.blue, .orange, .purple]

    var body: some View {
        let curves = result.itineraries.prefix(3).enumerated().compactMap { i, it in
            it.leaveCurve.flatMap { $0.times.count > 1 ? (i, it, $0) : nil }
        }
        if !curves.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text("When should I leave?").font(.headline)
                if let best = result.leaveCurve?.best?[String(target)] {
                    Text("Leave by \(clock(best.leave)) for \(target)%") .font(.title3.weight(.bold))
                    + Text(curves.count > 1 ? "  option \(best.option + 1)" : "").font(.subheadline).foregroundStyle(.secondary)
                } else {
                    Text("No option reaches \(target)% from these times").font(.subheadline).foregroundStyle(.secondary)
                }
                Picker("Chance", selection: $target) {
                    ForEach([80, 90, 95, 99], id: \.self) { Text("\($0)%").tag($0) }
                }
                .pickerStyle(.segmented)
                Chart {
                    ForEach(curves, id: \.0) { i, it, c in
                        ForEach(Array(zip(c.times, c.onTime)), id: \.0) { t, p in
                            LineMark(x: .value("Leave", Date(timeIntervalSince1970: t)), y: .value("On time", p * 100),
                                     series: .value("Option", i))
                                .foregroundStyle(Self.colours[i % 3])
                                .interpolationMethod(.stepEnd)
                        }
                    }
                    RuleMark(y: .value("Target", target)).foregroundStyle(.secondary).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
                .chartYScale(domain: 0...100)
                .chartYAxis { AxisMarks(values: [0, 50, 100]) { v in AxisGridLine(); AxisValueLabel { Text("\(v.as(Int.self) ?? 0)%") } } }
                .chartXAxis { AxisMarks(values: .automatic(desiredCount: 4)) { _ in AxisGridLine(); AxisValueLabel(format: .dateTime.hour().minute()) } }
                .frame(height: 140)
                if curves.count > 1 {
                    HStack(spacing: 12) {
                        ForEach(curves, id: \.0) { i, it, _ in
                            Label(summaryText(it.summary), systemImage: "circle.fill").font(.caption)
                                .foregroundStyle(Self.colours[i % 3]).lineLimit(1)
                        }
                    }
                }
                Text("Chance of arriving by \(clock(arriveBy)), by the time you leave.").font(.caption).foregroundStyle(.secondary)
            }
            .padding(14)
            .background(.background.secondary, in: .rect(cornerRadius: 18))
            .sensoryFeedback(.selection, trigger: target)
        }
    }
}
