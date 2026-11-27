import SwiftUI

/// "Share ETA": makes a live ETA link for an option or the trip under way (TripShare) and offers it in a sheet, with
/// the system share sheet (ShareLink) and a copy button. Says plainly that only the tailnet can open it for now.
struct ShareTripButton: View {
    @Environment(AppModel.self) private var model
    let itinerary: Itinerary
    let destination: String?
    /// In trip mode: the trip the link follows (its progress is posted to the link).
    var trip: TripSession?
    @State private var showing = false

    var body: some View {
        Button("Share ETA", systemImage: "square.and.arrow.up") { showing = true }
            .buttonStyle(.glass)
            .sheet(isPresented: $showing) {
                ShareTripSheet(itinerary: itinerary, destination: destination, trip: trip)
                    .presentationDetents([.medium, .large])
            }
    }
}

private struct ShareTripSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let itinerary: Itinerary
    let destination: String?
    let trip: TripSession?
    @State private var link: ShareLinkInfo?
    @State private var failed = false
    @State private var copied = false

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 14) {
                Text("Anyone with the link sees this trip on a map, where you probably are and when you should arrive.")
                    .font(.subheadline).foregroundStyle(.secondary)
                if let link, let url = URL(string: link.url) {
                    Text(link.url).font(.footnote.monospaced()).textSelection(.enabled).lineLimit(2)
                        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                        .background(.fill.tertiary, in: .rect(cornerRadius: 10))
                    HStack {
                        ShareLink(item: url, subject: Text("My arrival time"), message: Text(message)) {
                            Label("Send link", systemImage: "square.and.arrow.up").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.glassProminent)
                        Button(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc") {
                            UIPasteboard.general.string = link.url
                            copied = true
                        }
                        .buttonStyle(.glass)
                    }
                    Label("Only people on your Tailscale network (tailnet) can open this link for now.", systemImage: "lock.shield")
                        .font(.subheadline.weight(.semibold)).foregroundStyle(.orange)
                    Text("The link stops working at \(clock(link.expiresAt)). It shows the trip only: the first \(TripShare.hiddenStartM) m of your walk are left off the map.")
                        .font(.caption).foregroundStyle(.secondary)
                } else if failed {
                    Label("Couldn't make a link. Check the connection and try again.", systemImage: "wifi.exclamationmark")
                        .foregroundStyle(.orange)
                    Button("Try again") { Task { await make() } }
                } else {
                    ProgressView("Making a link…").frame(maxWidth: .infinity)
                }
                Spacer(minLength: 0)
            }
            .padding(20)
            .navigationTitle("Share live ETA")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .task { await make() }
        .sensoryFeedback(.success, trigger: copied)
    }

    private var message: String {
        String(localized: "On my way to \(destination ?? String(localized: "destination")), arriving about \(clock(trip?.arriveAt ?? itinerary.arriveTypical)).")
    }

    /// The link for this option: the one made already (trip or option), else a new one.
    private func make() async {
        failed = false
        let now = AppClock.now
        if let existing = trip?.share ?? model.shares[itinerary.id], existing.expiresAt > now + 60 {
            link = existing
            trip?.share = existing
            return
        }
        do {
            let made = try await TripShare.create(itinerary, destination: destination)
            model.shares[itinerary.id] = made
            link = made
            if let trip {
                trip.share = made
                TripShare.postIfDue(trip, now: AppClock.now) // the link starts from where the trip is
            }
        } catch {
            failed = true
        }
    }
}
