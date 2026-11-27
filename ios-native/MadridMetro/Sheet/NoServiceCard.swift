import SwiftUI

/// When nothing can be ridden (after the last train, a suburb with no night bus): the last departure that still got
/// there, the next one (a button plans it), and how far you can get tonight. The web's route/TripNotes.jsx NoService.
struct NoServiceCard: View {
    let noService: NoService
    /// Plan again leaving at this time (the next departure's).
    let planAt: (Double) -> Void

    var body: some View {
        let ns = noService
        VStack(alignment: .leading, spacing: 10) {
            Label("No connection at this time", systemImage: "moon.zzz.fill")
                .font(.headline)
            ForEach(Array(noServiceSentences(ns).enumerated()), id: \.offset) { _, s in
                Text(s).font(.subheadline).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if let next = ns.next {
                Button {
                    planAt(next.leave)
                } label: {
                    Label("Plan for \(clock(next.leave))", systemImage: "clock.arrow.circlepath")
                        .font(.subheadline.weight(.semibold))
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .padding(.top, 2)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.fill.quaternary, in: .rect(cornerRadius: 16))
    }
}

/// A line as the card names it: "Line 3" for the Metro, "C4", "N14", "ML1" otherwise (as the web does).
func noServiceLineName(mode: String?, line: String?) -> String {
    let l = line ?? ""
    return mode == "metro" ? String(localized: "Line \(l)") : l
}

/// The card's sentences, from the fields (in the app's language, whatever language the plan was asked in).
func noServiceSentences(_ ns: NoService) -> [String] {
    func lines(_ t: NoServiceTrip) -> String {
        (t.lines ?? []).map { noServiceLineName(mode: $0.mode, line: $0.line) }.joined(separator: " → ")
    }
    var out: [String] = []
    if let last = ns.last {
        out.append(String(localized: "The last departure that still got you there tonight was \(clock(last.leave)) (\(lines(last)), arriving \(clock(last.arrive)))."))
    }
    if let next = ns.next {
        out.append(String(localized: "The next one leaves at \(clock(next.leave)) (\(lines(next))), arriving \(clock(next.arrive))."))
    }
    if let reach = ns.reach {
        let rides = (reach.rides ?? []).map { noServiceLineName(mode: $0.mode, line: $0.line) }.joined(separator: " → ")
        let km = Int(((reach.leftM ?? 0) / 1000).rounded())
        out.append(String(localized: "Tonight you can get as far as \(reach.name) (\(rides), arriving \(clock(reach.arrive))); no night bus beyond there, about \(km) km left in a straight line: a taxi from there."))
    }
    return out
}
