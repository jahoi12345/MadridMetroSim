import MapKit
import SwiftUI

/// Lets SwiftUI move the map (centre on you, show the whole network, show a place) without owning it.
@Observable
final class MapController {
    @ObservationIgnored weak var mapView: MKMapView?
    /// Height of the sheet covering the bottom of the map, so "centre" means the part still showing.
    /// It's the map's bottom layout margin, which MapKit already leaves out when it frames a region (and keeps
    /// the Apple Maps logo above).
    @ObservationIgnored var bottomInset: CGFloat = 0 {
        didSet { mapView?.layoutMargins.bottom = bottomInset }
    }
    var pin: Place?
    /// The trip option on show: drawn over the network, which fades back while it's there.
    var route: Itinerary?
    /// A station's exits, shown while its page is open.
    var exits: [StationExit] = []
    /// The line whose diagram is open: the others fade back.
    var focusLine: String?
    /// The "how far can I get" picture, while that page is open.
    var reach: ReachLayer?
    /// Keep the map on you as you move (trip mode).
    var follow = false
    var showTrains = UserDefaults.standard.object(forKey: "showTrains") as? Bool ?? true {
        didSet { UserDefaults.standard.set(showTrains, forKey: "showTrains") }
    }

    private var padding: UIEdgeInsets { UIEdgeInsets(top: 70, left: 30, bottom: 30, right: 30) }

    func show(_ coordinates: [CLLocationCoordinate2D], minSpanMetres: Double = 900, animated: Bool = true) {
        guard let mapView, !coordinates.isEmpty else { return }
        var rect = MKMapRect.null
        for c in coordinates {
            let p = MKMapPoint(c)
            rect = rect.union(MKMapRect(x: p.x, y: p.y, width: 0, height: 0))
        }
        let minSide = minSpanMetres * MKMapPointsPerMeterAtLatitude(coordinates[0].latitude)
        rect = rect.insetBy(dx: -max(0, (minSide - rect.width) / 2), dy: -max(0, (minSide - rect.height) / 2))
        mapView.setVisibleMapRect(rect, edgePadding: padding, animated: animated)
    }

    func showNetwork() {
        // Central Madrid with the whole Metro around it, rather than the far ends of the suburban lines.
        show([CLLocationCoordinate2D(latitude: 40.33, longitude: -3.80), CLLocationCoordinate2D(latitude: 40.50, longitude: -3.58)], minSpanMetres: 0)
    }
}

/// The map: muted Apple Maps, the Metro lines in their colours, stations and live trains.
struct MetroMapView: UIViewRepresentable {
    @Environment(\.colorScheme) private var scheme
    let model: AppModel
    let controller: MapController
    var onSelectStation: (Station) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> MKMapView {
        let map = MKMapView()
        let config = MKStandardMapConfiguration(elevationStyle: .flat, emphasisStyle: .muted)
        config.pointOfInterestFilter = .excludingAll
        map.preferredConfiguration = config
        map.showsUserLocation = true
        map.showsCompass = true
        map.isPitchEnabled = false
        map.delegate = context.coordinator
        map.register(StationAnnotationView.self, forAnnotationViewWithReuseIdentifier: StationAnnotationView.id)
        map.register(TrainAnnotationView.self, forAnnotationViewWithReuseIdentifier: TrainAnnotationView.id)
        map.setRegion(MKCoordinateRegion(center: CLLocationCoordinate2D(latitude: 40.4168, longitude: -3.7038),
                                         latitudinalMeters: 6000, longitudinalMeters: 6000), animated: false)
        controller.mapView = map
        map.layoutMargins = UIEdgeInsets(top: 0, left: 8, bottom: controller.bottomInset, right: 8)
        context.coordinator.map = map
        context.coordinator.startLoop()
        return map
    }

    func updateUIView(_ map: MKMapView, context: Context) {
        let c = context.coordinator
        c.parent = self
        if let network = model.network, c.drawnVersion != model.networkVersion || c.drawnScheme != scheme {
            c.drawnVersion = model.networkVersion
            c.drawnScheme = scheme
            c.casing = scheme == .dark ? UIColor(white: 0.13, alpha: 1) : .white
            c.draw(network)
        }
        c.syncPin(controller.pin)
        c.syncRoute(controller.route)
        c.syncExits(controller.exits)
        c.syncFocus(controller.focusLine)
        c.syncReach(controller.reach)
        let mode: MKUserTrackingMode = controller.follow ? .follow : .none
        if map.userTrackingMode != mode { map.setUserTrackingMode(mode, animated: true) }
        c.trainsVisible = controller.showTrains
    }

    static func dismantleUIView(_ map: MKMapView, coordinator: Coordinator) { coordinator.stopLoop() }

    final class Coordinator: NSObject, MKMapViewDelegate {
        var parent: MetroMapView
        weak var map: MKMapView?
        var drawnVersion = -1
        var drawnScheme: ColorScheme?
        /// Under each line, so crossings read: white on the light map, the map's own dark grey on the dark one.
        var casing: UIColor = .white
        private var stationAnnotations: [StationAnnotation] = []
        private var trainAnnotations: [Int: TrainAnnotation] = [:]
        private var pinAnnotation: MKPointAnnotation?
        private var routeOverlays: [MKOverlay] = []
        private var routeId: String?
        private var link: CADisplayLink?
        private var lastTick: CFTimeInterval = 0
        private var zoomTier = -1
        var trainsVisible = true {
            didSet { if !trainsVisible, let map { map.removeAnnotations(Array(trainAnnotations.values)); trainAnnotations = [:] } }
        }

        init(_ parent: MetroMapView) { self.parent = parent }

        // MARK: network

        func draw(_ network: Network) {
            guard let map else { return }
            map.removeOverlays(map.overlays)
            routeOverlays = []
            routeId = nil
            reachOverlay = nil
            reachId = nil
            map.removeAnnotations(stationAnnotations)
            // A white casing under every line first, then the colours, so crossings stay readable.
            var casings: [MKOverlay] = [], colours: [MKOverlay] = []
            for line in network.lines {
                let polylines = line.paths.map { path -> MKPolyline in
                    let coords = path.map(\.coordinate)
                    return MKPolyline(coordinates: coords, count: coords.count)
                }
                let casing = LineOverlay(polylines, color: self.casing, width: 6.5, line: line.name)
                let colour = LineOverlay(polylines, color: UIColor(hex: line.drawColor), width: 3.5, line: line.name)
                casings.append(casing)
                colours.append(colour)
            }
            map.addOverlays(casings, level: .aboveRoads)
            map.addOverlays(colours, level: .aboveRoads)
            stationAnnotations = network.stations.map { StationAnnotation($0) }
            map.addAnnotations(stationAnnotations)
            zoomTier = -1
            updateZoomTier()
            syncRoute(parent.controller.route)
            syncReach(parent.controller.reach)
        }

        /// Draw an option's legs: rides in their colour on a white casing, walks dotted.
        func syncRoute(_ it: Itinerary?) {
            guard let map, it?.id != routeId else { return }
            routeId = it?.id
            map.removeOverlays(routeOverlays)
            routeOverlays = []
            if let it {
                var casings: [MKOverlay] = [], lines: [MKOverlay] = []
                for leg in it.legs where leg.coordinates.count >= 2 {
                    let c = leg.coordinates
                    if leg.isRide {
                        casings.append(RouteOverlay(c, color: casing, width: 9))
                        lines.append(RouteOverlay(c, color: UIColor(hex: leg.color ?? "#888888"), width: 5.5))
                    } else if leg.isBike {
                        casings.append(RouteOverlay(c, color: casing, width: 7.5))
                        lines.append(RouteOverlay(c, color: UIColor(hex: bikeColorHex), width: 4.5))
                    } else {
                        lines.append(RouteOverlay(c, color: .systemBlue, width: 4, dashed: true))
                    }
                }
                routeOverlays = casings + lines
                map.addOverlays(routeOverlays, level: .aboveLabels)
            }
            refreshNetworkAlpha()
        }

        /// The network fades back while a route or the reach map shows.
        private func refreshNetworkAlpha() {
            guard let map else { return }
            let alpha: CGFloat = routeId == nil && reachId == nil ? 1 : 0.3
            networkAlpha = alpha
            for o in map.overlays {
                guard let l = o as? LineOverlay, let r = map.renderer(for: o) as? MKOverlayPathRenderer else { continue }
                r.alpha = self.alpha(for: l)
                r.setNeedsDisplay()
            }
            for a in stationAnnotations { map.view(for: a)?.alpha = max(alpha, 0.45) }
        }
        private var networkAlpha: CGFloat = 1
        private var focusLine: String?
        private var exitAnnotations: [ExitAnnotation] = []

        func syncExits(_ exits: [StationExit]) {
            guard let map, exits.map(\.id) != exitAnnotations.map(\.exit.id) else { return }
            map.removeAnnotations(exitAnnotations)
            exitAnnotations = exits.map(ExitAnnotation.init)
            map.addAnnotations(exitAnnotations)
        }

        private var reachOverlay: ReachOverlay?
        private var reachId: UUID?

        func syncReach(_ layer: ReachLayer?) {
            guard let map, layer?.id != reachId else { return }
            reachId = layer?.id
            if let reachOverlay { map.removeOverlay(reachOverlay) }
            reachOverlay = nil
            if let layer {
                let o = ReachOverlay(image: layer.image, rect: layer.rect)
                map.insertOverlay(o, at: 0, level: .aboveRoads) // under the lines
                reachOverlay = o
            }
            refreshNetworkAlpha()
        }

        func syncFocus(_ line: String?) {
            guard let map, line != focusLine else { return }
            focusLine = line
            for o in map.overlays {
                guard let l = o as? LineOverlay, let r = map.renderer(for: o) as? MKOverlayPathRenderer else { continue }
                r.alpha = alpha(for: l)
                r.setNeedsDisplay()
            }
        }

        private func alpha(for l: LineOverlay) -> CGFloat {
            if let focusLine, l.line != focusLine { return 0.2 }
            return networkAlpha
        }

        func syncPin(_ place: Place?) {
            guard let map else { return }
            if pinAnnotation?.coordinate.latitude == place?.lat && pinAnnotation?.coordinate.longitude == place?.lon { return }
            if let pinAnnotation { map.removeAnnotation(pinAnnotation) }
            pinAnnotation = nil
            if let place {
                let a = MKPointAnnotation()
                a.coordinate = place.coordinate
                a.title = place.name
                map.addAnnotation(a)
                pinAnnotation = a
            }
        }

        /// 0: city (lines only), 1: dots, 2: dots with names.
        private func updateZoomTier() {
            guard let map else { return }
            let metresAcross = map.visibleMapRect.width / MKMapPointsPerMeterAtLatitude(map.centerCoordinate.latitude)
            let tier = metresAcross > 14_000 ? 0 : metresAcross > 3_000 ? 1 : 2
            guard tier != zoomTier else { return }
            zoomTier = tier
            for a in stationAnnotations {
                (map.view(for: a) as? StationAnnotationView)?.apply(tier: tier)
            }
        }

        // MARK: trains

        func startLoop() {
            let link = CADisplayLink(target: self, selector: #selector(tick))
            link.preferredFrameRateRange = CAFrameRateRange(minimum: 15, maximum: 30, preferred: 30)
            link.add(to: .main, forMode: .common)
            self.link = link
        }

        func stopLoop() { link?.invalidate(); link = nil }

        @objc private func tick(_ link: CADisplayLink) {
            let now = link.timestamp
            let dt = lastTick == 0 ? 0 : min(0.5, now - lastTick)
            lastTick = now
            guard let map, trainsVisible, parent.model.trainsReady else { return }
            let positions = parent.model.trains.step(dt: dt)
            var seen = Set<Int>()
            let cameraHeading = map.camera.heading * .pi / 180
            for p in positions {
                seen.insert(p.id)
                let coord = p.point.coordinate
                let names = trainText(p)
                if let a = trainAnnotations[p.id] {
                    a.coordinate = coord
                    if a.subtitle != names.1 { a.subtitle = names.1 }
                    if let h = p.heading { a.heading = h }
                    if let v = map.view(for: a) as? TrainAnnotationView {
                        v.rotate(a.heading - cameraHeading)
                        v.alpha = trainAlpha(a.line)
                    }
                } else {
                    let a = TrainAnnotation(id: p.id, line: p.line, color: UIColor(hex: lineHex(p.line)), coordinate: coord)
                    a.heading = p.heading ?? 0
                    a.title = names.0
                    a.subtitle = names.1
                    trainAnnotations[p.id] = a
                    map.addAnnotation(a)
                }
            }
            let gone = trainAnnotations.keys.filter { !seen.contains($0) }
            if !gone.isEmpty {
                map.removeAnnotations(gone.compactMap { trainAnnotations[$0] })
                for id in gone { trainAnnotations[id] = nil }
            }
        }

        /// A train's callout: "Line 1 → Valdecarros", "Next: Sol · 1 min".
        private func trainText(_ p: TrainSim.Position) -> (String, String) {
            let next = parent.model.stationsByKey[p.nextStation]?.name ?? p.nextStation
            let eta = p.etaS < 45 ? String(localized: "arriving") : String(localized: "\(Int((p.etaS / 60).rounded())) min")
            return (String(localized: "Line \(p.line) → \(p.destination)"), String(localized: "Next: \(next) · \(eta)"))
        }

        /// With a line's diagram open, the other lines' trains fade back with their lines.
        private func trainAlpha(_ line: String) -> CGFloat {
            if let focusLine { return line == focusLine ? 1 : 0.15 }
            return routeId == nil && reachId == nil ? 1 : 0.3
        }

        private func lineHex(_ line: String) -> String {
            parent.model.network?.lines.first { $0.name == line }?.drawColor ?? "#888888"
        }

        // MARK: MKMapViewDelegate

        func mapView(_ mapView: MKMapView, rendererFor overlay: MKOverlay) -> MKOverlayRenderer {
            if overlay is ReachOverlay { return ReachRenderer(overlay: overlay) }
            if let route = overlay as? RouteOverlay {
                let r = MKPolylineRenderer(polyline: route)
                r.strokeColor = route.color
                r.lineWidth = route.width
                r.lineCap = .round
                r.lineJoin = .round
                if route.dashed { r.lineDashPattern = [0.1, 8] }
                return r
            }
            guard let line = overlay as? LineOverlay else { return MKOverlayRenderer(overlay: overlay) }
            let r = MKMultiPolylineRenderer(multiPolyline: line)
            r.strokeColor = line.color
            r.lineWidth = line.width
            r.lineCap = .round
            r.lineJoin = .round
            r.alpha = alpha(for: line)
            return r
        }

        func mapView(_ mapView: MKMapView, viewFor annotation: MKAnnotation) -> MKAnnotationView? {
            switch annotation {
            case let s as StationAnnotation:
                let v = mapView.dequeueReusableAnnotationView(withIdentifier: StationAnnotationView.id, for: s) as! StationAnnotationView
                v.configure(s, tier: max(zoomTier, 0))
                v.alpha = max(networkAlpha, 0.45)
                return v
            case let t as TrainAnnotation:
                let v = mapView.dequeueReusableAnnotationView(withIdentifier: TrainAnnotationView.id, for: t) as! TrainAnnotationView
                v.configure(t)
                v.rotate(t.heading - mapView.camera.heading * .pi / 180)
                v.alpha = trainAlpha(t.line)
                return v
            case let e as ExitAnnotation:
                let v = MKMarkerAnnotationView(annotation: e, reuseIdentifier: nil)
                v.markerTintColor = e.exit.stepFree ? .systemBlue : .darkGray
                v.glyphImage = UIImage(systemName: e.exit.stepFree ? "figure.roll" : "door.left.hand.open")
                v.displayPriority = .required
                v.titleVisibility = .adaptive
                return v
            case is MKPointAnnotation:
                let v = MKMarkerAnnotationView(annotation: annotation, reuseIdentifier: nil)
                v.markerTintColor = .systemRed
                v.displayPriority = .required
                return v
            default:
                return nil
            }
        }

        func mapView(_ mapView: MKMapView, regionDidChangeAnimated animated: Bool) { updateZoomTier() }
        func mapViewDidChangeVisibleRegion(_ mapView: MKMapView) { updateZoomTier() }

        func mapView(_ mapView: MKMapView, didSelect annotation: MKAnnotation) {
            if annotation is TrainAnnotation { // its callout stays open, following it
                UISelectionFeedbackGenerator().selectionChanged()
                return
            }
            if let s = annotation as? StationAnnotation {
                parent.onSelectStation(s.station)
            }
            mapView.deselectAnnotation(annotation, animated: false)
        }
    }
}

/// All of one line's paths, drawn with one renderer.
nonisolated final class LineOverlay: MKMultiPolyline {
    var color: UIColor = .gray
    var width: CGFloat = 3
    var line = ""
    convenience init(_ polylines: [MKPolyline], color: UIColor, width: CGFloat, line: String) {
        self.init(polylines)
        self.color = color
        self.width = width
        self.line = line
    }
}

/// One leg of the trip on show.
nonisolated final class RouteOverlay: MKPolyline {
    var color: UIColor = .systemBlue
    var width: CGFloat = 5
    var dashed = false
    convenience init(_ coords: [CLLocationCoordinate2D], color: UIColor, width: CGFloat, dashed: Bool = false) {
        self.init(coordinates: coords, count: coords.count)
        self.color = color
        self.width = width
        self.dashed = dashed
    }
}
