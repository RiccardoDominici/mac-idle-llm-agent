import AppKit

/// One task of the queue, as `api tasks` gives it.
struct TaskItem {
    var json: JSONObject
    var id: String { json.string("id") }
    var title: String { json.string("title").isEmpty ? L("Untitled task") : json.string("title") }
    var type: String { json.string("type") }
    var state: String { json.string("state") }
    var priority: String { json.string("priority") }
    var modified: String { json.string("modified") }
    var isQueued: Bool { state.caseInsensitiveCompare("Queued") == .orderedSame }
    var needsReview: Bool { state.caseInsensitiveCompare("Needs review") == .orderedSame }
    var isRunning: Bool { state.caseInsensitiveCompare("Running") == .orderedSame }
    var notionURL: URL? { json.optionalString("notion_url").flatMap(URL.init(string:)).flatMap { $0.scheme == nil ? nil : $0 } }

    /// The state and priority as shown; the agent's English values stay what the code compares.
    var stateText: String { Self.stateText(state) }
    var priorityText: String { Self.priorityText(priority) }

    static func stateText(_ state: String) -> String {
        switch state.lowercased() {
        case "queued": return L("Queued")
        case "running": return L("Running")
        case "done": return L("Done")
        case "failed": return L("Failed")
        case "needs review": return L("Needs review")
        case "cancelled": return L("Cancelled")
        default: return state
        }
    }

    static func priorityText(_ priority: String) -> String {
        switch priority.lowercased() {
        case "high": return L("High")
        case "normal": return L("Normal")
        case "low": return L("Low")
        default: return priority.capitalized
        }
    }

    static func color(state: String) -> NSColor {
        switch state.lowercased() {
        case "running": return .systemGreen
        case "needs review": return .systemOrange
        case "done": return .systemBlue
        case "failed": return .systemRed
        case "queued": return .systemGray
        default: return .tertiaryLabelColor
        }
    }
}

/// Queue: the tasks, a filter, the selected task's details, and New / Cancel / Accept / Reject.
@MainActor
final class QueueSection: SectionController, NSTableViewDataSource, NSTableViewDelegate {
    private enum Filter: Int { case active, review, all }

    private var all: [TaskItem] = []
    private var shown: [TaskItem] = []
    private var filter = Filter.active
    private var loading = false
    private var selectedID: String?
    private var launchStatesDone = false

    private let filterControl = NSSegmentedControl(labels: [L("Active"), L("Needs Review"), L("All")], trackingMode: .selectOne,
                                                   target: nil, action: nil)
    private let countLabel = UI.label()
    private let notice = MessageBar()
    private let scroll: NSScrollView
    private let table: AppTableView
    private var placeholder: NSTextField?
    private lazy var detail = TaskDetailView(api: context.api) { [weak self] message, style in
        self?.notice.show(message, style: style)
        self?.refresh()
    }
    private var newTask: NewTaskWizard?
    private let split = NSSplitView()
    private var dividerPlaced = false

    override var refreshIntervalS: TimeInterval? { 4 }

    override init(context: AppContext) {
        (scroll, table) = UI.table(columns: [("state", L("State"), 112), ("type", L("Type"), 118), ("title", L("Title"), 280),
                                             ("priority", L("Priority"), 70), ("modified", L("Modified"), 130)],
                                   flexible: "title", rowHeight: 26)
        super.init(context: context)
    }

    override func makeContent() -> NSView {
        filterControl.selectedSegment = filter.rawValue
        filterControl.target = self
        filterControl.action = #selector(filterChanged)
        filterControl.setAccessibilityLabel(L("Filter"))
        countLabel.textColor = .secondaryLabelColor
        let add = UI.button(NewTaskText.menuItem, self, #selector(showNewTask))
        // the one thing to do here when the list is empty: it stands out, and ⌘N reaches it from the menu
        add.image = NSImage(systemSymbolName: "plus", accessibilityDescription: nil)
        add.imagePosition = .imageLeading
        add.bezelColor = .controlAccentColor
        add.toolTip = L("Set up a task step by step (⌘N)")
        let bar = UI.row([filterControl, countLabel, UI.spacer(), add], spacing: 10)
        countLabel.setContentHuggingPriority(.required, for: .vertical)
        countLabel.firstBaselineAnchor.constraint(equalTo: add.firstBaselineAnchor).isActive = true

        table.dataSource = self
        table.delegate = self
        table.setAccessibilityLabel(L("Tasks"))

        split.isVertical = false
        split.dividerStyle = .thin
        let top = NSView()
        UI.fill(top, with: scroll, insets: NSEdgeInsets(top: 0, left: 0, bottom: 8, right: 0))
        placeholder = AppTable.placeholder(over: scroll, in: top)
        split.addArrangedSubview(top)
        split.addArrangedSubview(detail)
        split.setHoldingPriority(.defaultLow, forSubviewAt: 0)
        top.heightAnchor.constraint(greaterThanOrEqualToConstant: 110).isActive = true
        detail.heightAnchor.constraint(greaterThanOrEqualToConstant: 230).isActive = true

        // The split view sits in a plain container: inside a stack view its own layout stays ambiguous.
        let holder = NSView()
        UI.fill(holder, with: split)
        let stack = UI.column([bar, notice, holder], spacing: 10)
        UI.fillWidth(stack)
        holder.setContentHuggingPriority(.init(1), for: .vertical)
        // the split view holds its panes' sizes with some force: the bar must hold its own harder
        bar.setHuggingPriority(.required, for: .vertical)
        notice.setContentHuggingPriority(.required, for: .vertical)
        return stack
    }

    /// The list starts with about two fifths of the height; the user can drag the divider.
    override func viewDidLayout() {
        super.viewDidLayout()
        guard !dividerPlaced, split.bounds.height > 300 else { return }
        dividerPlaced = true
        split.setPosition((split.bounds.height * 0.4).rounded(), ofDividerAt: 0)
    }

    // MARK: - Loading

    override func refresh() {
        guard !loading else { return }
        loading = true
        let wantsAll = filter == .all
        context.api.call("tasks", wantsAll ? ["--all"] : []) { [weak self] result in
            guard let self else { return }
            self.loading = false
            guard let answer = self.unwrap(result) else { return }
            // the answer to an older filter is dropped: the next refresh asks again
            guard wantsAll == (self.filter == .all) else { return self.refresh() }
            self.all = answer.objects("tasks").map(TaskItem.init(json:))
            self.applyFilter()
            self.runLaunchStates()
        }
    }

    private func applyFilter() {
        switch filter {
        case .active: shown = all.filter { $0.isQueued || $0.isRunning || $0.needsReview }
        case .review: shown = all.filter(\.needsReview)
        case .all: shown = all
        }
        let keep = selectedID
        table.reloadData()
        // reloadData drops the selection: put it back on the same task, wherever it moved
        if let keep, let row = shown.firstIndex(where: { $0.id == keep }) {
            table.selectRowIndexes([row], byExtendingSelection: false)
        } else {
            selectedID = nil
            table.deselectAll(nil)
        }
        countLabel.stringValue = shown.count == 1 ? L("1 task") : L("%1$ld tasks", shown.count)
        placeholder?.stringValue = filter == .review ? L("Nothing waits for your review.") : L("No tasks. Click New Task… to set one up.")
        placeholder?.isHidden = !shown.isEmpty
        detail.show(shown.first { $0.id == selectedID })
    }

    private func select(id: String) {
        guard let row = shown.firstIndex(where: { $0.id == id }) else { return }
        table.selectRowIndexes([row], byExtendingSelection: false)
        table.scrollRowToVisible(row)
    }

    /// `--ui-state filter=all|review`, `task=ID`, `new-task`.
    private func runLaunchStates() {
        guard !launchStatesDone else { return }
        launchStatesDone = true
        if let name = context.uiOption("filter"), let wanted = ["active": Filter.active, "review": .review, "all": .all][name],
           wanted != filter {
            filter = wanted
            filterControl.selectedSegment = wanted.rawValue
            launchStatesDone = false    // run the rest once the right list has arrived
            return refresh()
        }
        if let id = context.uiOption("task") { select(id: id) }
        if context.uiFlag("new-task") { showNewTask() }
    }

    // MARK: - Actions

    @objc private func filterChanged() {
        filter = Filter(rawValue: filterControl.selectedSegment) ?? .active
        applyFilter()
        refresh()
    }

    /// Opens the New Task wizard, unless a sheet is already up. Also reached from the menu bar and ⌘N.
    @objc func showNewTask() {
        guard let window = view.window, window.attachedSheet == nil else { return }
        let wizard = NewTaskWizard(api: context.api, initialType: context.uiOption("type"))
        newTask = wizard
        wizard.begin(on: window) { [weak self] id in
            guard let self else { return }
            self.newTask = nil
            guard let id else { return }
            self.notice.show(NewTaskText.added, style: .success)
            self.selectedID = id
            self.refresh()
        }
    }

    // MARK: - Table

    func numberOfRows(in tableView: NSTableView) -> Int { shown.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let task = shown[row]
        switch tableColumn?.identifier.rawValue {
        case "state":
            let id = NSUserInterfaceItemIdentifier("state")
            let cell = tableView.makeView(withIdentifier: id, owner: nil) as? BadgeCellView ?? BadgeCellView()
            cell.identifier = id
            cell.badge.show(task.stateText, color: TaskItem.color(state: task.state))
            return cell
        case "type": return UI.cell(in: tableView, id: "type", text: task.type, secondary: true)
        case "priority": return UI.cell(in: tableView, id: "priority", text: task.priorityText, secondary: task.priority == "normal")
        case "modified": return UI.cell(in: tableView, id: "modified", text: JSONValue.shortDate(task.modified), secondary: true)
        default: return UI.cell(in: tableView, id: "title", text: task.title, tooltip: task.title)
        }
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        let row = table.selectedRow
        let id = shown.indices.contains(row) ? shown[row].id : nil
        guard id != selectedID else { return }
        selectedID = id
        detail.show(shown.first { $0.id == id })
    }
}

/// A table cell holding one badge.
final class BadgeCellView: NSTableCellView {
    let badge = Badge()

    init() {
        super.init(frame: .zero)
        badge.translatesAutoresizingMaskIntoConstraints = false
        addSubview(badge)
        NSLayoutConstraint.activate([
            badge.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 4),
            badge.centerYAnchor.constraint(equalTo: centerYAnchor),
        ])
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }
}
