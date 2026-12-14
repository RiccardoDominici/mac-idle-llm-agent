import AppKit

/// The root view of the wizard. ⌘Return continues from anywhere, also from the instructions, where a
/// plain Return is a new line.
final class NewTaskWizardView: NSView {
    var onCommandReturn: (() -> Void)?
    /// Previews render the view without a window behind it.
    var drawsBackground = false { didSet { needsDisplay = true } }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        let isReturn = event.keyCode == 36 || event.keyCode == 76
        if event.type == .keyDown, isReturn, event.modifierFlags.contains(.command) {
            onCommandReturn?()
            return true
        }
        return super.performKeyEquivalent(with: event)
    }

    override func draw(_ dirtyRect: NSRect) {
        guard drawsBackground else { return }
        NSColor.windowBackgroundColor.setFill()
        bounds.fill()
    }
}

/// One short bar per step: filled up to the current one.
final class StepProgressView: NSView {
    var total = 1 { didSet { needsDisplay = true } }
    var current = 0 { didSet { needsDisplay = true } }

    override var intrinsicContentSize: NSSize { NSSize(width: NSView.noIntrinsicMetric, height: 4) }

    override func draw(_ dirtyRect: NSRect) {
        let gap: CGFloat = 6
        let count = CGFloat(max(total, 1))
        let width = (bounds.width - gap * (count - 1)) / count
        for index in 0..<max(total, 1) {
            let rect = NSRect(x: CGFloat(index) * (width + gap), y: 0, width: width, height: bounds.height)
            (index <= current ? NSColor.controlAccentColor : NSColor.tertiaryLabelColor.withAlphaComponent(0.25)).setFill()
            NSBezierPath(roundedRect: rect, xRadius: 2, yRadius: 2).fill()
        }
    }
}

/// What every page of the wizard shares: the title with "Step 2 of 5", the page's heading, the place
/// where the page goes, and the bottom row with the hint and Cancel / Back / Next.
@MainActor
final class NewTaskWizardChrome {
    static let size = NSSize(width: 660, height: 600)
    private static let sideInset: CGFloat = 24
    /// The width of a page. Wrapping texts as wide as the page are told so: they then ask for the
    /// height of all their lines at the first layout, not only once they are on screen.
    static let pageWidth = size.width - 2 * sideInset

    let root = NewTaskWizardView()
    let holder = NSView()
    let cancelButton: NSButton
    let backButton: NSButton
    let nextButton: NSButton

    private let position = UI.label()
    private let progress = StepProgressView()
    private let heading = UI.label()
    private let subtitle = UI.text(secondary: true)
    private let hintIcon = UI.symbol("info.circle")
    private let hintText = UI.text(small: true)

    init(target: AnyObject, cancel: Selector, back: Selector, next: Selector) {
        cancelButton = UI.button(Strings.cancel, target, cancel)
        backButton = UI.button(NewTaskText.back, target, back)
        nextButton = UI.button(NewTaskText.next, target, next)
        cancelButton.keyEquivalent = "\u{1b}"
        nextButton.keyEquivalent = "\r"

        let title = UI.header(NewTaskText.title)
        position.textColor = .secondaryLabelColor
        position.font = .monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        position.setContentHuggingPriority(.required, for: .horizontal)
        position.setContentCompressionResistancePriority(.required, for: .horizontal)
        let titleRow = UI.row([title, UI.spacer(), position])
        heading.font = .systemFont(ofSize: 20, weight: .semibold)
        // a page that is too tall must not squeeze the header: the page gives way, and it shows
        for view in [titleRow, progress, heading, subtitle] as [NSView] {
            view.setContentCompressionResistancePriority(.required, for: .vertical)
            view.setContentHuggingPriority(.required, for: .vertical)
        }
        subtitle.maximumNumberOfLines = 3
        subtitle.preferredMaxLayoutWidth = Self.pageWidth
        hintText.maximumNumberOfLines = 2
        hintText.textColor = .secondaryLabelColor
        let separator = UI.separator()
        let footer = UI.row([hintIcon, hintText, cancelButton, backButton, nextButton], spacing: 8)
        footer.setCustomSpacing(6, after: hintIcon)
        footer.setCustomSpacing(16, after: hintText)
        hintText.setContentHuggingPriority(.init(1), for: .horizontal)

        let stack = UI.column([titleRow, progress, heading, subtitle, holder, separator, footer], spacing: 12)
        stack.setCustomSpacing(10, after: titleRow)
        stack.setCustomSpacing(18, after: progress)
        stack.setCustomSpacing(4, after: heading)
        stack.setCustomSpacing(16, after: subtitle)
        stack.edgeInsets = NSEdgeInsets(top: 18, left: Self.sideInset, bottom: 16, right: Self.sideInset)
        UI.fill(root, with: stack)
        UI.fillWidth(stack)
        holder.setContentHuggingPriority(.init(1), for: .vertical)
        holder.setContentCompressionResistancePriority(.init(1), for: .vertical)
        NSLayoutConstraint.activate([
            root.widthAnchor.constraint(equalToConstant: Self.size.width),
            root.heightAnchor.constraint(equalToConstant: Self.size.height),
            footer.heightAnchor.constraint(equalToConstant: 30),
        ])
        for button in [cancelButton, backButton, nextButton] {
            button.widthAnchor.constraint(greaterThanOrEqualToConstant: 84).isActive = true
        }
        root.frame = NSRect(origin: .zero, size: Self.size)
    }

    func show(index: Int, total: Int, heading: String, subtitle: String) {
        position.stringValue = NewTaskText.position(index + 1, of: total)
        progress.total = total
        progress.current = index
        self.heading.stringValue = heading
        self.subtitle.stringValue = subtitle
    }

    /// Puts a page in the middle of the sheet.
    func show(page: NSView) {
        holder.subviews.forEach { $0.removeFromSuperview() }
        UI.fill(holder, with: page)
    }

    /// The line beside the buttons: what is missing (`warning`), a tip, or nothing.
    func showHint(_ text: String?, warning: Bool) {
        hintText.stringValue = text ?? ""
        hintIcon.isHidden = text == nil
        hintIcon.image = NSImage(systemSymbolName: warning ? "exclamationmark.circle.fill" : "lightbulb",
                                 accessibilityDescription: nil)
        hintIcon.contentTintColor = warning ? .systemOrange : .secondaryLabelColor
        hintText.textColor = warning ? .labelColor : .secondaryLabelColor
    }
}
