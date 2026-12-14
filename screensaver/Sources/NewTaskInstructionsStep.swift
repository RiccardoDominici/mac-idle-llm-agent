import AppKit

/// Step 3: the instructions. What to write and an example come from the kind of task; they are
/// required for the kinds that cannot start without them.
@MainActor
final class NewTaskInstructionsStep: NSObject, NewTaskStepView, NSTextViewDelegate {
    let view: NSView
    private let context: NewTaskStepContext
    private let scroll: NSScrollView
    private let text: PlaceholderTextView
    private let note = UI.text(secondary: true, small: true)
    private let exampleButton = NSButton(title: NewTaskText.useExample, target: nil, action: nil)

    var firstResponder: NSView? { text }

    init(context: NewTaskStepContext) {
        self.context = context
        (scroll, text) = PlaceholderTextView.scrollable()
        let footer = UI.row([note, exampleButton], spacing: 12, alignment: .firstBaseline)
        let stack = UI.column([scroll, footer], spacing: 8)
        view = stack
        super.init()
        UI.fillWidth(stack)
        scroll.setContentHuggingPriority(.init(1), for: .vertical)
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 140).isActive = true
        note.setContentHuggingPriority(.init(1), for: .horizontal)
        exampleButton.controlSize = .small
        exampleButton.bezelStyle = .rounded
        exampleButton.setContentHuggingPriority(.required, for: .horizontal)
        exampleButton.target = self
        exampleButton.action = #selector(useExample)
        text.delegate = self
        text.setAccessibilityLabel(NewTaskText.rowInstructions)
    }

    func load() {
        guard let type = context.draft.type else { return }
        text.placeholder = type.instructionsExample.isEmpty ? "" : NewTaskText.example + "\n" + type.instructionsExampleText
        text.text = context.draft.instructions
        note.stringValue = NewTaskText.instructionsNote(required: type.instructionsRequired)
        exampleButton.isHidden = type.instructionsExample.isEmpty
        exampleButton.isEnabled = context.draft.instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    func textDidChange(_ notification: Notification) {
        context.draft.instructions = text.string
        exampleButton.isEnabled = text.string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        context.changed()
    }

    /// Tab leaves the text for the buttons, as in a form; a tab character is of no use here.
    /// Esc cancels the wizard as on every other page: a text view would open word completion instead.
    func textView(_ textView: NSTextView, doCommandBy selector: Selector) -> Bool {
        switch selector {
        case #selector(NSResponder.cancelOperation(_:)): context.cancel()
        case #selector(NSResponder.insertTab(_:)): textView.window?.selectNextKeyView(nil)
        case #selector(NSResponder.insertBacktab(_:)): textView.window?.selectPreviousKeyView(nil)
        default: return false
        }
        return true
    }

    /// The example as a starting point to rewrite, offered only while nothing is written.
    @objc private func useExample() {
        guard let type = context.draft.type else { return }
        context.draft.instructions = type.instructionsExampleText
        load()
        context.changed()
        view.window?.makeFirstResponder(text)
        text.selectAll(nil)
    }
}
