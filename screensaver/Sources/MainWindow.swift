import AppKit

/// The "Idle Agent" window: a sidebar with the sections and the selected section beside it.
/// One window, reused; sections are created the first time they are shown.
@MainActor
final class MainWindowController: NSObject, NSWindowDelegate {
    private let context: AppContext
    private var window: NSWindow?
    private let sidebar = SidebarViewController()
    private let container = NSViewController()
    private var sections: [SectionID: SectionController] = [:]
    private var current: SectionID?

    init(context: AppContext) {
        self.context = context
        super.init()
        container.view = NSView()
        sidebar.onSelect = { [weak self] id in self?.select(id) }
        context.openSection = { [weak self] id in self?.show(id) }
    }

    /// Opens the window (on `section`, else where it was), or brings it to the front. The app has no
    /// Dock icon, so it must be activated explicitly or the window would open behind the frontmost app.
    func show(_ section: SectionID? = nil) {
        let window = self.window ?? makeWindow()
        let wasVisible = window.isVisible
        let target = section ?? current ?? .overview
        if target != current || !wasVisible {
            if target == current { sections[target]?.sectionDidAppear() } else { select(target) }
        }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        Log.write("main window \(window.windowNumber) shown (\(target.rawValue))")
    }

    /// "New Task…" from the menu bar or ⌘N: the window on Queue, with the wizard open.
    func startNewTask() {
        show(.queue)
        (sections[.queue] as? QueueSection)?.showNewTask()
    }

    /// Called on every status read (every 2 s).
    func update(freeze: FreezeStatus?) {
        guard freeze != context.freeze else { return }
        context.freeze = freeze
        sections.values.forEach { $0.freezeChanged() }
    }

    private func makeWindow() -> NSWindow {
        let split = NSSplitViewController()
        let side = NSSplitViewItem(sidebarWithViewController: sidebar)
        side.minimumThickness = 180
        side.maximumThickness = 240
        side.canCollapse = false
        let content = NSSplitViewItem(viewController: container)
        content.minimumThickness = 560
        split.addSplitViewItem(side)
        split.addSplitViewItem(content)

        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 660),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                              backing: .buffered, defer: false)
        window.title = "Idle Agent"
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.toolbar = NSToolbar(identifier: "main")
        window.toolbarStyle = .unified
        window.contentViewController = split
        window.setContentSize(NSSize(width: 960, height: 660))
        window.contentMinSize = NSSize(width: 800, height: 540)
        window.center()
        window.setFrameAutosaveName("IdleAgentMain")
        self.window = window
        return window
    }

    private func select(_ id: SectionID) {
        guard id != current else { return }
        if let current, let old = sections[current] {
            old.sectionDidDisappear()
            old.view.removeFromSuperview()
            old.removeFromParent()
        }
        let section = sections[id] ?? make(id)
        sections[id] = section
        current = id
        container.addChild(section)
        // The content starts below the title bar, the sidebar runs under it.
        section.view.translatesAutoresizingMaskIntoConstraints = false
        container.view.addSubview(section.view)
        let guide = container.view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            section.view.leadingAnchor.constraint(equalTo: container.view.leadingAnchor),
            section.view.trailingAnchor.constraint(equalTo: container.view.trailingAnchor),
            section.view.topAnchor.constraint(equalTo: guide.topAnchor),
            section.view.bottomAnchor.constraint(equalTo: container.view.bottomAnchor),
        ])
        sidebar.select(id)
        window?.subtitle = id.title
        section.sectionDidAppear()
    }

    private func make(_ id: SectionID) -> SectionController {
        switch id {
        case .overview: return OverviewSection(context: context)
        case .queue: return QueueSection(context: context)
        case .model: return ConfigSection(context: context, sections: ["Model"])
        case .schedule: return ConfigSection(context: context, sections: ["Schedule", "Limits", "Proactive"], takesUnclaimed: true)
        case .notion: return NotionSection(context: context)
        case .freezing: return FreezingSection(context: context)
        case .lessons: return LessonsSection(context: context)
        case .journal: return JournalSection(context: context)
        }
    }

    // Nothing is polled while the window is closed.
    func windowWillClose(_ notification: Notification) {
        if let current { sections[current]?.sectionDidDisappear() }
    }
}

/// The source list on the left.
@MainActor
final class SidebarViewController: NSViewController, NSTableViewDataSource, NSTableViewDelegate {
    var onSelect: ((SectionID) -> Void)?
    private let table = NSTableView()
    private let items = SectionID.allCases

    override func loadView() {
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("section"))
        table.addTableColumn(column)
        table.headerView = nil
        table.style = .sourceList
        table.rowSizeStyle = .medium
        table.allowsEmptySelection = false
        table.dataSource = self
        table.delegate = self
        table.setAccessibilityLabel(L("Sections"))
        let scroll = NSScrollView()
        scroll.documentView = table
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        view = scroll
    }

    func select(_ id: SectionID) {
        _ = view
        guard let row = items.firstIndex(of: id), table.selectedRow != row else { return }
        table.selectRowIndexes([row], byExtendingSelection: false)
    }

    func numberOfRows(in tableView: NSTableView) -> Int { items.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("sidebar")
        let cell: NSTableCellView
        if let reused = tableView.makeView(withIdentifier: id, owner: nil) as? NSTableCellView {
            cell = reused
        } else {
            cell = NSTableCellView()
            cell.identifier = id
            let image = NSImageView()
            let label = NSTextField(labelWithString: "")
            image.translatesAutoresizingMaskIntoConstraints = false
            label.translatesAutoresizingMaskIntoConstraints = false
            cell.addSubview(image)
            cell.addSubview(label)
            cell.imageView = image
            cell.textField = label
            NSLayoutConstraint.activate([
                image.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 2),
                image.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
                image.widthAnchor.constraint(equalToConstant: 20),
                label.leadingAnchor.constraint(equalTo: image.trailingAnchor, constant: 6),
                label.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                label.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
            ])
        }
        cell.textField?.stringValue = items[row].title
        cell.imageView?.image = NSImage(systemSymbolName: items[row].symbol, accessibilityDescription: nil)
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        guard table.selectedRow >= 0 else { return }
        onSelect?(items[table.selectedRow])
    }
}
