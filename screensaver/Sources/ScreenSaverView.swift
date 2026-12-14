import AppKit

/// What the screen saver draws at a given moment.
enum ScreenSaverContent {
    case work(Status)
    case farewell
}

/// Full-screen view. Everything is drawn in draw(_:) (no layers or subviews), so the same view
/// can also be rendered off-screen to a PNG (--snapshot).
final class ScreenSaverView: NSView {
    var content: ScreenSaverContent = .work(.empty) { didSet { needsDisplay = true } }
    /// Animation seconds: slowly moves the text block and pulses the dot.
    var time: Double = 0 { didSet { needsDisplay = true } }

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { true }

    private var scale: CGFloat { max(0.6, min(bounds.width / 1440, bounds.height / 900)) }

    override func draw(_ dirtyRect: NSRect) {
        NSColor(calibratedRed: 0.03, green: 0.04, blue: 0.07, alpha: 1).setFill()
        bounds.fill()

        let rows = rowsToDraw()
        let maxWidth = bounds.width * 0.8
        let measures = rows.map { $0.text.boundingRect(
            with: NSSize(width: maxWidth, height: .greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading]).size }
        let totalHeight = zip(rows, measures).reduce(CGFloat(0)) { $0 + $1.1.height + $1.0.spaceAfter }

        // Slow drift against burn-in: two sinusoids with different periods (about 5 and 7 minutes).
        let dx = CGFloat(sin(time * 2 * .pi / 290)) * bounds.width * 0.07
        let dy = CGFloat(sin(time * 2 * .pi / 410 + 1)) * bounds.height * 0.10
        var y = bounds.midY - totalHeight / 2 + dy

        for (index, (row, measure)) in zip(rows, measures).enumerated() {
            let x = bounds.midX - maxWidth / 2 + dx
            row.text.draw(with: NSRect(x: x, y: y, width: maxWidth, height: measure.height),
                          options: [.usesLineFragmentOrigin, .usesFontLeading])
            if index == 0 {
                drawDot(center: NSPoint(x: bounds.midX + dx, y: y - 34 * scale))
            }
            y += measure.height + row.spaceAfter
        }
    }

    // MARK: - Content

    private struct Row {
        let text: NSAttributedString
        let spaceAfter: CGFloat
    }

    private func rowsToDraw() -> [Row] {
        let s = scale
        switch content {
        case .farewell:
            return [row(Strings.farewell, size: 44 * s, weight: .semibold, white: 0.95, space: 0)]
        case .work(let status):
            var rows = [
                row(Strings.title, size: 64 * s, weight: .bold, white: 0.95, space: 30 * s),
                row(Strings.taskRow(status), size: 30 * s, weight: .medium, white: 0.85, space: 26 * s),
                row(Strings.sessionRow(status), size: 24 * s, weight: .regular, white: 0.65, space: 10 * s),
                row(Strings.memoryRow(status), size: 24 * s, weight: .regular, white: 0.65, space: 10 * s),
                row(Strings.speedRow(status), size: 24 * s, weight: .regular, white: 0.65, space: 26 * s),
            ]
            if !status.message.isEmpty {
                rows.append(row(status.message, size: 22 * s, weight: .light, white: 0.5, space: 0))
            }
            return rows
        }
    }

    private func row(_ text: String, size: CGFloat, weight: NSFont.Weight,
                     white: CGFloat, space: CGFloat) -> Row {
        let paragraph = NSMutableParagraphStyle()
        paragraph.alignment = .center
        paragraph.lineBreakMode = .byWordWrapping
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: size, weight: weight),
            .foregroundColor: NSColor(calibratedWhite: white, alpha: 1),
            .paragraphStyle: paragraph,
        ]
        return Row(text: NSAttributedString(string: text, attributes: attributes), spaceAfter: space)
    }

    /// Dot above the title: green while working, blue when starting or stopping; pulses gently.
    private func drawDot(center: NSPoint) {
        let color: NSColor
        switch content {
        case .work(let status) where status.phase == .working: color = .systemGreen
        default: color = .systemBlue
        }
        let pulse = CGFloat(0.5 + 0.5 * sin(time * 2 * .pi / 4))   // period 4 s
        let radius = (9 + 3 * pulse) * scale
        color.withAlphaComponent(0.45 + 0.55 * pulse).setFill()
        NSBezierPath(ovalIn: NSRect(x: center.x - radius, y: center.y - radius,
                                    width: radius * 2, height: radius * 2)).fill()
    }
}
