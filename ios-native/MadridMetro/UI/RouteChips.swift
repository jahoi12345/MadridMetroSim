import SwiftUI

/// BiciMAD legs on the map and in the strips (green, as on the web).
let bikeColorHex = "#1A9E5A"

/// A ride's badge in a route: Metro lines as the usual rounded square, buses and Cercanías as a pill with a
/// small mode icon, all in the colour the planner gives the leg.
struct RideChip: View {
    let leg: Leg
    var size: CGFloat = 24

    var body: some View {
        let colour = Color(hex: leg.color ?? "#888888")
        let text = Color(hex: leg.textColor ?? "#FFFFFF")
        HStack(spacing: 3) {
            if let icon = modeIcon { Image(systemName: icon).font(.system(size: size * 0.45, weight: .bold)) }
            Text(leg.line ?? "")
                .font(.system(size: size * 0.52, weight: .bold, design: .rounded))
                .lineLimit(1)
        }
        .foregroundStyle(text)
        .padding(.horizontal, leg.mode == "metro" && (leg.line ?? "").count <= 2 ? 0 : 6)
        .frame(minWidth: size, minHeight: size)
        .background(colour, in: .rect(cornerRadius: leg.mode == "metro" ? size * 0.28 : size / 2))
        .accessibilityLabel("\(modeName(leg.mode)) \(leg.line ?? "")")
    }

    private var modeIcon: String? {
        switch leg.mode {
        case "emt": "bus.fill"
        case "cercanias": "train.side.front.car"
        case "metro_ligero": "tram.fill"
        default: nil
        }
    }
}

/// An option at a glance: walk minutes and ride chips, joined by chevrons.
struct LegStrip: View {
    let itinerary: Itinerary

    var body: some View {
        let parts = itinerary.legs.filter { ($0.type != "transfer" || $0.isBike) && !($0.type == "walk" && ($0.seconds ?? 0) < 60) }
        HStack(spacing: 4) {
            ForEach(Array(parts.enumerated()), id: \.offset) { i, l in
                if i > 0 { Image(systemName: "chevron.compact.right").font(.caption).foregroundStyle(.tertiary) }
                if l.isRide {
                    RideChip(leg: l)
                } else if l.isBike {
                    HStack(spacing: 2) {
                        Image(systemName: "bicycle").font(.footnote.weight(.bold))
                        Text("\(mins(l.seconds ?? 0))").font(.footnote.weight(.semibold)).monospacedDigit()
                    }
                    .foregroundStyle(Color(hex: bikeColorHex))
                    .accessibilityLabel(Text("BiciMAD bike, \(mins(l.seconds ?? 0)) min"))
                } else {
                    HStack(spacing: 1) {
                        Image(systemName: "figure.walk").font(.footnote.weight(.semibold))
                        Text("\(mins(l.seconds ?? 0))").font(.footnote.weight(.semibold)).monospacedDigit()
                    }
                    .foregroundStyle(.secondary)
                }
            }
        }
        .lineLimit(1)
    }
}
