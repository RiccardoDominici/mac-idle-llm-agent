import AppKit

/// One kind of task as a card to click: its name, what it does in a sentence, what you get and
/// whether you will have to review it. Drawn by hand so that it follows light and dark mode.
final class TaskTypeCard: NSView {
    static let height: CGFloat = 106

    let type: TaskTypeInfo
    var isSelected = false {
        didSet {
            check.isHidden = !isSelected
            setAccessibilityValue(isSelected ? 1 : 0)
            needsDisplay = true
        }
    }
    /// `true`: a double-click, which also means "and go on".
    var onPick: ((Bool) -> Void)?
    /// Arrow keys: -1 the card before, +1 the one after.
    var onMove: ((Int) -> Void)?

    private let check = UI.symbol("checkmark.circle.fill", tint: .controlAccentColor)

    init(type: TaskTypeInfo) {
        self.type = type
        super.init(frame: .zero)
        let title = UI.header(type.labelText)
        let summary = UI.text(type.summary, secondary: true, small: true)
        summary.maximumNumberOfLines = 3
        summary.lineBreakMode = .byTruncatingTail
        summary.cell?.wraps = true
        summary.cell?.truncatesLastVisibleLine = true
        let output = UI.label(NewTaskText.youGet(type.outputText))
        output.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        let state = UI.label(type.needsReview ? NewTaskText.reviewed : NewTaskText.notReviewed)
        state.font = .systemFont(ofSize: NSFont.smallSystemFontSize, weight: .medium)
        state.textColor = type.needsReview ? .systemOrange : .secondaryLabelColor
        state.setContentHuggingPriority(.required, for: .horizontal)
        state.setContentCompressionResistancePriority(.required, for: .horizontal)
        check.isHidden = true

        let top = UI.row([title, UI.spacer(), check], spacing: 6)
        let bottom = UI.row([output, UI.spacer(), state], spacing: 6)
        let stack = UI.column([top, summary, UI.spacer(), bottom], spacing: 4)
        stack.edgeInsets = NSEdgeInsets(top: 10, left: 12, bottom: 10, right: 12)
        UI.fill(self, with: stack)
        UI.fillWidth(stack)
        heightAnchor.constraint(equalToConstant: Self.height).isActive = true

        toolTip = type.descriptionText
        setAccessibilityElement(true)
        setAccessibilityRole(.radioButton)
        setAccessibilityLabel(type.labelText)
        setAccessibilityHelp(type.descriptionText)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override func draw(_ dirtyRect: NSRect) {
        let shape = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 8, yRadius: 8)
        NSColor.controlBackgroundColor.setFill()
        shape.fill()
        if isSelected {
            NSColor.controlAccentColor.withAlphaComponent(0.14).setFill()
            shape.fill()
            NSColor.controlAccentColor.setStroke()
            shape.lineWidth = 2
        } else {
            NSColor.separatorColor.setStroke()
            shape.lineWidth = 1
        }
        shape.stroke()
    }

    // The whole card is one target: its labels do not take the click.
    override func hitTest(_ point: NSPoint) -> NSView? { super.hitTest(point) == nil ? nil : self }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        onPick?(event.clickCount >= 2)
    }

    override var acceptsFirstResponder: Bool { true }
    override var canBecomeKeyView: Bool { true }
    override var focusRingMaskBounds: NSRect { bounds }

    override func drawFocusRingMask() {
        NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 8, yRadius: 8).fill()
    }

    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 49: onPick?(false)             // space
        case 123, 126: onMove?(-1)          // left, up
        case 124, 125: onMove?(1)           // right, down
        default: super.keyDown(with: event)
        }
    }

    override func accessibilityPerformPress() -> Bool {
        onPick?(false)
        return true
    }
}
