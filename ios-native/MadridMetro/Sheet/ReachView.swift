import MapKit
import SwiftUI

/// How far you can get: every place within 30 / 45 / 60 minutes of a station or your location, door to door, as
/// coloured bands on the map (/api/reach: whole minutes per 200 m cell, the median and the 9-in-10 time).
struct ReachView: View {
    @Environment(AppModel.self) private var model
    @Environment(MapController.self) private var map
    let origin: ReachOrigin
    @State private var maxMinutes = 30
    @State private var sure = false // the 9-in-10 time instead of the usual one
    @State private var data: ReachResponse?
    @State private var failed = false

    private struct Key: Hashable { let max: Int; let origin: ReachOrigin }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text("From \(origin.name ?? String(localized: "here")), leaving now").font(.subheadline).foregroundStyle(.secondary)
                Picker("Within", selection: $maxMinutes) {
                    ForEach([30, 45, 60], id: \.self) { Text("\($0) min").tag($0) }
                }
                .pickerStyle(.segmented)
                Picker("Time", selection: $sure) {
                    Text("Usually").tag(false)
                    Text("9 in 10 times").tag(true)
                }
                .pickerStyle(.segmented)
                if let data {
                    legend(data)
                    ForEach(data.assumptions?.prefix(2) ?? [], id: \.self) { Text($0).font(.caption2).foregroundStyle(.secondary) }
                } else if failed {
                    Note(text: "Couldn't load the map. It needs the server: check that Tailscale is on.")
                } else {
                    HStack(spacing: 8) { ProgressView(); Note(text: "Working out how far you can get…") }
                }
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 24)
        }
        .navigationTitle("How far in \(maxMinutes) min")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: Key(max: maxMinutes, origin: origin)) { await load() }
        .onChange(of: sure) { show() }
        .onDisappear { map.reach = nil }
        .sensoryFeedback(.selection, trigger: maxMinutes)
        .sensoryFeedback(.selection, trigger: sure)
    }

    private func legend(_ d: ReachResponse) -> some View {
        let bands = d.bands
        return HStack(spacing: 0) {
            ForEach(Array(bands.enumerated()), id: \.offset) { i, b in
                VStack(spacing: 3) {
                    Rectangle().fill(Color(ReachLayer.color(index: i, of: bands.count))).frame(height: 10)
                    Text("\(Int(b))′").font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
                }
            }
        }
        .clipShape(.rect(cornerRadius: 4))
    }

    private func load() async {
        var q = ["max": String(maxMinutes), "confidence": "0.9"]
        if let s = origin.station { q["station"] = s } else { q["lat"] = String(origin.lat); q["lon"] = String(origin.lon) }
        if AppClock.offset != 0 { q["depart"] = String(Int(AppClock.now)) } // replaying (debug)
        do {
            let (d, _) = try await API.get(ReachResponse.self, "/api/reach", q, snakeCase: true, timeout: 60)
            data = d
            failed = false
            show()
            let g = d.grid
            map.show([CLLocationCoordinate2D(latitude: g.lat0, longitude: g.lon0),
                      CLLocationCoordinate2D(latitude: g.lat0 + g.dlat * Double(g.rows), longitude: g.lon0 + g.dlon * Double(g.cols))],
                     minSpanMetres: 0)
        } catch {
            failed = data == nil
        }
    }

    private func show() {
        guard let data else { return }
        map.reach = ReachLayer(data, quantile: sure ? 1 : 0)
    }
}

/// The reach raster as a picture on the map: one pixel per cell, coloured by its band, drawn smoothed.
final class ReachLayer: Identifiable {
    let id = UUID()
    let image: CGImage
    let rect: MKMapRect

    init?(_ d: ReachResponse, quantile: Int) {
        let g = d.grid
        guard quantile < d.rasters.count, let bytes = Data(base64Encoded: d.rasters[quantile]), bytes.count >= g.rows * g.cols else { return nil }
        var px = [UInt8](repeating: 0, count: g.rows * g.cols * 4)
        let colors = d.bands.indices.map { Self.rgba(index: $0, of: d.bands.count) }
        for r in 0..<g.rows {
            for c in 0..<g.cols {
                let v = Int(bytes[r * g.cols + c])
                guard v != d.unreached, let band = d.bands.firstIndex(where: { Double(v) <= $0 }) else { continue }
                // Row 0 is the southern edge; the picture's first row is the top (north).
                let o = ((g.rows - 1 - r) * g.cols + c) * 4
                let k = colors[band]
                // Premultiplied alpha.
                px[o] = UInt8(Double(k.0) * k.3); px[o + 1] = UInt8(Double(k.1) * k.3); px[o + 2] = UInt8(Double(k.2) * k.3)
                px[o + 3] = UInt8(255 * k.3)
            }
        }
        guard let provider = CGDataProvider(data: Data(px) as CFData),
              let img = CGImage(width: g.cols, height: g.rows, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: g.cols * 4,
                                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                                provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent),
              let smooth = Self.upscale(img, by: 8) else { return nil }
        image = smooth
        let sw = MKMapPoint(CLLocationCoordinate2D(latitude: g.lat0, longitude: g.lon0))
        let ne = MKMapPoint(CLLocationCoordinate2D(latitude: g.lat0 + g.dlat * Double(g.rows), longitude: g.lon0 + g.dlon * Double(g.cols)))
        rect = MKMapRect(x: min(sw.x, ne.x), y: min(sw.y, ne.y), width: abs(ne.x - sw.x), height: abs(ne.y - sw.y))
    }

    /// The cells drawn bigger with bilinear filtering, so the 200 m steps blend into smooth bands at any zoom (the
    /// map's own tile drawing doesn't filter).
    private static func upscale(_ img: CGImage, by k: Int) -> CGImage? {
        guard let ctx = CGContext(data: nil, width: img.width * k, height: img.height * k, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.interpolationQuality = .high
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: img.width * k, height: img.height * k))
        return ctx.makeImage()
    }

    /// Green (close) through yellow to red (the limit).
    static func rgba(index i: Int, of n: Int) -> (UInt8, UInt8, UInt8, Double) {
        let t = n > 1 ? Double(i) / Double(n - 1) : 0
        let hue = 0.33 * (1 - t)
        let c = UIColor(hue: hue, saturation: 0.85, brightness: 0.9, alpha: 1)
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        c.getRed(&r, green: &g, blue: &b, alpha: &a)
        return (UInt8(r * 255), UInt8(g * 255), UInt8(b * 255), 0.42)
    }

    static func color(index i: Int, of n: Int) -> UIColor {
        let k = rgba(index: i, of: n)
        return UIColor(red: CGFloat(k.0) / 255, green: CGFloat(k.1) / 255, blue: CGFloat(k.2) / 255, alpha: 0.8)
    }
}

/// The reach picture as a map overlay.
nonisolated final class ReachOverlay: NSObject, MKOverlay {
    let image: CGImage
    let boundingMapRect: MKMapRect
    var coordinate: CLLocationCoordinate2D { MKMapPoint(x: boundingMapRect.midX, y: boundingMapRect.midY).coordinate }
    init(image: CGImage, rect: MKMapRect) {
        self.image = image
        self.boundingMapRect = rect
    }
}

nonisolated final class ReachRenderer: MKOverlayRenderer {
    override func draw(_ mapRect: MKMapRect, zoomScale: MKZoomScale, in context: CGContext) {
        guard let o = overlay as? ReachOverlay else { return }
        let r = rect(for: o.boundingMapRect)
        context.interpolationQuality = .high // 200 m cells blend into smooth bands
        // CGContext's y axis is flipped against the image's rows.
        context.saveGState()
        context.translateBy(x: r.minX, y: r.maxY)
        context.scaleBy(x: 1, y: -1)
        context.draw(o.image, in: CGRect(x: 0, y: 0, width: r.width, height: r.height))
        context.restoreGState()
    }
}
