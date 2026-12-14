import AppKit

/// An editable text view that shows grey text while it is empty (NSTextView has no placeholder).
final class PlaceholderTextView: NSTextView {
    var placeholder = "" { didSet { needsDisplay = true } }

    /// Sets the text from code and redraws the placeholder as needed.
    var text: String {
        get { string }
        set {
            guard newValue != string else { return }
            string = newValue
            needsDisplay = true
        }
    }

    override func didChangeText() {
        super.didChangeText()
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        guard string.isEmpty, !placeholder.isEmpty else { return }
        let padding = textContainer?.lineFragmentPadding ?? 5
        let area = bounds.insetBy(dx: textContainerInset.width + padding, dy: textContainerInset.height)
        placeholder.draw(with: area, options: [.usesLineFragmentOrigin], attributes: [
            .font: font ?? NSFont.systemFont(ofSize: NSFont.systemFontSize),
            .foregroundColor: NSColor.placeholderTextColor,
        ])
    }

    /// An editable plain-text pane in a bordered scroll view.
    @MainActor
    static func scrollable() -> (scroll: NSScrollView, text: PlaceholderTextView) {
        let scroll = NSScrollView()
        scroll.borderType = .bezelBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        let text = PlaceholderTextView(frame: NSRect(x: 0, y: 0, width: 200, height: 100))
        text.minSize = .zero
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.isVerticallyResizable = true
        text.isHorizontallyResizable = false
        text.autoresizingMask = [.width]
        text.textContainer?.widthTracksTextView = true
        text.textContainer?.containerSize = NSSize(width: 200, height: CGFloat.greatestFiniteMagnitude)
        text.isRichText = false
        text.allowsUndo = true
        text.isAutomaticQuoteSubstitutionEnabled = false
        text.isAutomaticDashSubstitutionEnabled = false
        text.font = .systemFont(ofSize: NSFont.systemFontSize)
        text.textColor = .labelColor
        text.textContainerInset = NSSize(width: 4, height: 6)
        scroll.documentView = text
        return (scroll, text)
    }
}
