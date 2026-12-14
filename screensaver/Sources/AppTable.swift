import AppKit

/// Table cell: app icon, name and, optionally, a second line or a trailing note in secondary text.
final class AppCellView: NSTableCellView {
    enum Style { case twoLines, oneLine, plain }

    private let icon = NSImageView()
    private let title = NSTextField(labelWithString: "")
    private let detail = NSTextField(labelWithString: "")

    init(style: Style) {
        super.init(frame: .zero)
        title.lineBreakMode = .byTruncatingTail
        detail.lineBreakMode = .byTruncatingMiddle
        detail.textColor = .secondaryLabelColor
        detail.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        icon.imageScaling = .scaleProportionallyUpOrDown
        for view in [icon, title, detail] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            addSubview(view)
        }
        title.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        detail.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        imageView = icon
        textField = title

        switch style {
        case .twoLines:
            NSLayoutConstraint.activate([
                icon.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 4),
                icon.centerYAnchor.constraint(equalTo: centerYAnchor),
                icon.widthAnchor.constraint(equalToConstant: 28),
                icon.heightAnchor.constraint(equalToConstant: 28),
                title.leadingAnchor.constraint(equalTo: icon.trailingAnchor, constant: 10),
                title.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
                title.bottomAnchor.constraint(equalTo: centerYAnchor, constant: 1),
                detail.leadingAnchor.constraint(equalTo: title.leadingAnchor),
                detail.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
                detail.topAnchor.constraint(equalTo: centerYAnchor, constant: 2),
            ])
        case .oneLine:
            NSLayoutConstraint.activate([
                icon.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 4),
                icon.centerYAnchor.constraint(equalTo: centerYAnchor),
                icon.widthAnchor.constraint(equalToConstant: 22),
                icon.heightAnchor.constraint(equalToConstant: 22),
                title.leadingAnchor.constraint(equalTo: icon.trailingAnchor, constant: 8),
                title.centerYAnchor.constraint(equalTo: centerYAnchor),
                title.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -6),
            ])
            detail.isHidden = true
        case .plain:
            icon.isHidden = true
            title.lineBreakMode = .byTruncatingMiddle
            detail.alignment = .right
            detail.setContentCompressionResistancePriority(.defaultHigh, for: .horizontal)
            NSLayoutConstraint.activate([
                title.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 6),
                title.centerYAnchor.constraint(equalTo: centerYAnchor),
                detail.leadingAnchor.constraint(greaterThanOrEqualTo: title.trailingAnchor, constant: 8),
                detail.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -6),
                detail.firstBaselineAnchor.constraint(equalTo: title.firstBaselineAnchor),
            ])
        }
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    func show(title: String, detail: String = "", icon: NSImage? = nil, dimmed: Bool = false) {
        self.title.stringValue = title
        self.title.textColor = dimmed ? .secondaryLabelColor : .labelColor
        self.detail.stringValue = detail
        self.detail.textColor = dimmed ? .tertiaryLabelColor : .secondaryLabelColor
        self.icon.image = icon
    }
}

/// Table view that reports the Delete key (⌫ or ⌦) instead of beeping.
final class AppTableView: NSTableView {
    var onDelete: (() -> Void)?

    override func keyDown(with event: NSEvent) {
        if let onDelete, let key = event.specialKey, key == .delete || key == .deleteForward {
            onDelete()
        } else {
            super.keyDown(with: event)
        }
    }
}

/// Small helpers shared by the app lists.
@MainActor
enum AppTable {
    /// A one-column table without header inside a bordered scroll view.
    static func make(rowHeight: CGFloat) -> (scroll: NSScrollView, table: AppTableView) {
        let table = AppTableView()
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("app"))
        column.resizingMask = .autoresizingMask
        table.addTableColumn(column)
        table.headerView = nil
        table.rowHeight = rowHeight
        table.style = .fullWidth
        table.columnAutoresizingStyle = .uniformColumnAutoresizingStyle
        table.intercellSpacing = NSSize(width: 0, height: 0)

        let scroll = NSScrollView()
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .bezelBorder
        scroll.translatesAutoresizingMaskIntoConstraints = false
        return (scroll, table)
    }

    /// Centered secondary text shown over an empty table.
    static func placeholder(over scroll: NSScrollView, in container: NSView) -> NSTextField {
        let label = NSTextField(labelWithString: "")
        label.textColor = .secondaryLabelColor
        label.alignment = .center
        label.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: scroll.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: scroll.centerYAnchor),
        ])
        return label
    }
}
