import AppKit

/// A dashed box that takes a folder (or a file) dragged from the Finder.
final class FolderDropZone: NSView {
    var onDrop: ((String) -> Void)?
    private let label = UI.label()
    private let icon = UI.symbol("square.and.arrow.down")
    private var isTargeted = false { didSet { needsDisplay = true } }

    var text: String {
        get { label.stringValue }
        set { label.stringValue = newValue }
    }

    init() {
        super.init(frame: .zero)
        label.textColor = .secondaryLabelColor
        let row = UI.row([icon, label], spacing: 8)
        row.translatesAutoresizingMaskIntoConstraints = false
        addSubview(row)
        NSLayoutConstraint.activate([
            row.centerXAnchor.constraint(equalTo: centerXAnchor),
            row.centerYAnchor.constraint(equalTo: centerYAnchor),
            row.leadingAnchor.constraint(greaterThanOrEqualTo: leadingAnchor, constant: 12),
            heightAnchor.constraint(equalToConstant: 76),
        ])
        registerForDraggedTypes([.fileURL])
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override func draw(_ dirtyRect: NSRect) {
        let shape = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 8, yRadius: 8)
        if isTargeted {
            NSColor.controlAccentColor.withAlphaComponent(0.14).setFill()
            shape.fill()
        }
        (isTargeted ? NSColor.controlAccentColor : NSColor.tertiaryLabelColor).setStroke()
        shape.lineWidth = isTargeted ? 2 : 1
        shape.setLineDash([5, 4], count: 2, phase: 0)
        shape.stroke()
    }

    private func path(_ sender: NSDraggingInfo) -> String? {
        let urls = sender.draggingPasteboard.readObjects(forClasses: [NSURL.self],
                                                         options: [.urlReadingFileURLsOnly: true]) as? [URL]
        return urls?.first.map { ($0.path as NSString).abbreviatingWithTildeInPath }
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        isTargeted = path(sender) != nil
        return isTargeted ? .copy : []
    }

    override func draggingExited(_ sender: NSDraggingInfo?) { isTargeted = false }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        isTargeted = false
        guard let path = path(sender) else { return false }
        onDrop?(path)
        return true
    }
}
