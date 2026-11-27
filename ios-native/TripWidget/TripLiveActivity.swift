import ActivityKit
import SwiftUI
import WidgetKit

@main
struct TripWidgetBundle: WidgetBundle {
    var body: some Widget {
        TripLiveActivity()
        StationWidget()
    }
}

/// The trip on the lock screen and in the Dynamic Island: what to do now, the line, and a countdown that iOS
/// ticks by itself (the app only updates it when the step or the live prediction changes).
struct TripLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: TripAttributes.self) { context in
            LockScreenView(attributes: context.attributes, state: context.state)
                .activityBackgroundTint(Color.black.opacity(0.55))
                .activitySystemActionForegroundColor(.white)
                .widgetURL(URL(string: "madridmetro://trip"))
        } dynamicIsland: { context in
            let s = context.state
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Badge(state: s, size: 40).padding(.leading, 4)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Countdown(state: s).font(.title2.weight(.bold)).padding(.trailing, 4)
                }
                DynamicIslandExpandedRegion(.center) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.title).font(.headline).lineLimit(2)
                        Text(s.detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    HStack {
                        ProgressView(value: s.progress).tint(lineTint(s))
                        Text("Arrive \(s.arrive, style: .time)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                }
            } compactLeading: {
                Badge(state: s, size: 22)
            } compactTrailing: {
                Countdown(state: s).font(.caption.weight(.bold)).frame(maxWidth: 52)
            } minimal: {
                Badge(state: s, size: 22)
            }
            .keylineTint(lineTint(s))
            .widgetURL(URL(string: "madridmetro://trip"))
        }
    }
}

private func lineTint(_ s: TripAttributes.ContentState) -> Color {
    s.lineColor.map { Color(hex: $0) } ?? .blue
}

/// The line badge for waits and rides, else an icon for the step.
private struct Badge: View {
    let state: TripAttributes.ContentState
    let size: CGFloat

    var body: some View {
        if let line = state.line, ["wait", "ride", "change", "walk"].contains(state.kind) {
            Text(line)
                .font(.system(size: size * 0.5, weight: .bold, design: .rounded))
                .minimumScaleFactor(0.5)
                .foregroundStyle(Color(hex: state.lineTextColor ?? "#FFFFFF"))
                .frame(minWidth: size, minHeight: size)
                .background(Color(hex: state.lineColor ?? "#888888"), in: .rect(cornerRadius: size * 0.28))
        } else {
            Image(systemName: icon(state.kind))
                .font(.system(size: size * 0.55, weight: .semibold))
                .frame(width: size, height: size)
        }
    }

    private func icon(_ kind: String) -> String {
        switch kind {
        case "walk": "figure.walk"
        case "wait": "clock.fill"
        case "ride": "tram.fill"
        case "change": "arrow.triangle.swap"
        case "bike": "bicycle"
        case "arrive": "flag.checkered"
        default: "figure.walk.departure"
        }
    }
}

/// Counts down to the step's moment by itself; green when it's from the live displays.
private struct Countdown: View {
    let state: TripAttributes.ContentState

    var body: some View {
        if let to = state.countdownTo, to.timeIntervalSinceNow > 3600 {
            // A trip started for later: its time, not a timer of hundreds of minutes.
            Text(state.kind == "leave" ? "Leaves \(to.formatted(date: .omitted, time: .shortened))" : "\(to.formatted(date: .omitted, time: .shortened))")
                .monospacedDigit()
                .multilineTextAlignment(.trailing)
        } else if let to = state.countdownTo, to > .now {
            Text(timerInterval: Date.now...to, countsDown: true, showsHours: false)
                .monospacedDigit()
                .multilineTextAlignment(.trailing)
                .foregroundStyle(state.live ? .green : .primary)
        } else if state.kind == "arrive" {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        } else {
            Text("now").foregroundStyle(state.live ? .green : .primary)
        }
    }
}

private struct LockScreenView: View {
    let attributes: TripAttributes
    let state: TripAttributes.ContentState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .center, spacing: 12) {
                Badge(state: state, size: 44)
                VStack(alignment: .leading, spacing: 2) {
                    Text(state.title).font(.headline).lineLimit(2)
                    Text(state.detail).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 4)
                Countdown(state: state).font(.system(size: 30, weight: .bold, design: .rounded))
            }
            HStack(spacing: 8) {
                ProgressView(value: state.progress).tint(lineTint(state))
                Text("\(attributes.destination) · \(state.arrive, style: .time)")
                    .font(.caption.monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .padding(16)
        .foregroundStyle(.white)
    }
}

extension Color {
    init(hex: String) {
        let s = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        let v = UInt64(s, radix: 16) ?? 0x888888
        self.init(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }
}
