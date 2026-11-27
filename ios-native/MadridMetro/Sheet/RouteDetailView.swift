import Charts
import SwiftUI

/// One option step by step: walks, rides (live timing, carriage advice, alerts, backup plan), changes, and
/// how much the arrival time varies.
struct RouteDetailView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    let index: Int

    var body: some View {
        let planner = model.planner
        ScrollView {
            if let its = planner.result?.itineraries, index < its.count {
                let it = its[index]
                VStack(alignment: .leading, spacing: 14) {
                    header(it)
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(it.legs.enumerated()), id: \.offset) { i, leg in
                            LegRow(leg: leg, isLast: i == it.legs.count - 1, destination: planner.to?.title,
                                   changesTrainsOnly: it.changesTrainsOnly(at: i))
                        }
                    }
                    .padding(14)
                    .background(.background.secondary, in: .rect(cornerRadius: 18))
                    if let sim = it.sim, let hist = sim.histogram, hist.counts.count > 1 {
                        SpreadView(sim: sim, histogram: hist, start: it.planned.depart, arriveBy: planner.result?.arriveBy)
                    }
                    stepFree(it)
                    ForEach(it.warnings ?? [], id: \.self) { w in
                        Label(w, systemImage: "exclamationmark.triangle").font(.footnote).foregroundStyle(.orange)
                    }
                    goButton(it)
                    ShareTripButton(itinerary: it, destination: planner.to?.title)
                        .frame(maxWidth: .infinity)
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 24)
                .onAppear { planner.selected = index }
            }
        }
        .navigationTitle(model.planner.result.map { r in index < r.itineraries.count ? summaryText(r.itineraries[index].summary) : "" } ?? "")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func goButton(_ it: Itinerary) -> some View {
        Button {
            model.startTrip(it, destination: model.planner.to?.title ?? String(localized: "destination"))
            router.open(.trip, detent: .half)
        } label: {
            Label("Go", systemImage: "location.north.fill")
                .font(.title3.weight(.bold))
                .frame(maxWidth: .infinity, minHeight: 50)
        }
        .buttonStyle(.glassProminent)
        .sensoryFeedback(.success, trigger: model.trip != nil)
    }

    private func header(_ it: Itinerary) -> some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(it.minutesTypical) min").font(.largeTitle.weight(.bold)).monospacedDigit()
                Text("Leave \(clock(it.planned.depart)) · arrive ~\(clock(it.arriveTypical))")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            Spacer()
            if let on = it.sim?.onTime {
                VStack(alignment: .trailing) {
                    Text(pct(on)).font(.title3.weight(.bold)).foregroundStyle(on >= 0.9 ? .green : .orange)
                    Text("on time").font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    @ViewBuilder private func stepFree(_ it: Itinerary) -> some View {
        if model.planner.prefs.stepFree, let sf = it.stepFree {
            let unverified = sf.unverified?.count ?? 0
            Label(unverified == 0 ? "Step-free: every station step is backed by a station model or an operator's flag"
                    : "Step-free, but \(unverified) station steps not verified",
                  systemImage: unverified == 0 ? "figure.roll" : "exclamationmark.triangle")
                .font(.footnote).foregroundStyle(unverified == 0 ? Color.secondary : Color.orange)
        }
    }
}

/// One step: an icon column with a line joining the steps, then what to do.
struct LegRow: View {
    let leg: Leg
    let isLast: Bool
    let destination: String?
    /// A change between two rides of the same line (9 -> 9B at Puerta de Arganda).
    var changesTrainsOnly = false
    @State private var alertsOpen = false

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(spacing: 0) {
                icon.frame(width: 30, height: 30)
                if !isLast {
                    Rectangle()
                        .fill(leg.isRide ? Color(hex: leg.color ?? "#888888") : Color.secondary.opacity(0.35))
                        .frame(width: leg.isRide ? 4 : 2)
                        .frame(maxHeight: .infinity)
                }
            }
            VStack(alignment: .leading, spacing: 5) {
                content
            }
            .padding(.bottom, isLast ? 0 : 16)
            Spacer(minLength: 0)
        }
    }

    @ViewBuilder private var icon: some View {
        switch leg.type {
        case "ride": RideChip(leg: leg, size: 28)
        case "transfer" where leg.isBike:
            Image(systemName: "bicycle").font(.body.weight(.semibold)).foregroundStyle(Color(hex: bikeColorHex))
        case "transfer": Image(systemName: "arrow.triangle.swap").font(.body.weight(.semibold)).foregroundStyle(.secondary)
        default: Image(systemName: "figure.walk").font(.body.weight(.semibold)).foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private var content: some View {
        switch leg.type {
        case "ride":
            switch leg.circular {
            case "clockwise": Text("\(modeName(leg.mode)) \(leg.headsign ?? ""), clockwise").font(.headline)
            case "anticlockwise": Text("\(modeName(leg.mode)) \(leg.headsign ?? ""), anticlockwise").font(.headline)
            default: Text("\(modeName(leg.mode)) towards \(leg.headsign ?? "")").font(.headline)
            }
            if let d = leg.direction {
                if leg.circular == nil {
                    Text("Signed \(d) on the platform").font(.subheadline).foregroundStyle(.secondary)
                } else {
                    Text("Displays say \(d)").font(.subheadline).foregroundStyle(.secondary)
                }
            }
            Text("\(leg.from ?? "") → \(leg.to ?? "")").font(.subheadline)
            Group {
                if leg.stops == 1 { Text("1 stop · \(mins(leg.rideSeconds ?? leg.durationS)) min") }
                else { Text("\(leg.stops ?? 0) stops · \(mins(leg.rideSeconds ?? leg.durationS)) min") }
            }
            .font(.subheadline).foregroundStyle(.secondary)
            HStack(spacing: 4) {
                if leg.live == true { Image(systemName: "dot.radiowaves.left.and.right").foregroundStyle(.green) }
                Text(rideTiming(leg)).foregroundStyle(leg.live == true ? .green : .secondary)
            }
            .font(.subheadline)
            if let c = leg.carriage {
                VStack(alignment: .leading, spacing: 2) {
                    Label(carriageText(c), systemImage: "tram.fill").font(.subheadline.weight(.semibold))
                    Text(carriageDetail(c)).font(.caption).foregroundStyle(.secondary)
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.blue.opacity(0.1), in: .rect(cornerRadius: 12))
            }
            alerts
            if let b = leg.backup { backup(b) }
        case "transfer" where leg.isBike:
            Text("BiciMAD bike to \(leg.to ?? "")").font(.headline)
            Text(bikeDetail).font(.subheadline).foregroundStyle(.secondary)
            Text(bikeCounts).font(.caption).foregroundStyle(.secondary)
        case "transfer":
            // A walk on the street between two stops ("walk"), trains changing on one line, or a change of lines.
            if leg.kind == "walk" {
                Text("Walk to \(leg.to ?? "")").font(.headline)
            } else if changesTrainsOnly {
                Text("Change trains here").font(.headline)
            } else {
                Text("Change lines inside the station").font(.headline)
            }
            // Trains changing across one platform can be 0 m: leave the distance out then.
            Text((leg.metres ?? 0) >= 1 ? "~\(mins(leg.seconds ?? leg.durationS)) min · \(Int(leg.metres ?? 0)) m · \(changeSource(leg))"
                    : "~\(mins(leg.seconds ?? leg.durationS)) min · \(changeSource(leg))")
                .font(.subheadline).foregroundStyle(.secondary)
            stepFree
        default:
            let to = leg.to == "Destination" ? (destination ?? String(localized: "destination")) : (leg.to ?? "")
            Text("Walk to \(to)").font(.headline)
            Text(walkDetail).font(.subheadline).foregroundStyle(.secondary)
            stepFree
        }
    }

    private var bikeDetail: String {
        let km = ((leg.bikeMetres ?? 0) / 1000).formatted(.number.precision(.fractionLength(1)))
        return String(localized: "~\(mins(leg.seconds ?? leg.durationS)) min · \(km) km · take a bike at \(leg.from ?? "")")
    }

    /// The live counts, or where to check them.
    private var bikeCounts: String {
        if let b = leg.bikes, let d = leg.docks {
            return String(localized: "Now \(b) bikes there, \(d) free docks at the end · incl. 1 min to unlock, 1 min to dock")
        }
        return String(localized: "Check the BiciMAD app for bikes and docks · incl. 1 min to unlock, 1 min to dock")
    }

    private var walkDetail: String {
        var parts = [String(localized: "\(mins(leg.seconds ?? leg.durationS)) min"), "\(Int(leg.metres ?? 0)) m"]
        if let via = leg.via { parts.append(String(localized: "exit \(via)")) }
        if let e = leg.entryS, e >= 60 { parts.append(String(localized: "incl. ~\(mins(e)) min in the station")) }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private var stepFree: some View {
        if let sf = leg.stepFree, let text = sf.text {
            Label(text, systemImage: sf.level == "no" ? "figure.stairs" : "figure.roll")
                .font(.caption).foregroundStyle(sf.level == "no" ? .orange : .secondary)
        }
    }

    @ViewBuilder private var alerts: some View {
        let list = leg.alerts ?? [], works = leg.roadworks ?? []
        if let top = list.first {
            Button {
                withAnimation(.snappy) { alertsOpen.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.triangle.fill")
                    Text((top.summary ?? top.header ?? "") + (list.count > 1 ? " · +\(list.count - 1) more" : "")).lineLimit(2)
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.down").rotationEffect(.degrees(alertsOpen ? 180 : 0))
                }
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(top.severity == "info" ? Color.secondary : Color.orange)
            }
            .buttonStyle(.plain)
            if alertsOpen {
                ForEach(list) { a in
                    VStack(alignment: .leading, spacing: 3) {
                        if let h = a.header { Text(h).font(.subheadline.weight(.semibold)) }
                        Text("Notice · \(alertWhen(a))").font(.caption).foregroundStyle(.secondary)
                        if let d = a.description, d != a.header { Text(d).font(.caption) }
                        if let s = a.url, let url = URL(string: s) { Link("Map of the change (PDF)", destination: url).font(.caption) }
                    }
                    .padding(10)
                    .background(.orange.opacity(0.1), in: .rect(cornerRadius: 12))
                }
            }
        }
        if let w = works.first {
            Label("Roadworks on the way\(works.count > 1 ? " (\(works.count))" : ""): \(w.description ?? w.type ?? "")",
                  systemImage: "cone.fill")
                .font(.caption).foregroundStyle(.secondary).lineLimit(3)
        }
    }

    private func backup(_ b: Backup) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if let h = b.hurry { Label(hurryText(h), systemImage: "figure.run").font(.subheadline.weight(.semibold)).foregroundStyle(.orange) }
            Text(missText(leg, b)).font(.caption)
            if let a = b.alternative { Text(alternativeText(a)).font(.caption.weight(.semibold)) }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.fill.quaternary, in: .rect(cornerRadius: 12))
    }
}

/// How much the arrival time varies over the simulated trips.
struct SpreadView: View {
    let sim: Sim
    let histogram: Histogram
    let start: Double
    let arriveBy: Double?

    var body: some View {
        let bins = zip(histogram.edges, histogram.edges.dropFirst()).enumerated().map { i, e in
            (from: start + e.0 * 60, to: start + e.1 * 60, count: histogram.counts[i])
        }
        VStack(alignment: .leading, spacing: 8) {
            Text("Arrival").font(.headline)
            if let p50 = sim.arriveP50, let p90 = sim.arriveP90 {
                Text("Usually \(clock(p50)) · 9 in 10 by \(clock(p90))").font(.subheadline).foregroundStyle(.secondary)
            }
            Chart {
                ForEach(Array(bins.enumerated()), id: \.offset) { _, b in
                    RectangleMark(xStart: .value("From", Date(timeIntervalSince1970: b.from)),
                                  xEnd: .value("To", Date(timeIntervalSince1970: b.to)),
                                  yStart: .value("None", 0), yEnd: .value("Trips", b.count))
                        .foregroundStyle(arriveBy.map { b.from >= $0 ? Color.orange : Color.accentColor } ?? Color.accentColor)
                }
                if let by = arriveBy {
                    RuleMark(x: .value("Arrive by", Date(timeIntervalSince1970: by)))
                        .foregroundStyle(.secondary).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
            }
            .chartYAxis(.hidden)
            .chartXAxis { AxisMarks(values: .automatic(desiredCount: 4)) { _ in AxisValueLabel(format: .dateTime.hour().minute()) } }
            .frame(height: 90)
            Text("From \(sim.runs ?? 1000) simulated trips.").font(.caption).foregroundStyle(.secondary)
        }
        .padding(14)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
    }
}

/// Travel preferences. Changing one plans again.
struct PrefsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        @Bindable var planner = model.planner
        Form {
            Section("Walking speed") {
                Picker("Walking speed", selection: $planner.prefs.walkSpeed) {
                    Text("Slow").tag(1.0)
                    Text("Normal").tag(RoutePrefs.defaultSpeed)
                    Text("Fast").tag(1.6)
                }
                .pickerStyle(.segmented)
            }
            Section {
                toggle("Fewer changes", "Each change counts as 5 extra minutes when ranking", $planner.prefs.fewerChanges)
                toggle("Less walking", "Each minute walked counts double; also looks for stops close by", $planner.prefs.lessWalking)
                toggle("Avoid buses", "No EMT buses", $planner.prefs.avoidBus)
                toggle("Avoid Cercanías", "No Renfe Cercanías trains", $planner.prefs.avoidCercanias)
                toggle("Step-free", "Only lifts, ramps and level routes: no stairs or escalators", $planner.prefs.stepFree)
                toggle("Include BiciMAD", "Public bikes: all the way, or to and from the train (live bikes and docks when leaving now)",
                       $planner.prefs.bicimad)
            }
            if !planner.prefs.isDefault {
                Button("Reset to defaults", role: .destructive) { planner.prefs = RoutePrefs() }
            }
        }
        .scrollContentBackground(.hidden)
        .navigationTitle("Options")
        .navigationBarTitleDisplayMode(.inline)
        .sensoryFeedback(.selection, trigger: planner.prefs)
    }

    private func toggle(_ title: LocalizedStringKey, _ help: LocalizedStringKey, _ on: Binding<Bool>) -> some View {
        Toggle(isOn: on) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                Text(help).font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}
