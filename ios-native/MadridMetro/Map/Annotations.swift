import MapKit
import UIKit

// MARK: - stations

final class StationAnnotation: NSObject, MKAnnotation {
    let station: Station
    let coordinate: CLLocationCoordinate2D
    var title: String? { station.name }
    var interchange: Bool { station.lines.count > 1 }
    init(_ station: Station) {
        self.station = station
        self.coordinate = station.coordinate
    }
}

/// A station: a white dot with a dark ring (bigger at interchanges), and its name once zoomed in.
/// Hidden when the whole city is showing, so the lines read cleanly.
final class StationAnnotationView: MKAnnotationView {
    static let id = "station"
    /// A dark ring round the white dot, in both appearances (on the dark map it reads as a white dot).
    private static let ring = UIColor(white: 0.12, alpha: 1).cgColor
    private let dot = UIView()
    private let label = UILabel()
    private var interchange = false

    override init(annotation: MKAnnotation?, reuseIdentifier: String?) {
        super.init(annotation: annotation, reuseIdentifier: reuseIdentifier)
        addSubview(dot)
        dot.backgroundColor = .white
        dot.layer.borderColor = Self.ring
        label.font = .systemFont(ofSize: 11, weight: .semibold)
        label.textColor = .label
        label.layer.shadowColor = UIColor.systemBackground.cgColor
        label.layer.shadowRadius = 1.5
        label.layer.shadowOpacity = 1
        label.layer.shadowOffset = .zero
        addSubview(label)
    }

    required init?(coder: NSCoder) { fatalError() }

    func configure(_ a: StationAnnotation, tier: Int) {
        annotation = a
        isAccessibilityElement = true
        accessibilityLabel = String(localized: "\(a.station.name) station, lines \(a.station.lines.joined(separator: ", "))")
        accessibilityTraits = .button
        interchange = a.interchange
        label.text = a.station.name
        displayPriority = interchange ? .defaultHigh : .defaultLow
        apply(tier: tier)
    }

    func apply(tier: Int) {
        isHidden = tier == 0
        // With names showing, MapKit hides a quieter station whose name would overlap a busier one's.
        collisionMode = tier == 2 ? .rectangle : .none
        let d: CGFloat = interchange ? 11 : 8
        dot.frame = CGRect(x: -d / 2, y: -d / 2, width: d, height: d)
        dot.layer.cornerRadius = d / 2
        dot.layer.borderWidth = interchange ? 2 : 1.5
        label.isHidden = tier < 2
        label.sizeToFit()
        label.frame.origin = CGPoint(x: -label.bounds.width / 2, y: d / 2 + 1)
        // The view's own frame covers the dot (and the name when shown), centred on the station.
        let w = tier < 2 ? d : max(d, label.bounds.width)
        let h = tier < 2 ? d : d + 2 + label.bounds.height * 2
        bounds = CGRect(x: -w / 2, y: -h / 2, width: w, height: h)
        centerOffset = .zero
    }

    override func traitCollectionDidChange(_ previous: UITraitCollection?) {
        super.traitCollectionDidChange(previous)
        label.layer.shadowColor = UIColor.systemBackground.cgColor
    }
}

// MARK: - trains

final class TrainAnnotation: NSObject, MKAnnotation {
    let id: Int
    let line: String
    let color: UIColor
    @objc dynamic var coordinate: CLLocationCoordinate2D
    @objc dynamic var title: String?
    @objc dynamic var subtitle: String?
    var heading: Double = 0
    init(id: Int, line: String, color: UIColor, coordinate: CLLocationCoordinate2D) {
        self.id = id
        self.line = line
        self.color = color
        self.coordinate = coordinate
    }
}

/// A train: an arrowhead in its line's colour pointing the way it's going.
final class TrainAnnotationView: MKAnnotationView {
    static let id = "train"
    private let arrow = CAShapeLayer()

    override init(annotation: MKAnnotation?, reuseIdentifier: String?) {
        super.init(annotation: annotation, reuseIdentifier: reuseIdentifier)
        bounds = CGRect(x: -15, y: -15, width: 30, height: 30) // a finger-sized target around the 18 pt arrow
        let p = UIBezierPath()
        // Pointing up (north) at rotation 0.
        p.move(to: CGPoint(x: 9, y: 0))
        p.addLine(to: CGPoint(x: 16, y: 15))
        p.addLine(to: CGPoint(x: 9, y: 12))
        p.addLine(to: CGPoint(x: 2, y: 15))
        p.close()
        arrow.path = p.cgPath
        arrow.frame = CGRect(x: -9, y: -9, width: 18, height: 18) // centred on the train
        arrow.lineWidth = 2
        arrow.lineJoin = .round
        arrow.strokeColor = UIColor.white.cgColor
        arrow.shadowColor = UIColor.black.cgColor
        arrow.shadowOpacity = 0.25
        arrow.shadowRadius = 1.5
        arrow.shadowOffset = CGSize(width: 0, height: 0.5)
        layer.addSublayer(arrow)
        displayPriority = .required
        collisionMode = .none
        canShowCallout = true
        zPriority = .max
    }

    required init?(coder: NSCoder) { fatalError() }

    func configure(_ a: TrainAnnotation) {
        annotation = a
        isAccessibilityElement = true
        accessibilityLabel = [a.title, a.subtitle].compactMap { $0 }.joined(separator: ". ")
        arrow.fillColor = a.color.cgColor
    }

    func rotate(_ radians: Double) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        arrow.setAffineTransform(CGAffineTransform(rotationAngle: radians))
        CATransaction.commit()
    }
}

// MARK: - exits

final class ExitAnnotation: NSObject, MKAnnotation {
    let exit: StationExit
    var coordinate: CLLocationCoordinate2D { exit.coordinate }
    var title: String? { exit.name }
    init(_ exit: StationExit) { self.exit = exit }
}
