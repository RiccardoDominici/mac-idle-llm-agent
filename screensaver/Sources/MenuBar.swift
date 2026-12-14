import AppKit

/// Menu bar icon (a crescent moon, with a coloured dot while busy) and its menu.
@MainActor
final class MenuBar: NSObject {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let controls: ControlFiles
    private let headline = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private var detailLines: [NSMenuItem] = (0..<6).map { _ in NSMenuItem(title: "", action: nil, keyEquivalent: "") }
    private let startNowItem = NSMenuItem(title: MenuText.startNow, action: nil, keyEquivalent: "")
    private let stopNowItem = NSMenuItem(title: MenuText.stopNow, action: nil, keyEquivalent: "")
    private let skipTonightItem = NSMenuItem(title: MenuText.skipTonight, action: nil, keyEquivalent: "")
    private let openQueueItem = NSMenuItem(title: MenuText.openQueue, action: nil, keyEquivalent: "")
    private let openNeverFreeze: () -> Void
    private let openMainWindow: () -> Void
    private let newTask: () -> Void
    private var shownPhase: Phase?
    private var queueURL: URL?

    init(controls: ControlFiles, openMainWindow: @escaping () -> Void, newTask: @escaping () -> Void,
         openNeverFreeze: @escaping () -> Void) {
        self.controls = controls
        self.openMainWindow = openMainWindow
        self.newTask = newTask
        self.openNeverFreeze = openNeverFreeze
        super.init()

        let menu = NSMenu()
        menu.autoenablesItems = false
        // what the agent is doing and why: read-only lines
        headline.isEnabled = false
        menu.addItem(headline)
        for line in detailLines {
            line.isEnabled = false
            line.indentationLevel = 1
            line.isHidden = true
            menu.addItem(line)
        }
        menu.addItem(.separator())
        // what you can tell it to do
        wire(startNowItem, #selector(startNowAction), tip: MenuText.startNowTip, in: menu)
        wire(stopNowItem, #selector(stopNowAction), tip: MenuText.stopNowTip, in: menu)
        wire(skipTonightItem, #selector(toggleSkipTonight), tip: MenuText.skipTonightTip, in: menu)
        menu.addItem(.separator())
        // what you can give it to do
        let newTaskItem = makeItem(MenuText.newTask, #selector(newTaskAction), key: "n")
        newTaskItem.toolTip = MenuText.newTaskTip
        menu.addItem(newTaskItem)
        wire(openQueueItem, #selector(openQueue), tip: nil, in: menu)
        menu.addItem(makeItem(MenuText.neverFrozen, #selector(neverFreezeAction)))
        menu.addItem(makeItem(Strings.openMainWindow, #selector(openMainWindowAction), key: ","))
        menu.addItem(.separator())
        menu.addItem(makeItem(MenuText.quit, #selector(quit), key: "q"))
        item.menu = menu
        update(.empty)
    }

    /// Called on every status read (every 2 s), including while the menu is open.
    func update(_ status: Status) {
        if status.phase != shownPhase {
            shownPhase = status.phase
            item.button?.image = Self.dot(Self.color(status.phase))
        }
        let title = MenuText.headline(status)
        if headline.title != title {
            headline.attributedTitle = NSAttributedString(string: title, attributes: [
                .font: NSFont.boldSystemFont(ofSize: NSFont.systemFontSize), .foregroundColor: NSColor.labelColor,
            ])
            headline.title = title
        }
        let details = MenuText.details(status)
        for (i, line) in detailLines.enumerated() {
            let text = i < details.count ? details[i] : ""
            if line.title != text {
                line.attributedTitle = NSAttributedString(string: text, attributes: [
                    .font: NSFont.menuFont(ofSize: NSFont.smallSystemFontSize),
                    .foregroundColor: NSColor.secondaryLabelColor,
                ])
                line.title = text
            }
            line.isHidden = text.isEmpty
        }
        item.button?.toolTip = ([title] + details).joined(separator: "\n")
        startNowItem.state = controls.startRequested ? .on : .off
        startNowItem.isEnabled = status.phase == .idle
        stopNowItem.isEnabled = status.phase != .idle || controls.startRequested
        skipTonightItem.state = controls.dontStart ? .on : .off
        // "Open task queue" is shown only when the agent reports a queue URL.
        queueURL = status.queueLink
        openQueueItem.isHidden = status.queueURL.isEmpty
        openQueueItem.isEnabled = queueURL != nil
    }

    static func color(_ phase: Phase) -> NSColor {
        switch phase {
        case .idle: return .systemGray
        case .starting, .stopping: return .systemBlue
        case .working: return .systemGreen
        }
    }

    /// A crescent moon (like the app icon), with a small coloured dot while the agent is busy.
    /// Idle: a plain template image, drawn by the system in the menu bar's own colour.
    /// Busy: drawn at display time in the label colour, so it follows a light or dark menu bar.
    private static func dot(_ color: NSColor) -> NSImage {
        let busy = color != .systemGray
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { _ in
            NSGraphicsContext.current?.saveGraphicsState()
            // everything but the carving disc, then the moon disc inside it: a crescent, no seams
            let outside = NSBezierPath(rect: NSRect(x: 0, y: 0, width: 18, height: 18))
            outside.append(NSBezierPath(ovalIn: NSRect(x: 6.5, y: 5.5, width: 12, height: 12)))
            outside.windingRule = .evenOdd
            outside.setClip()
            (busy ? NSColor.labelColor : NSColor.black).setFill()
            NSBezierPath(ovalIn: NSRect(x: 2, y: 2, width: 14, height: 14)).fill()
            NSGraphicsContext.current?.restoreGraphicsState()
            if busy {
                color.setFill()
                NSBezierPath(ovalIn: NSRect(x: 11.5, y: 8.5, width: 5.5, height: 5.5)).fill()
            }
            return true
        }
        image.isTemplate = !busy
        image.accessibilityDescription = "Idle Agent"
        return image
    }

    private func wire(_ menuItem: NSMenuItem, _ action: Selector, tip: String?, in menu: NSMenu) {
        menuItem.target = self
        menuItem.action = action
        menuItem.toolTip = tip
        menu.addItem(menuItem)
    }

    private func makeItem(_ title: String, _ action: Selector, key: String = "") -> NSMenuItem {
        let menuItem = NSMenuItem(title: title, action: action, keyEquivalent: key)
        menuItem.target = self
        return menuItem
    }

    @objc private func stopNowAction() {
        controls.stopNow()
        startNowItem.state = .off
    }

    @objc private func startNowAction() {
        controls.startNow()
        startNowItem.state = .on
    }

    @objc private func toggleSkipTonight() {
        controls.setDontStart(!controls.dontStart)
        skipTonightItem.state = controls.dontStart ? .on : .off
    }

    @objc private func openQueue() {
        if let url = queueURL { NSWorkspace.shared.open(url) }
    }

    @objc private func neverFreezeAction() { openNeverFreeze() }

    @objc private func openMainWindowAction() { openMainWindow() }

    @objc private func newTaskAction() { newTask() }

    @objc private func quit() { NSApp.terminate(nil) }
}
