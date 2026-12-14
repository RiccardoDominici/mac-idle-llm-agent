import AppKit

/// Step 5: everything that will be sent, each line with a way back to its page, and the agent's
/// refusal when Add Task fails.
@MainActor
final class NewTaskReviewStep: NSObject, NewTaskStepView {
    let view: NSView
    private let context: NewTaskStepContext
    private let errorBar = MessageBar()
    private let grid = NSGridView()
    private var values: [NewTaskStep: NSTextField] = [:]
    private var rows: [NewTaskStep: NSGridRow] = [:]
    private let kind = UI.text()
    private let outcome = UI.text(secondary: true)
    private let priority = UI.text()

    /// Longer instructions are cut here, and the line says so: the whole text is one Edit away.
    private static let instructionLines = 8

    var firstResponder: NSView? { nil }

    init(context: NewTaskStepContext) {
        self.context = context
        let stack = UI.column([errorBar, grid, UI.spacer()], spacing: 14)
        view = stack
        super.init()
        UI.fillWidth(stack)

        add(NewTaskText.rowType, kind, edit: .type)
        add(NewTaskText.rowFolder, value(for: .folder), edit: .folder)
        add(NewTaskText.rowInstructions, value(for: .instructions, lines: Self.instructionLines + 2), edit: .instructions)
        add(NewTaskText.rowTitle, value(for: .details), edit: .details)
        add(NewTaskText.rowPriority, priority, edit: .details, keep: false)
        add(NewTaskText.rowOutcome, outcome, edit: nil)
        grid.column(at: 0).xPlacement = .trailing
        grid.column(at: 2).xPlacement = .trailing
        grid.rowAlignment = .firstBaseline
        grid.rowSpacing = 12
        grid.columnSpacing = 12
    }

    private func value(for step: NewTaskStep, lines: Int = 2) -> NSTextField {
        let label = UI.text()
        label.maximumNumberOfLines = lines
        label.lineBreakMode = .byTruncatingTail
        label.cell?.wraps = true
        label.cell?.truncatesLastVisibleLine = true
        values[step] = label
        return label
    }

    private func add(_ caption: String, _ value: NSTextField, edit step: NewTaskStep?, keep: Bool = true) {
        let name = UI.label(caption)
        name.textColor = .secondaryLabelColor
        name.setContentHuggingPriority(.required, for: .horizontal)
        name.setContentCompressionResistancePriority(.required, for: .horizontal)
        value.setContentHuggingPriority(.init(1), for: .horizontal)
        var button: NSView = NSGridCell.emptyContentView
        if let step {
            let edit = NSButton(title: NewTaskText.edit, target: self, action: #selector(editStep(_:)))
            edit.controlSize = .small
            edit.bezelStyle = .rounded
            edit.tag = step.rawValue
            edit.setAccessibilityLabel(NewTaskText.editRow(caption))
            edit.setContentHuggingPriority(.required, for: .horizontal)
            button = edit
        }
        let row = grid.addRow(with: [name, value, button])
        if let step, keep { rows[step] = row }
    }

    func load() {
        let draft = context.draft
        guard let type = draft.type else { return }
        kind.stringValue = type.labelText
        rows[.folder]?.isHidden = type.folder == TaskTypeInfo.FolderMode.none
        switch type.folder {
        case .none: values[.folder]?.stringValue = ""
        case .optional: values[.folder]?.stringValue = draft.usesFolder ? NewTaskText.copyOf(draft.folderToSend) : NewTaskText.emptyWorkspace
        case .required: values[.folder]?.stringValue = draft.folderToSend
        }
        let instructions = draft.instructions.trimmingCharacters(in: .whitespacesAndNewlines)
        let lines = instructions.components(separatedBy: .newlines)
        let shown = lines.count <= Self.instructionLines ? instructions
            : (lines.prefix(Self.instructionLines - 1) + [NewTaskText.moreLines(lines.count - Self.instructionLines + 1)]).joined(separator: "\n")
        values[.instructions]?.stringValue = instructions.isEmpty ? NewTaskText.noInstructions : shown
        values[.instructions]?.textColor = instructions.isEmpty ? .secondaryLabelColor : .labelColor
        values[.instructions]?.toolTip = instructions
        values[.details]?.stringValue = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
        priority.stringValue = NewTaskText.priorityName(draft.priority) + " – " + NewTaskText.priorityNote(draft.priority)
        outcome.stringValue = NewTaskText.outcome(type)

        if let failure = context.submitError {
            // the agent names the input at fault: offer the way to its page
            let target: NewTaskStep? = ["folder": .folder, "instructions": .instructions, "title": .details, "type": .type][failure.field ?? ""]
            let reachable = target.flatMap { NewTaskValidation.steps(for: type).contains($0) ? $0 : nil }
            errorBar.show(failure.message, style: .error, button: reachable.map(NewTaskText.goTo)) { [context] in
                if let reachable { context.jump(reachable) }
            }
        } else {
            errorBar.hide()
        }
    }

    @objc private func editStep(_ sender: NSButton) {
        if let step = NewTaskStep(rawValue: sender.tag) { context.jump(step) }
    }
}
