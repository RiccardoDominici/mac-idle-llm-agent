import AppKit

/// Step 4: the title (suggested, editable, required) and the priority, each with what it means.
@MainActor
final class NewTaskDetailsStep: NSObject, NewTaskStepView, NSTextFieldDelegate {
    let view: NSView
    private let context: NewTaskStepContext
    private let field = NSTextField()
    private let note = UI.text(NewTaskText.titleNote, secondary: true, small: true)
    private var radios: [(priority: NewTaskDraft.Priority, button: NSButton)] = []

    var firstResponder: NSView? { field }

    init(context: NewTaskStepContext) {
        self.context = context
        var rows: [NSView] = [UI.header(NewTaskText.titleLabel), field, note, UI.header(NewTaskText.priorityLabel)]
        for priority in NewTaskDraft.Priority.allCases {
            let button = NSButton(radioButtonWithTitle: NewTaskText.priorityName(priority), target: nil, action: nil)
            let explanation = UI.label(NewTaskText.priorityNote(priority))
            explanation.textColor = .secondaryLabelColor
            button.widthAnchor.constraint(equalToConstant: 84).isActive = true
            rows.append(UI.row([button, explanation], spacing: 8, alignment: .firstBaseline))
            radios.append((priority, button))
        }
        rows.append(UI.spacer())
        let stack = UI.column(rows, spacing: 8)
        stack.setCustomSpacing(4, after: field)
        stack.setCustomSpacing(26, after: note)
        view = stack
        super.init()
        UI.fillWidth(stack)
        field.placeholderString = NewTaskText.titlePlaceholder
        field.delegate = self
        field.setAccessibilityLabel(NewTaskText.titleLabel)
        for (_, button) in radios {
            button.target = self
            button.action = #selector(priorityChanged(_:))
        }
    }

    func load() {
        let draft = context.draft
        if field.stringValue != draft.title, field.currentEditor() == nil { field.stringValue = draft.title }
        note.isHidden = draft.titleEdited || draft.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        for (priority, button) in radios { button.state = priority == draft.priority ? .on : .off }
    }

    /// A title the user wrote is kept as it is; an emptied field goes back to following the suggestion.
    func controlTextDidChange(_ notification: Notification) {
        context.draft.title = field.stringValue
        context.draft.titleEdited = !field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        note.isHidden = true     // typed or emptied: it is no longer the suggestion
        context.changed()
    }

    @objc private func priorityChanged(_ sender: NSButton) {
        guard let chosen = radios.first(where: { $0.button === sender }) else { return }
        context.draft.priority = chosen.priority
        load()
        context.changed()
    }
}
