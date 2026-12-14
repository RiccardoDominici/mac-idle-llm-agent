import AppKit

/// Sheet listing the regular apps that are open right now (minus the ones already in the list):
/// search field, multiple selection, "Add", and a button to pick an app from /Applications instead.
@MainActor
final class RunningAppsPicker: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSSearchFieldDelegate {
    enum Outcome {
        case add([NeverFreezeEntry])
        case chooseFromApplications
        case cancelled
    }

    private let all: [NeverFreezeEntry]
    private var shown: [NeverFreezeEntry]
    private let sheet: NSWindow
    private let table: AppTableView
    private let scroll: NSScrollView
    private let search = NSSearchField()
    private let addButton = NSButton(title: Strings.add, target: nil, action: nil)
    private var placeholder: NSTextField?
    private weak var parent: NSWindow?

    /// The open regular apps (the ones with a Dock icon), sorted by name, without those `isListed`.
    static func runningApps(excluding isListed: (NeverFreezeEntry) -> Bool) -> [NeverFreezeEntry] {
        var list: [NeverFreezeEntry] = []
        for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular {
            let entry = NeverFreezeEntry(runningApp: app)
            guard !entry.name.isEmpty, !isListed(entry), !list.contains(where: { $0.isSameApp(as: entry) })
            else { continue }
            list.append(entry)
        }
        return list.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }

    init(apps: [NeverFreezeEntry]) {
        all = apps
        shown = apps
        (scroll, table) = AppTable.make(rowHeight: 30)
        sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 420, height: 380),
                         styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        super.init()
        sheet.isReleasedWhenClosed = false
        sheet.contentMinSize = NSSize(width: 380, height: 300)
        build()
    }

    var windowNumber: Int { sheet.windowNumber }

    func begin(on parent: NSWindow, completion: @escaping (Outcome) -> Void) {
        self.parent = parent
        parent.beginSheet(sheet) { [self] response in
            switch response {
            case .OK: completion(.add(table.selectedRowIndexes.map { shown[$0] }))
            case .continue: completion(.chooseFromApplications)
            default: completion(.cancelled)
            }
        }
        sheet.makeFirstResponder(search)
    }

    // MARK: - Layout

    private func build() {
        let content = NSView()
        sheet.contentView = content

        let title = NSTextField(labelWithString: Strings.pickerTitle)
        title.font = .boldSystemFont(ofSize: NSFont.systemFontSize)
        let subtitle = NSTextField(labelWithString: Strings.pickerSubtitle)
        subtitle.textColor = .secondaryLabelColor

        search.placeholderString = Strings.pickerSearch
        search.delegate = self
        search.sendsSearchStringImmediately = true

        table.allowsMultipleSelection = true
        table.allowsEmptySelection = true
        table.dataSource = self
        table.delegate = self
        table.target = self
        table.doubleAction = #selector(confirm)

        let choose = NSButton(title: Strings.chooseFromApplications, target: self, action: #selector(chooseFromApplications))
        let cancel = NSButton(title: Strings.cancel, target: self, action: #selector(cancelAction))
        cancel.keyEquivalent = "\u{1b}"
        addButton.target = self
        addButton.action = #selector(confirm)
        addButton.keyEquivalent = "\r"

        let buttons = NSStackView(views: [choose, NSView(), cancel, addButton])
        buttons.orientation = .horizontal
        buttons.spacing = 8

        let stack = NSStackView(views: [title, subtitle, search, scroll, buttons])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.setCustomSpacing(2, after: title)
        stack.setCustomSpacing(12, after: subtitle)
        stack.setCustomSpacing(14, after: scroll)
        stack.edgeInsets = NSEdgeInsets(top: 18, left: 20, bottom: 18, right: 20)
        stack.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            cancel.widthAnchor.constraint(greaterThanOrEqualToConstant: 76),
            addButton.widthAnchor.constraint(greaterThanOrEqualToConstant: 76),
        ])
        for view in [search, scroll, buttons] as [NSView] {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -40).isActive = true
        }
        scroll.setContentHuggingPriority(.defaultLow, for: .vertical)
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 150).isActive = true

        placeholder = AppTable.placeholder(over: scroll, in: content)
        refresh()
    }

    private func refresh() {
        table.reloadData()
        placeholder?.stringValue = all.isEmpty ? Strings.pickerEmpty : Strings.pickerNoMatch
        placeholder?.isHidden = !shown.isEmpty
        addButton.isEnabled = table.numberOfSelectedRows > 0
    }

    // MARK: - Search and actions

    func controlTextDidChange(_ notification: Notification) {
        let query = search.stringValue.trimmingCharacters(in: .whitespaces)
        let selected = table.selectedRowIndexes.map { shown[$0] }
        shown = query.isEmpty ? all : all.filter {
            $0.name.localizedCaseInsensitiveContains(query) || $0.bundleID.localizedCaseInsensitiveContains(query)
        }
        refresh()
        // Keep what was selected, as far as it is still shown; a single match is selected for you.
        var rows = IndexSet(shown.indices.filter { selected.contains(shown[$0]) })
        if rows.isEmpty, shown.count == 1, !query.isEmpty { rows = [0] }
        table.selectRowIndexes(rows, byExtendingSelection: false)
        addButton.isEnabled = !rows.isEmpty
    }

    @objc private func confirm() {
        guard table.numberOfSelectedRows > 0 else { return }
        parent?.endSheet(sheet, returnCode: .OK)
    }

    @objc private func cancelAction() { parent?.endSheet(sheet, returnCode: .cancel) }

    @objc private func chooseFromApplications() { parent?.endSheet(sheet, returnCode: .continue) }

    // MARK: - Table

    func numberOfRows(in tableView: NSTableView) -> Int { shown.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("running")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) as? AppCellView ?? AppCellView(style: .oneLine)
        cell.identifier = id
        cell.show(title: shown[row].name, icon: shown[row].icon)
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        addButton.isEnabled = table.numberOfSelectedRows > 0
    }
}
