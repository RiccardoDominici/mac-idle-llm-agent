import AppKit

/// Freezing: the on/off switch, the apps that are never paused, what would be paused right now,
/// and the remaining freeze settings.
@MainActor
final class FreezingSection: SectionController {
    private lazy var toggle = ConfigForm(context: context, sections: ["Freezing"], keys: ["freeze_apps"], mode: .immediate)
    private lazy var settings = ConfigForm(context: context, sections: ["Freezing"], excluding: ["freeze_apps"])
    private lazy var neverFreeze = NeverFreezePane(store: context.neverFreeze)
    private lazy var plan = FreezePlanPane(api: context.api)
    private let tabs = NSTabView()

    override func makeContent() -> NSView {
        for (label, view) in [(L("Never Freeze"), neverFreeze.view), (L("Would Be Frozen Now"), plan), (L("More Settings"), settings.view)] {
            let item = NSTabViewItem()
            item.label = label
            let holder = NSView()
            UI.fill(holder, with: view, insets: NSEdgeInsets(top: 4, left: 4, bottom: 4, right: 4))
            item.view = holder
            tabs.addTabViewItem(item)
        }
        addChild(neverFreeze)
        if let name = context.uiOption("tab"), let index = ["never": 0, "plan": 1, "settings": 2][name] {
            tabs.selectTabViewItem(at: index)
        }
        let stack = UI.column([toggle.view, tabs], spacing: 14)
        UI.fillWidth(stack)
        tabs.setContentHuggingPriority(.init(1), for: .vertical)
        neverFreeze.update(context.freeze)
        return stack
    }

    override func refresh() {
        toggle.load()
        settings.load()
        plan.refresh()
    }

    override func sectionDidAppear() {
        super.sectionDidAppear()
        neverFreeze.reload()
        // `--ui-state picker`: the "add apps" sheet of the Never Freeze tab, once the window is there
        guard context.uiFlag("picker"), !launchStatesDone else { return }
        launchStatesDone = true
        DispatchQueue.main.async { [weak self] in
            self?.tabs.selectTabViewItem(at: 0)
            self?.neverFreeze.showPicker()
        }
    }

    private var launchStatesDone = false

    override func freezeChanged() { neverFreeze.update(context.freeze) }
}

/// "Would be frozen now": the apps `api freeze-plan` would pause and those it would leave running,
/// with a button that resumes everything that is paused.
@MainActor
final class FreezePlanPane: NSView, NSTableViewDataSource, NSTableViewDelegate {
    private let api: ApiClient
    private var freeze: [JSONObject] = []
    private var keep: [JSONObject] = []
    private var loading = false

    private let summary = UI.text(secondary: true)
    private let freezeScroll: NSScrollView
    private let freezeTable: AppTableView
    private let keepScroll: NSScrollView
    private let keepTable: AppTableView
    private let notice = MessageBar()
    private lazy var thawButton = UI.button(L("Thaw Everything Now"), self, #selector(thaw))
    private lazy var refreshButton = UI.button(L("Refresh"), self, #selector(refreshPressed))

    init(api: ApiClient) {
        self.api = api
        (freezeScroll, freezeTable) = UI.table(columns: [("app", L("App"), 220), ("processes", L("Processes"), 80), ("memory", L("Memory"), 90)],
                                               flexible: "app")
        (keepScroll, keepTable) = UI.table(columns: [("app", L("App"), 180), ("memory", L("Memory"), 80), ("reason", L("Why it keeps running"), 240)],
                                           flexible: "reason")
        super.init(frame: .zero)
        for table in [freezeTable, keepTable] {
            table.dataSource = self
            table.delegate = self
            table.selectionHighlightStyle = .none
        }
        freezeTable.setAccessibilityLabel(L("Would be frozen"))
        keepTable.setAccessibilityLabel(L("Would keep running"))
        thawButton.toolTip = L("Resumes every app the agent has paused, right now")
        let bar = UI.row([thawButton, refreshButton, UI.spacer()], spacing: 8)
        let stack = UI.column([summary, freezeScroll, UI.header(L("Would keep running")), keepScroll, notice, bar], spacing: 8)
        stack.setCustomSpacing(14, after: freezeScroll)
        stack.edgeInsets = NSEdgeInsets(top: 12, left: 0, bottom: 0, right: 0)
        UI.fill(self, with: stack)
        UI.fillWidth(stack)
        freezeScroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 80).isActive = true
        keepScroll.heightAnchor.constraint(equalTo: freezeScroll.heightAnchor).isActive = true
        freezeScroll.setContentHuggingPriority(.init(1), for: .vertical)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    /// Read-only: lists, pauses nothing.
    func refresh() {
        guard !loading else { return }
        loading = true
        refreshButton.isEnabled = false
        api.call("freeze-plan", timeout: 30) { [weak self] result in
            guard let self else { return }
            self.loading = false
            self.refreshButton.isEnabled = true
            switch result {
            case .failure(let failure):
                self.summary.stringValue = failure.message
            case .success(let answer):
                self.freeze = answer.objects("freeze")
                self.keep = answer.objects("keep")
                let megabytes = self.freeze.compactMap { $0.int("rss_mb") }.reduce(0, +)
                let held = Self.memory(megabytes)
                let wouldPause = self.freeze.count == 1
                    ? L("If the agent started working now, it would pause 1 app holding %1$@ of memory.", held)
                    : L("If the agent started working now, it would pause %1$ld apps holding %2$@ of memory.", self.freeze.count, held)
                let state = answer.bool("enabled") ? "" : " " + L("Freezing is off: nothing is paused until you turn it on.")
                let blocked = answer.string("blocked")
                self.summary.stringValue = blocked.isEmpty
                    ? wouldPause + state
                    : L("Nothing may be frozen right now: %1$@", blocked)
                self.freezeTable.reloadData()
                self.keepTable.reloadData()
            }
        }
    }

    private static func memory(_ megabytes: Int) -> String {
        megabytes >= 1024 ? L("%1$.1f GB", Double(megabytes) / 1024) : L("%1$ld MB", megabytes)
    }

    @objc private func refreshPressed() { refresh() }

    @objc private func thaw() {
        thawButton.isEnabled = false
        api.call("thaw", timeout: 30) { [weak self] result in
            guard let self else { return }
            self.thawButton.isEnabled = true
            switch result {
            case .failure(let failure): self.notice.show(failure.message, style: .error)
            case .success(let answer):
                let count = answer.int("thawed") ?? 0
                let stuck = answer.int("still_stopped") ?? 0
                if stuck > 0 || answer["ok"] as? Bool == false {
                    self.notice.show(
                        L("%1$ld resumed, but %2$ld process(es) did not start again. Try once more, or see docs/troubleshooting.md.", count, stuck),
                        style: .warning)
                } else {
                    self.notice.show(count == 0 ? L("Nothing was frozen.") : (count == 1 ? L("1 process resumed.") : L("%1$ld processes resumed.", count)), style: .success)
                }
            }
        }
    }

    func numberOfRows(in tableView: NSTableView) -> Int { tableView === freezeTable ? freeze.count : keep.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let item = tableView === freezeTable ? freeze[row] : keep[row]
        switch tableColumn?.identifier.rawValue {
        case "processes": return UI.cell(in: tableView, id: "processes", text: item.int("processes").map(String.init) ?? "", secondary: true)
        case "memory": return UI.cell(in: tableView, id: "memory", text: item.int("rss_mb").map(Self.memory) ?? "", secondary: true)
        case "reason":
            // the reason already names the list that spares the app; `source` only adds it when missing
            let reason = item.string("reason")
            let text = reason.isEmpty ? item.string("source") : reason
            return UI.cell(in: tableView, id: "reason", text: text, secondary: true, tooltip: text)
        default:
            let id = NSUserInterfaceItemIdentifier("planApp")
            let cell = tableView.makeView(withIdentifier: id, owner: nil) as? AppCellView ?? AppCellView(style: .oneLine)
            cell.identifier = id
            let entry = NeverFreezeEntry(name: item.string("app"), bundleID: item.string("bundle_id"))
            cell.show(title: entry.name, icon: entry.icon)
            cell.toolTip = entry.bundleID
            return cell
        }
    }

    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { false }
}
