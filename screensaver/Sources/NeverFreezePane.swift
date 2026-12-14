import AppKit

/// The "Never freeze" pane of the Freezing section: the user's list of apps that the agent must not
/// pause (saved at once to freeze-never.json), and below it the apps that are protected anyway.
@MainActor
final class NeverFreezePane: NSViewController, NSTableViewDataSource, NSTableViewDelegate {
    private let store: NeverFreezeStore
    private var freeze: FreezeStatus?
    private var picker: RunningAppsPicker?

    private let table: AppTableView
    private let scroll: NSScrollView
    private let addRemove = NSSegmentedControl(
        images: [NSImage(named: NSImage.addTemplateName)!, NSImage(named: NSImage.removeTemplateName)!],
        trackingMode: .momentary, target: nil, action: nil)
    private let savedLabel = NSTextField(labelWithString: "")
    private let offNote = NSTextField(wrappingLabelWithString: Strings.freezeOffNote)
    private let protectedHeader = UI.header(Strings.alwaysProtected)
    private let protected = ProtectedAppsList()
    private var placeholder: NSTextField?
    private var savedTimer: Timer?

    init(store: NeverFreezeStore) {
        self.store = store
        (scroll, table) = AppTable.make(rowHeight: 40)
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    /// Reads the list again from disk; called when the pane comes on screen.
    func reload() {
        _ = view
        store.reload()
        reloadApps()
        protected.flashScrollers()
    }

    /// The "Add…" sheet with the apps open right now.
    @objc func showPicker() {
        guard let window = view.window, window.attachedSheet == nil else { return }
        let picker = RunningAppsPicker(apps: RunningAppsPicker.runningApps(excluding: store.contains))
        self.picker = picker
        picker.begin(on: window) { [weak self] outcome in
            guard let self else { return }
            self.picker = nil
            switch outcome {
            case .add(let entries): self.add(entries)
            case .chooseFromApplications:
                ApplicationChooser.begin(on: window) { [weak self] entries in self?.add(entries) }
            case .cancelled: break
            }
        }
        Log.write("never-freeze picker \(picker.windowNumber) shown")
    }

    /// Called when the status changes its freeze information. Redraws only on a real change.
    func update(_ freeze: FreezeStatus?) {
        guard freeze != self.freeze else { return }
        self.freeze = freeze
        if isViewLoaded { applyFreeze() }
    }

    // MARK: - View

    override func loadView() {
        let content = NSView()

        let explanation = NSTextField(wrappingLabelWithString: Strings.neverFreezeExplanation)
        offNote.textColor = .secondaryLabelColor
        let offRow = NSStackView(views: [UI.symbol("info.circle"), offNote])
        offRow.orientation = .horizontal
        offRow.alignment = .firstBaseline
        offRow.spacing = 6
        self.offRow = offRow

        table.allowsMultipleSelection = true
        table.allowsEmptySelection = true
        table.dataSource = self
        table.delegate = self
        table.onDelete = { [weak self] in self?.removeSelected() }

        addRemove.segmentStyle = .smallSquare
        addRemove.target = self
        addRemove.action = #selector(addRemoveClicked)
        addRemove.setWidth(28, forSegment: 0)
        addRemove.setWidth(28, forSegment: 1)
        addRemove.setToolTip(Strings.addAppTooltip, forSegment: 0)
        addRemove.setToolTip(Strings.removeAppTooltip, forSegment: 1)
        savedLabel.textColor = .secondaryLabelColor
        savedLabel.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        let bar = NSStackView(views: [addRemove, NSView(), savedLabel])
        bar.orientation = .horizontal

        let stack = NSStackView(views: [explanation, offRow, UI.header(Strings.yourApps), scroll, bar,
                                        protectedHeader, protected.view])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 8
        stack.setCustomSpacing(14, after: explanation)
        stack.setCustomSpacing(14, after: offRow)
        stack.setCustomSpacing(6, after: scroll)
        stack.setCustomSpacing(16, after: bar)
        stack.edgeInsets = NSEdgeInsets(top: 12, left: 0, bottom: 0, right: 0)
        stack.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 90),
            protected.view.heightAnchor.constraint(equalToConstant: ProtectedAppsList.height),
        ])
        for view in [explanation, offRow, scroll, bar, protected.view] as [NSView] {
            view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            view.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }
        explanation.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        offNote.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        scroll.setContentHuggingPriority(.defaultLow, for: .vertical)

        placeholder = AppTable.placeholder(over: scroll, in: content)
        placeholder?.stringValue = Strings.yourAppsEmpty
        view = content
        applyFreeze()
        reloadApps()
    }

    private var offRow: NSView?

    /// Note when freezing is off; protected list only when the agent reports one.
    private func applyFreeze() {
        offRow?.isHidden = freeze?.enabled ?? true
        let hasProtected = !(freeze?.builtinNever.isEmpty ?? true) || !(freeze?.configNever.isEmpty ?? true)
        protectedHeader.isHidden = !hasProtected
        protected.view.isHidden = !hasProtected
        if let freeze { protected.show(freeze) }
    }

    // MARK: - The user's list

    private func reloadApps() {
        table.reloadData()
        placeholder?.isHidden = !store.apps.isEmpty
        addRemove.setEnabled(table.numberOfSelectedRows > 0, forSegment: 1)
    }

    private func add(_ entries: [NeverFreezeEntry]) {
        guard !entries.isEmpty else { return }
        let before = store.apps
        let ok = store.add(entries)
        reloadApps()
        // Select what was just added, so the user sees where it went.
        let rows = IndexSet(store.apps.indices.filter { index in entries.contains { $0.isSameApp(as: store.apps[index]) } })
        table.selectRowIndexes(rows, byExtendingSelection: false)
        if let first = rows.first { table.scrollRowToVisible(first) }
        if !ok || store.apps != before { confirm(saved: ok) }
    }

    private func removeSelected() {
        let entries = table.selectedRowIndexes.map { store.apps[$0] }
        guard !entries.isEmpty else { return }
        let ok = store.remove(entries)
        reloadApps()
        confirm(saved: ok)
    }

    /// "Saved" for two seconds next to the buttons (or the failure, which stays).
    private func confirm(saved ok: Bool) {
        savedTimer?.invalidate()
        savedLabel.stringValue = ok ? Strings.saved : Strings.notSaved
        savedLabel.textColor = ok ? .secondaryLabelColor : .systemRed
        guard ok else { return }
        savedTimer = .onMain(every: 2, repeats: false) { [weak self] in self?.savedLabel.stringValue = "" }
    }

    @objc private func addRemoveClicked() {
        if addRemove.selectedSegment == 0 { showPicker() } else { removeSelected() }
    }

    // MARK: - Table

    func numberOfRows(in tableView: NSTableView) -> Int { store.apps.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("mine")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) as? AppCellView ?? AppCellView(style: .twoLines)
        cell.identifier = id
        let app = store.apps[row]
        cell.show(title: app.name, detail: app.bundleID.isEmpty ? app.path : app.bundleID, icon: app.icon)
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        addRemove.setEnabled(table.numberOfSelectedRows > 0, forSegment: 1)
    }
}
