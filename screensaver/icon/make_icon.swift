// Draws the app icon (1024×1024 PNG): a night sky squircle, a crescent moon, a few stars and a
// glowing cursor in the moon's hollow — the agent at work while you sleep.
// Usage: swift make_icon.swift out.png
import AppKit

let size: CGFloat = 1024
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon-1024.png"

let space = CGColorSpace(name: CGColorSpace.sRGB)!
guard let ctx = CGContext(data: nil, width: Int(size), height: Int(size), bitsPerComponent: 8, bytesPerRow: 0,
                          space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { exit(1) }

func rgb(_ hex: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255,
            blue: CGFloat(hex & 0xff) / 255, alpha: a)
}

// Apple's macOS grid: 824×824 body centred, corner radius ≈ 185, soft drop shadow.
let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let shape = CGPath(roundedRect: body, cornerWidth: 185, cornerHeight: 185, transform: nil)

ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: rgb(0x000000, 0.35))
ctx.addPath(shape); ctx.setFillColor(rgb(0x1a1d48)); ctx.fillPath()
ctx.restoreGState()

ctx.saveGState()
ctx.addPath(shape); ctx.clip()
// sky: deep indigo at the top to violet at the bottom
let sky = CGGradient(colorsSpace: space, colors: [rgb(0x11143a), rgb(0x2b2a78), rgb(0x5b3a9e)] as CFArray,
                     locations: [0, 0.55, 1])!
ctx.drawLinearGradient(sky, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
// a faint glow behind the moon
let glow = CGGradient(colorsSpace: space, colors: [rgb(0xffd98a, 0.28), rgb(0xffd98a, 0)] as CFArray,
                      locations: [0, 1])!
ctx.drawRadialGradient(glow, startCenter: CGPoint(x: 470, y: 560), startRadius: 0,
                       endCenter: CGPoint(x: 470, y: 560), endRadius: 420, options: [])

// stars
func star(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ a: CGFloat) {
    let p = CGMutablePath()
    for i in 0..<8 {
        let ang = CGFloat(i) * .pi / 4 + .pi / 2
        let rr = i % 2 == 0 ? r : r * 0.32
        let pt = CGPoint(x: x + cos(ang) * rr, y: y + sin(ang) * rr)
        i == 0 ? p.move(to: pt) : p.addLine(to: pt)
    }
    p.closeSubpath()
    ctx.addPath(p); ctx.setFillColor(rgb(0xfff4d6, a)); ctx.fillPath()
}
star(735, 785, 34, 0.95)
star(808, 650, 20, 0.8)
star(250, 790, 18, 0.7)
star(690, 300, 14, 0.55)
for (x, y, r) in [(330.0, 700.0, 5.0), (620.0, 840.0, 4.0), (840.0, 430.0, 5.0), (210.0, 330.0, 4.0), (560.0, 220.0, 3.5)] {
    ctx.setFillColor(rgb(0xffffff, 0.6)); ctx.fillEllipse(in: CGRect(x: x - r, y: y - r, width: 2 * r, height: 2 * r))
}

// crescent moon: a disc minus an offset disc, filled with a warm gradient
let moonC = CGPoint(x: 455, y: 540), moonR: CGFloat = 270
let cutC = CGPoint(x: 590, y: 620), cutR: CGFloat = 225
ctx.saveGState()
// moon disc, then everything except the cutting disc: the crescent alone
ctx.addEllipse(in: CGRect(x: moonC.x - moonR, y: moonC.y - moonR, width: 2 * moonR, height: 2 * moonR))
ctx.clip()
let outsideCut = CGMutablePath()
outsideCut.addRect(CGRect(x: 0, y: 0, width: size, height: size))
outsideCut.addEllipse(in: CGRect(x: cutC.x - cutR, y: cutC.y - cutR, width: 2 * cutR, height: 2 * cutR))
ctx.addPath(outsideCut)
ctx.clip(using: .evenOdd)
let moonFill = CGGradient(colorsSpace: space, colors: [rgb(0xfff6dc), rgb(0xffd77e), rgb(0xf3a94a)] as CFArray,
                          locations: [0, 0.55, 1])!
ctx.drawLinearGradient(moonFill, start: CGPoint(x: 300, y: 800), end: CGPoint(x: 560, y: 270), options: [])
ctx.restoreGState()

// the agent at work: a glowing terminal cursor in the moon's hollow
let cursor = CGRect(x: 615, y: 470, width: 66, height: 150)
ctx.saveGState()
ctx.setShadow(offset: .zero, blur: 46, color: rgb(0x5cf2b5, 0.9))
ctx.addPath(CGPath(roundedRect: cursor, cornerWidth: 14, cornerHeight: 14, transform: nil))
ctx.setFillColor(rgb(0x6ff7c0)); ctx.fillPath()
ctx.restoreGState()
// prompt chevron before the cursor
ctx.saveGState()
ctx.setStrokeColor(rgb(0x6ff7c0, 0.9)); ctx.setLineWidth(30); ctx.setLineCap(.round); ctx.setLineJoin(.round)
ctx.move(to: CGPoint(x: 490, y: 600)); ctx.addLine(to: CGPoint(x: 560, y: 545)); ctx.addLine(to: CGPoint(x: 490, y: 490))
ctx.setShadow(offset: .zero, blur: 30, color: rgb(0x5cf2b5, 0.7))
ctx.strokePath()
ctx.restoreGState()

// subtle top highlight on the squircle
let sheen = CGGradient(colorsSpace: space, colors: [rgb(0xffffff, 0.10), rgb(0xffffff, 0)] as CFArray,
                       locations: [0, 1])!
ctx.drawLinearGradient(sheen, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 640), options: [])
ctx.restoreGState()

let img = ctx.makeImage()!
let rep = NSBitmapImageRep(cgImage: img)
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
print("wrote \(out)")
