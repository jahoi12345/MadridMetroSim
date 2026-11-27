import SwiftUI

/// Following a trip: the step under way as a big card with its countdown, then the steps still to come.
/// The map follows you with the route drawn; a haptic marks each new step.
struct TripView: View {
    @Environment(AppModel.self) private var model
    @Environment(SheetRouter.self) private var router
    @Environment(MapController.self) private var map

    var body: some View {
        ScrollView {
            if let trip = model.trip {
                Ticking(every: 1) { now in
                    VStack(alignment: .leading, spacing: 14) {
                        StepCard(state: trip.contentState(now: now), now: now - AppClock.offset)
                        aheadNotes(trip, now: now)
                        actions(trip, now: now)
                        upcoming(trip, now: now)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 24)
                .sensoryFeedback(.impact(weight: .heavy), trigger: trip.stepVersion)
            } else {
                Note(text: "No trip in progress.").padding()
            }
        }
        .navigationTitle(model.trip.map { "To \($0.destination)" } ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            map.route = model.trip?.itinerary
            map.follow = true
        }
        .onDisappear { map.follow = false }
    }

    /// For the ride you're waiting for (or on): which carriage, and any service alert on it.
    @ViewBuilder private func aheadNotes(_ trip: TripSession, now: Double) -> some View {
        if let r = trip.steps.firstIndex(where: { $0.kind == .ride && $0.end > now }) {
            let leg = trip.steps[r].leg
            if let c = leg.carriage, (trip.current.map { trip.steps[$0].kind != .ride } ?? true) {
                Label(carriageText(c), systemImage: "tram.fill")
                    .font(.subheadline.weight(.semibold))
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(.blue.opacity(0.1), in: .rect(cornerRadius: 14))
            }
            ForEach(leg.alerts ?? []) { a in
                Label(a.summary ?? a.header ?? "", systemImage: "exclamationmark.triangle.fill")
                    .font(.subheadline)
                    .foregroundStyle(a.severity == "info" ? Color.secondary : Color.orange)
            }
        }
    }

    @ViewBuilder private func actions(_ trip: TripSession, now: Double) -> some View {
        HStack(spacing: 10) {
            if let i = trip.current, [.wait, .ride].contains(trip.steps[i].kind),
               trip.steps[i].kind == .wait || now - trip.steps[i].start < 150 {
                Button("Missed it", systemImage: "arrow.uturn.backward") { trip.missed(now: now, model: model) }
                    .buttonStyle(.glass)
            }
            ShareTripButton(itinerary: trip.itinerary, destination: trip.destination, trip: trip)
            Spacer()
            Button("End trip", systemImage: "xmark", role: .destructive) {
                model.endTrip()
                router.home()
            }
            .buttonStyle(.glass)
        }
        .font(.subheadline.weight(.semibold))
    }

    private func upcoming(_ trip: TripSession, now: Double) -> some View {
        let from = trip.finished ? trip.steps.count : (trip.current ?? -1) + 1
        return VStack(alignment: .leading, spacing: 0) {
            ForEach(trip.steps.filter { $0.id >= from && !($0.kind == .wait && $0.end - $0.start < 20) }) { s in
                HStack(spacing: 12) {
                    Group {
                        if s.kind == .ride { RideChip(leg: s.leg, size: 24) }
                        else if s.leg.isBike { Image(systemName: "bicycle").foregroundStyle(Color(hex: bikeColorHex)) }
                        else { Image(systemName: icon(s.kind)).foregroundStyle(.secondary) }
                    }
                    .frame(width: 34)
                    Text(stepText(s, trip: trip)).font(.subheadline).lineLimit(2)
                    Spacer(minLength: 6)
                    Text(clock(s.start)).font(.subheadline.monospacedDigit()).foregroundStyle(s.live ? .green : .secondary)
                }
                .padding(.vertical, 9)
                if s.id < trip.steps.count - 1 { Divider().padding(.leading, 46) }
            }
            HStack(spacing: 12) {
                Image(systemName: "flag.checkered").frame(width: 34)
                Text(trip.destination).font(.subheadline.weight(.semibold))
                Spacer()
                Text("~\(clock(trip.arriveAt))").font(.subheadline.monospacedDigit().weight(.semibold))
            }
            .padding(.vertical, 9)
        }
        .padding(.horizontal, 14)
        .background(.background.secondary, in: .rect(cornerRadius: 18))
    }

    private func icon(_ k: TripSession.Step.Kind) -> String {
        switch k {
        case .walk: "figure.walk"
        case .wait: "clock"
        case .ride: "tram.fill"
        case .change: "arrow.triangle.swap"
        }
    }

    private func stepText(_ s: TripSession.Step, trip: TripSession) -> String {
        let l = s.leg
        switch s.kind {
        case .walk: return String(localized: "Walk to \(l.to == "Destination" ? trip.destination : (l.to ?? ""))")
        case .wait: return String(localized: "Wait at \(l.from ?? "")")
        case .ride: return l.stops == 1 ? String(localized: "1 stop to \(l.to ?? "")") : String(localized: "\(l.stops ?? 0) stops to \(l.to ?? "")")
        case .change:
            if l.isBike { return String(localized: "Cycle to \(l.to ?? "")") }
            if l.kind == "walk" { return String(localized: "Walk to \(l.to ?? "")") }
            return trip.changesTrainsOnly(s.id) ? String(localized: "Change trains at \(l.from ?? "")")
                : String(localized: "Change at \(l.from ?? "")")
        }
    }
}

/// The step under way, as on the Live Activity: what to do, the line, and a big countdown.
struct StepCard: View {
    let state: TripAttributes.ContentState
    let now: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                badge
                VStack(alignment: .leading, spacing: 3) {
                    Text(state.title).font(.title2.weight(.bold)).fixedSize(horizontal: false, vertical: true)
                    if !state.detail.isEmpty { Text(state.detail).font(.subheadline).foregroundStyle(.secondary) }
                }
                Spacer(minLength: 0)
            }
            HStack(alignment: .firstTextBaseline) {
                if let to = state.countdownTo {
                    let s = max(0, to.timeIntervalSince1970 - now)
                    // More than an hour away (a trip started for later): the time, not "623 min".
                    Text(countdownText(seconds: s, kind: state.kind, at: to.timeIntervalSince1970 + AppClock.offset))
                        .font(.system(size: s > countdownMaxS ? 28 : 44, weight: .bold, design: .rounded)).monospacedDigit()
                        .lineLimit(1).minimumScaleFactor(0.6)
                        .contentTransition(.numericText(countsDown: true))
                        .foregroundStyle(state.live ? .green : .primary)
                    if state.live { Label("live", systemImage: "dot.radiowaves.left.and.right").font(.caption.weight(.bold)).foregroundStyle(.green) }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 0) {
                    Text("Arrive").font(.caption).foregroundStyle(.secondary)
                    Text(state.arrive, style: .time).font(.headline.monospacedDigit())
                }
            }
            ProgressView(value: state.progress).tint(state.lineColor.map { Color(hex: $0) } ?? .accentColor)
        }
        .padding(16)
        .background(.background.secondary, in: .rect(cornerRadius: 22))
        .animation(.snappy, value: state.title)
    }

    @ViewBuilder private var badge: some View {
        if let line = state.line, ["wait", "ride"].contains(state.kind) {
            Text(line)
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(Color(hex: state.lineTextColor ?? "#FFFFFF"))
                .frame(minWidth: 44, minHeight: 44)
                .padding(.horizontal, line.count > 2 ? 4 : 0)
                .background(Color(hex: state.lineColor ?? "#888888"), in: .rect(cornerRadius: 12))
        } else {
            Image(systemName: tripIcon(state.kind))
                .font(.system(size: 22, weight: .semibold))
                .frame(width: 44, height: 44)
                .background(.fill.tertiary, in: .rect(cornerRadius: 12))
        }
    }
}

/// A countdown longer than this shows the time instead ("Leaves at 10:30").
let countdownMaxS: Double = 3600

/// The step card's big countdown: "45 s", "12 min", or for a moment more than an hour away its time ("Leaves at 10:30"
/// before the trip starts, else "At 10:30"). `at`: that moment on the trip's clock.
func countdownText(seconds s: Double, kind: String, at: Double) -> String {
    if s < 60 { return String(localized: "\(Int(s)) s") }
    if s > countdownMaxS {
        return kind == "leave" ? String(localized: "Leaves at \(clock(at))") : String(localized: "At \(clock(at))")
    }
    return String(localized: "\(Int((s / 60).rounded(.down))) min")
}

func tripIcon(_ kind: String) -> String {
    switch kind {
    case "bike": "bicycle"
    case "walk": "figure.walk"
    case "wait": "clock.fill"
    case "ride": "tram.fill"
    case "change": "arrow.triangle.swap"
    case "arrive": "flag.checkered"
    default: "figure.walk.departure"
    }
}
