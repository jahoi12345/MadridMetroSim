// Draws the app icon (1024 px): Lines 1, 2 and 3 meeting at a white station ring, the way they meet at Sol, on a
// deep blue night. Our own mark, not Metro de Madrid's logo.
//   swift tools/make_icon.swift MadridMetro/Assets.xcassets/AppIcon.appiconset/icon.png
import AppKit
import CoreGraphics

let out = URL(fileURLWithPath: CommandLine.arguments[1])
let S = 1024
let cs = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CGContext(data: nil, width: S, height: S, bitsPerComponent: 8, bytesPerRow: 0, space: cs,
                    bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
func rgb(_ hex: UInt32) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 255) / 255, green: CGFloat((hex >> 8) & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: 1)
}
// Background: a deep blue gradient, lighter at the top.
let bg = CGGradient(colorsSpace: cs, colors: [rgb(0x1B4B8F), rgb(0x0A1C3D)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(bg, start: CGPoint(x: 0, y: S), end: CGPoint(x: 0, y: 0), options: [])

let c = CGPoint(x: 512, y: 540) // the station (CG's y is up)
ctx.setLineCap(.round)
ctx.setLineJoin(.round)
func line(_ color: UInt32, _ pts: [CGPoint]) {
    let p = CGMutablePath()
    p.move(to: pts[0])
    for i in stride(from: 1, to: pts.count - 1, by: 2) { p.addQuadCurve(to: pts[i + 1], control: pts[i]) }
    // A dark casing, then the colour.
    ctx.addPath(p); ctx.setStrokeColor(rgb(0x0A1C3D)); ctx.setLineWidth(128); ctx.strokePath()
    ctx.addPath(p); ctx.setStrokeColor(rgb(color)); ctx.setLineWidth(96); ctx.strokePath()
}
line(0xFFD100, [CGPoint(x: 330, y: -40), CGPoint(x: 470, y: 300), c, CGPoint(x: 560, y: 820), CGPoint(x: 600, y: 1080)]) // 3: north-south
line(0xE1251B, [CGPoint(x: -40, y: 470), CGPoint(x: 260, y: 600), c, CGPoint(x: 780, y: 460), CGPoint(x: 1080, y: 560)]) // 2: west-east
line(0x2DBEF0, [CGPoint(x: 1080, y: 920), CGPoint(x: 700, y: 760), c, CGPoint(x: 360, y: 300), CGPoint(x: 160, y: -40)]) // 1: diagonal
// The station: a white ring with a dark edge.
ctx.setFillColor(rgb(0x0A1C3D))
ctx.fillEllipse(in: CGRect(x: c.x - 150, y: c.y - 150, width: 300, height: 300))
ctx.setFillColor(rgb(0xFFFFFF))
ctx.fillEllipse(in: CGRect(x: c.x - 128, y: c.y - 128, width: 256, height: 256))
ctx.setFillColor(rgb(0x0A1C3D))
ctx.fillEllipse(in: CGRect(x: c.x - 62, y: c.y - 62, width: 124, height: 124))

let img = ctx.makeImage()!
let rep = NSBitmapImageRep(cgImage: img)
try! rep.representation(using: .png, properties: [:])!.write(to: out)
print("wrote \(out.path)")
