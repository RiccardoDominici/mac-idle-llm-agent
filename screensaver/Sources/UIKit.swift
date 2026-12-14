import AppKit

/// Small building blocks shared by the sections of the main window.
@MainActor
enum UI {
    static let margin: CGFloat = 20

    static func label(_ text: String = "") -> NSTextField {
        let label = NSTextField(labelWithString: text)
        label.lineBreakMode = .byTruncatingTail
        label.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return label
    }

    static func header(_ text: String) -> NSTextField {
        let label = label(text)
        label.font = .boldSystemFont(ofSize: NSFont.systemFontSize)
        return label
    }

    static func title(_ text: String) -> NSTextField {
        let label = label(text)
        label.font = .systemFont(ofSize: 20, weight: .semibold)
        return label
    }

    /// Wrapping text; `small` and grey for explanations under a control.
    static func text(_ text: String = "", secondary: Bool = false, small: Bool = false) -> NSTextField {
        let label = NSTextField(wrappingLabelWithString: text)
        label.isSelectable = false
        if secondary { label.textColor = .secondaryLabelColor }
        if small { label.font = .systemFont(ofSize: NSFont.smallSystemFontSize) }
        label.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return label
    }

    static func button(_ title: String, _ target: AnyObject?, _ action: Selector) -> NSButton {
        let button = NSButton(title: title, target: target, action: action)
        button.setContentHuggingPriority(.required, for: .horizontal)
        return button
    }

    static func symbol(_ name: String, tint: NSColor = .secondaryLabelColor) -> NSImageView {
        let view = NSImageView()
        view.image = NSImage(systemSymbolName: name, accessibilityDescription: nil)
        view.contentTintColor = tint
        view.setContentHuggingPriority(.required, for: .horizontal)
        view.setContentCompressionResistancePriority(.required, for: .horizontal)
        return view
    }

    static func row(_ views: [NSView], spacing: CGFloat = 8, alignment: NSLayoutConstraint.Attribute = .centerY) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .horizontal
        stack.alignment = alignment
        stack.spacing = spacing
        return stack
    }

    static func column(_ views: [NSView], spacing: CGFloat = 8) -> NSStackView {
        let stack = NSStackView(views: views)
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = spacing
        // .fill: the one view with the lowest hugging priority takes the free height, nothing floats
        stack.distribution = .fill
        return stack
    }

    /// An invisible view that takes the free space in a stack.
    static func spacer() -> NSView {
        let view = NSView()
        for axis in [NSLayoutConstraint.Orientation.horizontal, .vertical] {
            view.setContentHuggingPriority(.init(1), for: axis)
            view.setContentCompressionResistancePriority(.init(1), for: axis)
        }
        return view
    }

    static func separator() -> NSBox {
        let box = NSBox()
        box.boxType = .separator
        return box
    }

    /// Makes every arranged view as wide as the stack (minus its insets).
    static func fillWidth(_ stack: NSStackView, _ views: [NSView]? = nil) {
        let inset = stack.edgeInsets.left + stack.edgeInsets.right
        for view in views ?? stack.arrangedSubviews {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -inset).isActive = true
        }
    }

    /// Pins `child` to the edges of `parent`.
    static func fill(_ parent: NSView, with child: NSView, insets: NSEdgeInsets = NSEdgeInsetsZero) {
        child.translatesAutoresizingMaskIntoConstraints = false
        parent.addSubview(child)
        NSLayoutConstraint.activate([
            child.leadingAnchor.constraint(equalTo: parent.leadingAnchor, constant: insets.left),
            child.trailingAnchor.constraint(equalTo: parent.trailingAnchor, constant: -insets.right),
            child.topAnchor.constraint(equalTo: parent.topAnchor, constant: insets.top),
            child.bottomAnchor.constraint(equalTo: parent.bottomAnchor, constant: -insets.bottom),
        ])
    }

    /// A vertical scroll view around `content`, which keeps the scroll view's width and its own height.
    static func scrolling(_ content: NSView) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        let document = FlippedView()
        document.translatesAutoresizingMaskIntoConstraints = false
        scroll.documentView = document
        fill(document, with: content)
        NSLayoutConstraint.activate([
            document.leadingAnchor.constraint(equalTo: scroll.contentView.leadingAnchor),
            document.trailingAnchor.constraint(equalTo: scroll.contentView.trailingAnchor),
            document.topAnchor.constraint(equalTo: scroll.contentView.topAnchor),
        ])
        return scroll
    }

    /// A read-only, selectable text view in a bordered scroll view (result previews, logs).
    static func textPane(monospaced: Bool = false) -> (scroll: NSScrollView, text: NSTextView) {
        let scroll = NSTextView.scrollableTextView()
        scroll.borderType = .bezelBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        let text = scroll.documentView as! NSTextView
        text.isEditable = false
        text.isRichText = false
        text.font = monospaced ? .monospacedSystemFont(ofSize: 11, weight: .regular) : .systemFont(ofSize: NSFont.systemFontSize)
        text.textContainerInset = NSSize(width: 4, height: 6)
        text.textColor = .labelColor
        return (scroll, text)
    }

    /// A table with headers in a bordered scroll view.
    /// The column named `flexible` takes the free width; the others keep theirs.
    static func table(columns: [(id: String, title: String, width: CGFloat)], flexible: String, rowHeight: CGFloat = 24)
        -> (scroll: NSScrollView, table: AppTableView) {
        let table = AppTableView()
        for spec in columns {
            let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier(spec.id))
            column.title = spec.title
            column.width = spec.width
            column.minWidth = min(spec.width, 50)
            column.resizingMask = spec.id == flexible ? [.autoresizingMask, .userResizingMask] : .userResizingMask
            table.addTableColumn(column)
        }
        table.rowHeight = rowHeight
        table.style = .fullWidth
        table.usesAlternatingRowBackgroundColors = false
        table.columnAutoresizingStyle = .uniformColumnAutoresizingStyle
        table.allowsEmptySelection = true
        let scroll = NSScrollView()
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .bezelBorder
        return (scroll, table)
    }

    /// A plain text cell for the tables above, reused by identifier.
    static func cell(in table: NSTableView, id: String, text: String, secondary: Bool = false,
                     tooltip: String? = nil) -> NSTableCellView {
        let identifier = NSUserInterfaceItemIdentifier("cell." + id)
        let cell: NSTableCellView
        if let reused = table.makeView(withIdentifier: identifier, owner: nil) as? NSTableCellView {
            cell = reused
        } else {
            cell = NSTableCellView()
            cell.identifier = identifier
            let label = UI.label()
            label.translatesAutoresizingMaskIntoConstraints = false
            cell.addSubview(label)
            cell.textField = label
            NSLayoutConstraint.activate([
                label.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 4),
                label.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                label.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
            ])
        }
        cell.textField?.stringValue = text
        cell.textField?.textColor = secondary ? .secondaryLabelColor : .labelColor
        cell.toolTip = tooltip
        return cell
    }

    /// "Are you sure?" as a sheet; `then` runs only on confirmation.
    static func confirm(on window: NSWindow?, title: String, text: String, button: String,
                        destructive: Bool = false, then: @escaping @MainActor () -> Void) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: button).hasDestructiveAction = destructive
        alert.addButton(withTitle: Strings.cancel)
        guard let window else {
            if alert.runModal() == .alertFirstButtonReturn { then() }
            return
        }
        alert.beginSheetModal(for: window) { response in
            if response == .alertFirstButtonReturn { then() }
        }
    }
}

/// Top-left origin, for the document view of a scroll view.
extension Timer {
    /// A timer on the main run loop in `.common` mode, so that it keeps firing while a menu is open
    /// or a window is being resized. The one way the app makes timers.
    @MainActor
    static func onMain(every seconds: TimeInterval, repeats: Bool = true, _ action: @escaping @MainActor () -> Void) -> Timer {
        let timer = Timer(timeInterval: seconds, repeats: repeats) { _ in
            MainActor.assumeIsolated { action() }
        }
        RunLoop.main.add(timer, forMode: .common)
        return timer
    }
}

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

/// A small rounded label on a tinted background: task states, verdicts.
final class Badge: NSView {
    private let label = NSTextField(labelWithString: "")
    private var color = NSColor.systemGray

    init() {
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = 4
        label.font = .systemFont(ofSize: NSFont.smallSystemFontSize, weight: .medium)
        label.translatesAutoresizingMaskIntoConstraints = false
        addSubview(label)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 6),
            label.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -6),
            label.topAnchor.constraint(equalTo: topAnchor, constant: 1),
            label.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -2),
        ])
        setContentHuggingPriority(.required, for: .horizontal)
        setContentCompressionResistancePriority(.required, for: .horizontal)
        label.setContentCompressionResistancePriority(.required, for: .horizontal)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    func show(_ text: String, color: NSColor) {
        label.stringValue = text
        self.color = color
        isHidden = text.isEmpty
        needsDisplay = true
    }

    // Colours are resolved here so that they follow light and dark mode.
    override func updateLayer() {
        layer?.backgroundColor = color.withAlphaComponent(0.18).cgColor
        label.textColor = color.blended(withFraction: 0.35, of: .labelColor) ?? color
    }

    override var wantsUpdateLayer: Bool { true }
}

/// A coloured round dot (the phase, as in the menu bar).
final class DotView: NSView {
    var color = NSColor.systemGray { didSet { needsDisplay = true } }
    private let diameter: CGFloat

    init(diameter: CGFloat) {
        self.diameter = diameter
        super.init(frame: .zero)
        setContentHuggingPriority(.required, for: .horizontal)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override var intrinsicContentSize: NSSize { NSSize(width: diameter, height: diameter) }

    override func draw(_ dirtyRect: NSRect) {
        color.setFill()
        NSBezierPath(ovalIn: bounds).fill()
    }
}

/// An inline notice: icon, text and an optional button, on a tinted rounded background.
/// Used for "Agent not running", errors of the last call, "restart needed".
@MainActor
final class MessageBar: NSView {
    enum Style { case error, warning, info, success }

    private let icon = NSImageView()
    private let label = UI.text()
    private let button = NSButton(title: "", target: nil, action: nil)
    private var tint = NSColor.systemRed
    private var onButton: (() -> Void)?

    init() {
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = 8
        button.target = self
        button.action = #selector(pressed)
        button.controlSize = .small
        button.bezelStyle = .rounded
        button.setContentHuggingPriority(.required, for: .horizontal)
        icon.setContentHuggingPriority(.required, for: .horizontal)
        label.isSelectable = true
        let stack = UI.row([icon, label, button], spacing: 8)
        UI.fill(self, with: stack, insets: NSEdgeInsets(top: 8, left: 10, bottom: 8, right: 10))
        isHidden = true
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    func show(_ text: String, style: Style = .error, button title: String? = nil, action: (() -> Void)? = nil) {
        let symbol: String
        switch style {
        case .error: (symbol, tint) = ("exclamationmark.triangle.fill", .systemRed)
        case .warning: (symbol, tint) = ("exclamationmark.circle.fill", .systemOrange)
        case .info: (symbol, tint) = ("info.circle.fill", .systemBlue)
        case .success: (symbol, tint) = ("checkmark.circle.fill", .systemGreen)
        }
        icon.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
        icon.contentTintColor = tint
        label.stringValue = text
        button.title = title ?? ""
        button.isHidden = title == nil
        button.isEnabled = true
        onButton = action
        isHidden = false
        needsDisplay = true
    }

    func hide() { isHidden = true }

    func setButtonEnabled(_ enabled: Bool) { button.isEnabled = enabled }

    @objc private func pressed() { onButton?() }

    override func updateLayer() {
        layer?.backgroundColor = tint.withAlphaComponent(0.12).cgColor
    }

    override var wantsUpdateLayer: Bool { true }
}
