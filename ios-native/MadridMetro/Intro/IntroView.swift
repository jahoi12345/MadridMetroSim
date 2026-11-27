import AVFoundation
import MapKit
import SceneKit
import SwiftUI

/// The intro, as on the web (docs/intro-animation-plan.md): the network draws itself where the map shows it (the
/// full intro only), then your Serie 8000 comes at you down a track at 45 degrees, passes close on your right, and
/// the app is there when it has gone. Piano, rumble and clacks from one rendered soundtrack; haptics as it passes.
/// Shown in a window of its own above everything (the sheet included), then removed.
@MainActor
enum IntroPresenter {
    enum Mode { case full, short }
    private static var window: UIWindow?

    static let modeKey = "introMode" // "short" (default) or "off"
    static let seenKey = "introSeen"

    /// At launch: the full intro the first time, then the short one unless it's off (or Reduce Motion is on).
    static func showAtLaunch(map: MapController, model: AppModel) {
        let d = UserDefaults.standard
        if UIAccessibility.isReduceMotionEnabled { return }
        if !d.bool(forKey: seenKey) {
            d.set(true, forKey: seenKey)
            show(.full, map: map, model: model)
        } else if d.string(forKey: modeKey) ?? "short" != "off" {
            show(.short, map: map, model: model)
        }
    }

    static func show(_ mode: Mode, map: MapController, model: AppModel) {
        guard window == nil, let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first else { return }
        let w = UIWindow(windowScene: scene)
        w.windowLevel = .alert + 1
        w.backgroundColor = .clear
        let host = UIHostingController(rootView: IntroView(mode: mode, lines: { openerLines(map: map, model: model) }) { dismiss() })
        host.view.backgroundColor = .clear
        w.rootViewController = host
        w.isHidden = false
        window = w
    }

    static func dismiss() {
        window?.isHidden = true
        window = nil
    }

    /// The network's lines in screen points: central Madrid with the whole Metro around it, fitted to the screen
    /// (the far ends of the suburban lines may run off the edges).
    private static func openerLines(map: MapController, model: AppModel) -> [OpenerLine] {
        guard let lines = model.network?.lines else { return [] }
        let screen = UIScreen.main.bounds.size
        let sw = MKMapPoint(CLLocationCoordinate2D(latitude: 40.33, longitude: -3.78))
        let ne = MKMapPoint(CLLocationCoordinate2D(latitude: 40.52, longitude: -3.58))
        let w = ne.x - sw.x, h = sw.y - ne.y
        let k = min((screen.width - 24) / w, (screen.height - 160) / h)
        let ox = (screen.width - w * k) / 2, oy = (screen.height - h * k) / 2
        let project = { (c: CLLocationCoordinate2D) -> CGPoint in
            let p = MKMapPoint(c)
            return CGPoint(x: ox + (p.x - sw.x) * k, y: oy + (p.y - ne.y) * k)
        }
        return lines.sorted { lineOrder($0.name, $1.name) }.map { l in
            OpenerLine(name: l.name, color: Color(hex: l.drawColor),
                       paths: l.paths.map { $0.filter { $0.count >= 2 }.map { project($0.coordinate) } })
        }
    }
}

struct OpenerLine: Identifiable {
    var id: String { name }
    let name: String
    let color: Color
    let paths: [[CGPoint]]
    var length: CGFloat { paths.reduce(0) { $0 + polylineLength($1) } }
}

private func polylineLength(_ pts: [CGPoint]) -> CGFloat {
    zip(pts, pts.dropFirst()).reduce(0) { $0 + hypot($1.1.x - $1.0.x, $1.1.y - $1.0.y) }
}

struct IntroView: View {
    let mode: IntroPresenter.Mode
    /// The opener's lines, once the network is there (on a first launch it's still on its way).
    let lines: () -> [OpenerLine]
    var done: () -> Void
    @State private var openerLines: [OpenerLine] = []

    static let openerS = 3.4
    static let rushS = 2.3
    /// The app shows through from the settling phrase's first note until the tail clears the screen.
    static let reveal: ClosedRange<Double> = (0.985 - 0.56 / 2.3)...0.92

    @State private var start = Date.distantFuture // set when the piece begins
    @State private var player: AVAudioPlayer?
    @State private var rush = RushScene()
    @State private var finished = false

    var body: some View {
        TimelineView(.animation) { ctx in
            let t = ctx.date.timeIntervalSince(start)
            let rushT = mode == .full && !openerLines.isEmpty ? t - Self.openerS : t
            let p = min(1, max(0, rushT / Self.rushS))
            let fade = 1 - smoothstep(Self.reveal.lowerBound, Self.reveal.upperBound, p)
            ZStack {
                Color(.systemBackground)
                if mode == .full { opener(t: t) }
                if rushT > -0.3 {
                    RushSceneView(rush: rush)
                        .onChange(of: p) { _, p in rush.update(progress: p) }
                }
            }
            .opacity(fade)
            .ignoresSafeArea()
            .onChange(of: rushT >= Self.rushS) { _, over in if over { finish() } }
        }
        .overlay(alignment: .topTrailing) {
            Button("Skip") { finish() }
                .buttonStyle(.glass)
                .padding(.trailing, 16)
                .padding(.top, 8)
        }
        .task {
            rush.update(progress: 0)
            let model = Task { await rush.loadTrain() }
            if mode == .full {
                // Wait for the network (at most 2 s); without it, straight to the train.
                for _ in 0..<20 where lines().isEmpty { try? await Task.sleep(for: .milliseconds(100)) }
                openerLines = lines()
            }
            if openerLines.isEmpty { await model.value } // the rush comes first: wait for the train (it's quick)
            start = Date()
            play()
        }
        .sensoryFeedback(.impact(weight: .heavy, intensity: 0.9), trigger: rush.passed)
    }

    /// The opener: the ring (Line 6) first, then the other lines drawing themselves end to end, 85 ms apart.
    private func opener(t: Double) -> some View {
        Canvas { ctx, _ in
            for (i, l) in openerLines.filter({ $0.name != "6" }).enumerated() {
                draw(l, in: &ctx, f: smoothstep(0, 1, (t - 0.8 - Double(i) * 0.085) / 0.9))
            }
            if let ring = openerLines.first(where: { $0.name == "6" }) {
                draw(ring, in: &ctx, f: smoothstep(0, 1, (t - 0.25) / 1.2))
            }
        }
    }

    private func draw(_ l: OpenerLine, in ctx: inout GraphicsContext, f: Double) {
        guard f > 0 else { return }
        var left = CGFloat(f) * l.length
        for pts in l.paths where left > 0 {
            var path = Path()
            path.move(to: pts[0])
            for (a, b) in zip(pts, pts.dropFirst()) {
                let seg = hypot(b.x - a.x, b.y - a.y)
                if seg <= left {
                    path.addLine(to: b)
                    left -= seg
                } else {
                    let k = left / seg
                    path.addLine(to: CGPoint(x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k))
                    left = 0
                    break
                }
            }
            ctx.stroke(path, with: .color(l.color), style: StrokeStyle(lineWidth: 3.5, lineCap: .round, lineJoin: .round))
        }
    }

    private func play() {
        // Ambient: follows the ring/silent switch and mixes with whatever else is playing.
        try? AVAudioSession.sharedInstance().setCategory(.ambient)
        let full = mode == .full && !openerLines.isEmpty
        guard let url = Bundle.main.url(forResource: full ? "intro_full" : "intro_rush", withExtension: "caf") else { return }
        player = try? AVAudioPlayer(contentsOf: url)
        player?.volume = 0.8
        player?.play()
    }

    private func finish() {
        guard !finished else { return }
        finished = true
        player?.setVolume(0, fadeDuration: 0.4)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { done() }
    }
}

func smoothstep(_ a: Double, _ b: Double, _ x: Double) -> Double {
    let t = min(1, max(0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)
}

/// The rush's 3D scene: the track at 45 degrees to the view, lamps, and the train with its headlights on, moved
/// along the track by `update(progress:)` (slow while it approaches, fast as it goes by).
@Observable
final class RushScene {
    @ObservationIgnored let scene = SCNScene()
    @ObservationIgnored let camera = SCNNode()
    @ObservationIgnored private let train = SCNNode()
    /// Flips once, as the nose goes by (a haptic).
    var passed = false

    private static let phi = Float.pi / 4
    private static let dir = SIMD3<Float>(sin(phi), 0, cos(phi)) // the train's way: to the right and towards you
    private static let across = SIMD3<Float>(cos(phi), 0, -sin(phi))
    private static let miss: Float = 2.7 // the track's centre line passes this close
    private static let s0: Float = -70 // the nose starts this far before the pass point
    private static let tailAfter: Float = 25
    private var length: Float = 98.5

    init() {
        scene.background.contents = UIColor.clear
        camera.camera = SCNCamera()
        camera.camera?.fieldOfView = 68 // vertical, on a tall screen
        camera.camera?.zFar = 400
        camera.camera?.motionBlurIntensity = 0.6
        camera.position = SCNVector3(0, 1.5, 0)
        scene.rootNode.addChildNode(camera)

        let ambient = SCNNode()
        ambient.light = SCNLight()
        ambient.light?.type = .ambient
        ambient.light?.intensity = 650
        scene.rootNode.addChildNode(ambient)
        let key = SCNNode()
        key.light = SCNLight()
        key.light?.type = .directional
        key.light?.intensity = 1300
        key.position = SCNVector3(-6, 10, 14)
        key.look(at: SCNVector3(0, 0, 0))
        scene.rootNode.addChildNode(key)

        buildTrack()
        // Looking down the track towards the oncoming train; the flank sweeps across the view as it goes by.
        camera.look(at: point(-24, y: 1.3))
    }

    private var pass: SIMD3<Float> { Self.across * Self.miss }

    private func point(_ s: Float, y: Float = 0) -> SCNVector3 {
        let p = pass + Self.dir * s
        return SCNVector3(p.x, y, p.z)
    }

    private func buildTrack() {
        let track = SCNNode()
        let yaw = atan2(Self.dir.x, Self.dir.z) // boxes are built along z
        let ballast = SCNBox(width: 3.4, height: 0.05, length: 260, chamferRadius: 0)
        ballast.firstMaterial?.diffuse.contents = UIColor(white: 0.32, alpha: 1)
        let b = SCNNode(geometry: ballast)
        b.position = point(-60)
        b.eulerAngles.y = yaw
        track.addChildNode(b)
        let railGeo = SCNBox(width: 0.07, height: 0.15, length: 260, chamferRadius: 0)
        railGeo.firstMaterial?.diffuse.contents = UIColor(white: 0.75, alpha: 1)
        railGeo.firstMaterial?.metalness.contents = 0.8
        for side: Float in [-0.72, 0.72] {
            let r = SCNNode(geometry: railGeo)
            let off = Self.across * side
            let c = point(-60)
            r.position = SCNVector3(c.x + off.x, 0.1, c.z + off.z)
            r.eulerAngles.y = yaw
            track.addChildNode(r)
        }
        let sleeper = SCNBox(width: 2.5, height: 0.08, length: 0.24, chamferRadius: 0)
        sleeper.firstMaterial?.diffuse.contents = UIColor(white: 0.5, alpha: 1)
        var s: Float = -190
        while s < 70 {
            let n = SCNNode(geometry: sleeper)
            n.position = point(s, y: 0.04)
            n.eulerAngles.y = yaw
            track.addChildNode(n)
            s += 0.65
        }
        // A few lamps on posts along the far side.
        let lampGeo = SCNSphere(radius: 0.12)
        lampGeo.firstMaterial?.emission.contents = UIColor(red: 1, green: 0.93, blue: 0.75, alpha: 1)
        for s in stride(from: Float(-150), to: 40, by: 22) {
            let off = Self.across * 3.2
            let c = point(s, y: 3.2)
            let lamp = SCNNode(geometry: lampGeo)
            lamp.position = SCNVector3(c.x + off.x, 3.2, c.z + off.z)
            track.addChildNode(lamp)
        }
        scene.rootNode.addChildNode(track.flattenedClone())
    }

    private final class Loaded: @unchecked Sendable {
        let scene: SCNScene?
        init(_ s: SCNScene?) { scene = s }
    }

    /// Loads the 7.7 MB model off the main thread, then puts it on the track.
    func loadTrain() async {
        guard train.parent == nil, let url = Bundle.main.url(forResource: "train", withExtension: "usdz") else { return }
        let loaded: Loaded = await withCheckedContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async { cont.resume(returning: Loaded(try? SCNScene(url: url))) }
        }
        train.eulerAngles.y = -Self.phi // the model runs along +x; turn it onto the track
        scene.rootNode.addChildNode(train)
        guard let model = loaded.scene else { return }
        let body = SCNNode()
        for c in model.rootNode.childNodes { body.addChildNode(c) }
        let (lo, hi) = body.boundingBox
        length = max(20, hi.x - lo.x)
        train.addChildNode(body)
        // Headlights: two lamps on the leading cab and a warm beam down the track.
        let bulb = SCNSphere(radius: 0.14)
        bulb.firstMaterial?.emission.contents = UIColor(red: 1, green: 0.98, blue: 0.9, alpha: 1)
        bulb.firstMaterial?.diffuse.contents = UIColor.white
        for z: Float in [-0.7, 0.7] {
            let n = SCNNode(geometry: bulb)
            n.position = SCNVector3(length / 2 - 0.12, 1.05, z)
            train.addChildNode(n)
        }
        let spot = SCNNode()
        spot.light = SCNLight()
        spot.light?.type = .spot
        spot.light?.intensity = 2500
        spot.light?.spotOuterAngle = 45
        spot.light?.color = UIColor(red: 1, green: 0.94, blue: 0.8, alpha: 1)
        spot.position = SCNVector3(length / 2, 1.1, 0)
        spot.eulerAngles.y = -.pi / 2 // along +x
        train.addChildNode(spot)
    }

    /// Place the train for progress p (0...1): the nose runs from s0 to past the pass point by the train's length.
    func update(progress p: Double) {
        let s = Self.s0 + (length + Self.tailAfter - Self.s0) * Float(pow(p, 1.5))
        let c = point(s - length / 2)
        train.position = c
        if !passed && s > 0 { passed = true }
    }
}

/// The rush's SceneKit view, see-through so the opener (or the app, as it fades) shows behind the train.
struct RushSceneView: UIViewRepresentable {
    let rush: RushScene

    func makeUIView(context: Context) -> SCNView {
        let v = SCNView(frame: .zero, options: nil)
        v.scene = rush.scene
        v.pointOfView = rush.camera
        v.backgroundColor = .clear
        v.isPlaying = true
        v.preferredFramesPerSecond = 60
        v.antialiasingMode = .multisampling2X
        v.isUserInteractionEnabled = false
        return v
    }

    func updateUIView(_ v: SCNView, context: Context) {}
}
