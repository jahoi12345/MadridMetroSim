import SwiftUI

/// A line's badge: its number on its colour.
struct LineChip: View {
    @Environment(AppModel.self) private var model
    let line: String
    var size: CGFloat = 26

    var body: some View {
        let l = model.line(line)
        let white = l?.color.uppercased() == "#FFFFFF"
        Text(line)
            .font(.system(size: size * 0.52, weight: .bold, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(l?.textColor.map { Color(hex: $0) } ?? .white)
            .lineLimit(1)
            .minimumScaleFactor(0.6)
            .padding(.horizontal, line.count > 2 ? 4 : 0)
            .frame(minWidth: size, minHeight: size)
            .background(l.map { Color(hex: $0.color) } ?? .gray, in: .rect(cornerRadius: size * 0.28))
            .overlay { // the R's chip is white: outline it in its blue
                if white { RoundedRectangle(cornerRadius: size * 0.28).strokeBorder(model.color(for: line), lineWidth: 1.5) }
            }
            .accessibilityLabel("Line \(line)")
    }
}

/// One direction of one line at a station: the next two trains.
struct DepartureRow: View {
    let board: Board
    let now: Double

    var body: some View {
        let t = board.times(at: now)
        HStack(spacing: 10) {
            LineChip(line: board.line)
            Text(board.destination)
                .font(.body)
                .lineLimit(1)
            Spacer(minLength: 8)
            if let first = t.first {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    if first == 0 {
                        Text("Now").font(.headline).foregroundStyle(.green)
                    } else {
                        Text("\(first)").font(.title3.weight(.bold)).monospacedDigit().foregroundStyle(.green)
                    }
                    if let second = t.second {
                        Text("\(second)").font(.subheadline).monospacedDigit().foregroundStyle(.secondary)
                    }
                    if first > 0 { Text("min").font(.caption).foregroundStyle(.secondary) }
                }
                .contentTransition(.numericText())
            } else {
                Text("–").foregroundStyle(.secondary)
            }
        }
        .frame(minHeight: 40)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spoken(t))
    }

    /// "Line 1 to Valdecarros: 3 minutes, then 7."
    private func spoken(_ t: (first: Int?, second: Int?)) -> String {
        let head = String(localized: "Line \(board.line) to \(board.destination)")
        guard let first = t.first else { return head + ": " + String(localized: "no time") }
        var s = head + ": " + (first == 0 ? String(localized: "arriving now") : String(localized: "\(first) minutes"))
        if let second = t.second { s += ", " + String(localized: "then \(second)") }
        return s
    }
}

/// A station's current boards, in line order then soonest first.
func activeBoards(_ boards: [Board], now: Double) -> [Board] {
    boards
        .filter { $0.times(at: now).first != nil }
        .sorted {
            if $0.line != $1.line { return lineOrder($0.line, $1.line) }
            return ($0.times(at: now).first ?? 99) < ($1.times(at: now).first ?? 99)
        }
}

/// The current time, ticking every `every` seconds (15 by default) so countdowns move between the server's
/// 20 s refreshes.
struct Ticking<Content: View>: View {
    var every: Double = 15
    @ViewBuilder var content: (Double) -> Content
    var body: some View {
        TimelineView(.periodic(from: .now, by: every)) { ctx in
            content(ctx.date.timeIntervalSince1970 + AppClock.offset)
        }
    }
}

/// A small note in place of content (no live data, location off...).
struct Note: View {
    let text: LocalizedStringKey
    var body: some View {
        Text(text).font(.subheadline).foregroundStyle(.secondary)
    }
}
