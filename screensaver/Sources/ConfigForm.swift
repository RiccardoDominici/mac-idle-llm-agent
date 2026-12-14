import AppKit

/// A form generated from the `fields` of `api config`: the rows of the chosen fields grouped by
/// section, the advanced ones folded under "Advanced", and a bar with Revert and Apply. Apply sends
/// only the changed keys with `api config-set`, shows a validation error next to its field, and
/// offers to restart the agent when the change needs it.
@MainActor
final class ConfigForm: NSObject {
    /// `.apply`: changes wait for the Apply button. `.immediate`: every change is saved at once (switches).
    enum Mode { case apply, immediate }

    let view = NSView()
    /// Called after the configuration was read or saved, with the raw configuration.
    var onConfig: ((JSONObject) -> Void)?

    private let context: AppContext
    private let mode: Mode
    private let wanted: (ConfigField, _ claimed: Bool) -> Bool
    private let sectionOrder: [String]
    private let header: [NSView]

    private var rows: [FieldRow] = []
    private var signature = ""
    private let stack = NSStackView()
    private let advancedToggle = NSButton(title: L("Advanced"), target: nil, action: nil)
    private let advancedStack = NSStackView()
    private let statusBar = MessageBar()
    private let stateLabel = UI.label()
    private lazy var revertButton = UI.button(L("Revert"), self, #selector(revert))
    private lazy var applyButton = UI.button(L("Apply"), self, #selector(apply))
    private var scroll: NSScrollView?
    private var busy = false

    /// Sections that have a pane of their own; a form with `takesUnclaimed` shows all the others too,
    /// so a section added to the agent later is never lost.
    static let claimedSections: Set<String> = ["Model", "Schedule", "Limits", "Proactive", "Notion", "Report", "Freezing"]

    /// - Parameters:
    ///   - sections: the `section` names to show, in this order.
    ///   - takesUnclaimed: also show the sections no pane claims (e.g. "General").
    ///   - keys: if given, only these keys; `excluding` removes keys.
    ///   - header: views shown above the generated rows (inside the scrolling area).
    init(context: AppContext, sections: [String], takesUnclaimed: Bool = false, keys: Set<String>? = nil,
         excluding: Set<String> = [], mode: Mode = .apply, header: [NSView] = []) {
        self.context = context
        self.mode = mode
        self.sectionOrder = sections
        self.header = header
        self.wanted = { field, claimed in
            guard !excluding.contains(field.key), keys?.contains(field.key) ?? true else { return false }
            return sections.contains(field.section) || (takesUnclaimed && !claimed)
        }
        super.init()
        build()
    }

    var isDirty: Bool { rows.contains { $0.isDirty } }

    // MARK: - Layout

    private func build() {
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 14
        stack.edgeInsets = NSEdgeInsets(top: 2, left: 0, bottom: 12, right: 14)
        advancedStack.orientation = .vertical
        advancedStack.alignment = .leading
        advancedStack.spacing = 14
        advancedToggle.setButtonType(.pushOnPushOff)
        advancedToggle.bezelStyle = .disclosure
        advancedToggle.title = ""
        advancedToggle.target = self
        advancedToggle.action = #selector(toggleAdvanced)
        advancedToggle.setAccessibilityLabel(L("Advanced"))

        stateLabel.textColor = .secondaryLabelColor
        applyButton.keyEquivalent = "\r"
        let bar = UI.row([stateLabel, UI.spacer(), revertButton, applyButton], spacing: 8)

        let column: NSStackView
        if mode == .immediate {
            // a couple of switches: no scrolling, no buttons
            column = UI.column([stack, statusBar], spacing: 8)
            stack.edgeInsets = NSEdgeInsetsZero
        } else {
            let scroll = UI.scrolling(stack)
            self.scroll = scroll
            column = UI.column([scroll, statusBar, UI.separator(), bar], spacing: 10)
            scroll.setContentHuggingPriority(.init(1), for: .vertical)
        }
        UI.fill(view, with: column)
        UI.fillWidth(column)
        refreshButtons()
    }

    private func rebuild(fields: [ConfigField]) {
        rows = fields.map(FieldRow.make)
        rows.forEach { row in row.onChange = { [weak self, weak row] in self?.changed(row) } }
        stack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        advancedStack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        header.forEach { stack.addArrangedSubview($0) }

        var order = sectionOrder
        for field in fields where !order.contains(field.section) { order.append(field.section) }
        let titled = Set(fields.map(\.section)).count > 1
        func fill(_ target: NSStackView, advanced: Bool) {
            for section in order {
                let group = rows.filter { $0.field.section == section && $0.field.advanced == advanced }
                guard !group.isEmpty else { continue }
                if titled {
                    let title = UI.header(Localization.agentText("section.\(section)", section))
                    target.addArrangedSubview(title)
                    if let previous = target.arrangedSubviews.dropLast().last { target.setCustomSpacing(22, after: previous) }
                }
                group.forEach { target.addArrangedSubview($0) }
            }
        }
        fill(stack, advanced: false)
        if rows.contains(where: { $0.field.advanced }) {
            fill(advancedStack, advanced: true)
            let title = UI.header(L("Advanced"))
            let toggle = UI.row([advancedToggle, title], spacing: 4)
            if let previous = stack.arrangedSubviews.last { stack.setCustomSpacing(22, after: previous) }
            stack.addArrangedSubview(toggle)
            stack.addArrangedSubview(advancedStack)
            setAdvanced(shown: context.uiFlag("advanced"))
        }
        UI.fillWidth(stack, header + rows.filter { !$0.field.advanced } + [advancedStack].filter { $0.superview != nil })
        UI.fillWidth(advancedStack, rows.filter { $0.field.advanced })
    }

    private func setAdvanced(shown: Bool) {
        advancedToggle.state = shown ? .on : .off
        advancedStack.isHidden = !shown
    }

    @objc private func toggleAdvanced() { setAdvanced(shown: advancedToggle.state == .on) }

    // MARK: - Loading

    /// Reads the configuration. A form with unsaved edits is left alone.
    func load() {
        guard !busy, !isDirty else { return }
        busy = true
        context.api.call("config") { [weak self] result in
            guard let self else { return }
            self.busy = false
            switch result {
            case .failure(let failure):
                self.statusBar.show(failure.message, style: .error)
                self.statusBarShowsLoadError = true
            case .success(let answer):
                if self.statusBarShowsLoadError { self.statusBar.hide() }
                self.statusBarShowsLoadError = false
                let all = answer.objects("fields").map(ConfigField.init(json:))
                let fields = all.filter { self.wanted($0, Self.claimedSections.contains($0.section)) }
                let signature = fields.map { "\($0.key):\($0.type):\($0.advanced):\($0.section)" }.joined(separator: "|")
                if signature != self.signature {
                    self.signature = signature
                    self.rebuild(fields: fields)
                }
                self.show(config: answer.object("config"))
                if let problem = answer.optionalString("config_error"), !problem.isEmpty {
                    self.statusBar.show(L("The configuration file is not valid: %1$@", problem), style: .warning)
                    self.statusBarShowsLoadError = true
                    return
                }
                self.runLaunchStates()
            }
        }
    }

    private var statusBarShowsLoadError = false

    private func show(config: JSONObject) {
        for row in rows { row.load(config.value(atDottedKey: row.field.key) ?? config[row.field.key].flatMap { $0 is NSNull ? nil : $0 }) }
        refreshButtons()
        onConfig?(config)
    }

    // MARK: - Changes

    private func changed(_ row: FieldRow?) {
        refreshButtons()
        if mode == .immediate { apply() }
    }

    private func refreshButtons() {
        let dirty = isDirty
        applyButton.isEnabled = dirty && !busy
        revertButton.isEnabled = dirty && !busy
        let count = rows.filter { $0.isDirty }.count
        stateLabel.stringValue = count == 0 ? "" : (count == 1 ? L("1 unsaved change") : L("%1$ld unsaved changes", count))
    }

    @objc private func revert() {
        view.window?.makeFirstResponder(nil)
        rows.forEach { $0.load($0.loaded) }
        statusBar.hide()
        refreshButtons()
    }

    @objc func apply() {
        view.window?.makeFirstResponder(nil)
        var changes: JSONObject = [:]
        for row in rows {
            switch row.change {
            case .none: continue
            case .set(let value): changes[row.field.key] = value
            case .reset: changes[row.field.key] = NSNull()
            case .invalid(let message):
                row.setError(message)
                reveal(row)
                statusBar.show("\(row.field.label): \(message)", style: .error)
                return
            }
        }
        guard !changes.isEmpty, !busy else { return }
        busy = true
        refreshButtons()
        context.api.call("config-set", input: ["changes": changes]) { [weak self] result in
            guard let self else { return }
            self.busy = false
            switch result {
            case .failure(let failure):
                if let row = self.rows.first(where: { $0.field.key == failure.field }) {
                    row.setError(failure.message)
                    self.reveal(row)
                    self.statusBar.show(L("Not saved. %1$@: %2$@", row.field.label, failure.message), style: .error)
                } else {
                    self.statusBar.show(L("Not saved. %1$@", failure.message), style: .error)
                }
                if self.mode == .immediate { self.rows.forEach { $0.load($0.loaded) } }
                self.refreshButtons()
            case .success(let answer):
                self.show(config: answer.object("config"))
                let count = (answer["changed"] as? [Any])?.count ?? changes.count
                if answer.bool("restart_needed") {
                    let saved: String
                    if count == 0 {
                        saved = L("Nothing to change. The agent uses it after a restart.")
                    } else if count == 1 {
                        saved = L("Saved 1 change. The agent uses it after a restart.")
                    } else {
                        saved = L("Saved %1$ld changes. The agent uses it after a restart.", count)
                    }
                    self.statusBar.show(saved, style: .info,
                                        button: L("Restart Agent Now")) { [weak self] in self?.restart() }
                } else {
                    let saved = count == 0 ? L("Nothing to change.") : (count == 1 ? L("Saved 1 change.") : L("Saved %1$ld changes.", count))
                    self.statusBar.show(saved, style: .success)
                }
            }
        }
    }

    private func restart() {
        statusBar.setButtonEnabled(false)
        AgentRestart.run(api: context.api, window: view.window) { [weak self] ok, message in
            self?.statusBar.show(message, style: ok ? .success : .warning,
                                 button: ok ? nil : L("Restart Agent Now")) { [weak self] in self?.restart() }
        }
    }

    /// Opens "Advanced" if the row lives there and scrolls to it.
    private func reveal(_ row: FieldRow) {
        if row.field.advanced { setAdvanced(shown: true) }
        view.layoutSubtreeIfNeeded()
        row.scrollToVisible(row.bounds.insetBy(dx: 0, dy: -20))
    }

    /// `--ui-state validation`: enters an impossible value and applies it, to show how an error looks.
    private var launchStatesDone = false

    private func runLaunchStates() {
        guard !launchStatesDone else { return }
        launchStatesDone = true
        // The states that press Apply never run against the real configuration by accident.
        let mayWrite = context.configuration.scriptedWrites
        if context.uiFlag("validation"), mayWrite, let row = rows.first(where: { $0.field.type == "int" }) {
            row.enter(12)
            apply()
        }
        if context.uiFlag("bottom") {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
                guard let self, let document = self.scroll?.documentView else { return }
                document.scroll(NSPoint(x: 0, y: document.bounds.maxY))
            }
        }
        if context.uiFlag("edited"), let row = rows.first(where: { $0.field.type == "enum" }), let last = row.field.choices.last {
            row.enter(last)
            if context.uiFlag("apply"), mayWrite { apply() }
        }
    }
}

/// A section that is one generated form: Model, Schedule & Limits.
@MainActor
class ConfigSection: SectionController {
    private let sections: [String]
    private let takesUnclaimed: Bool
    private(set) lazy var form = ConfigForm(context: context, sections: sections, takesUnclaimed: takesUnclaimed,
                                            header: headerViews())

    init(context: AppContext, sections: [String], takesUnclaimed: Bool = false) {
        self.sections = sections
        self.takesUnclaimed = takesUnclaimed
        super.init(context: context)
    }

    /// Views a subclass wants above the generated rows.
    func headerViews() -> [NSView] { [] }

    override func makeContent() -> NSView { form.view }

    override func refresh() { form.load() }
}
