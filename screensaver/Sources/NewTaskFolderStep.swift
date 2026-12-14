import AppKit

/// Step 2: the folder. Required for most kinds: a path that exists (typed, chosen or dropped), in a
/// git repository when the kind works on a branch. Optional for "generic": then the user says outright
/// whether the task starts from an empty folder or from a copy of a project.
@MainActor
final class NewTaskFolderStep: NSObject, NewTaskStepView, NSTextFieldDelegate {
    let view: NSView
    private let context: NewTaskStepContext
    private let emptyRadio = NSButton(radioButtonWithTitle: NewTaskText.startEmpty, target: nil, action: nil)
    private let copyRadio = NSButton(radioButtonWithTitle: NewTaskText.startCopy, target: nil, action: nil)
    private let emptyNote = UI.text(NewTaskText.startEmptyNote, secondary: true, small: true)
    private let copyNote = UI.text(NewTaskText.startCopyNote, secondary: true, small: true)
    private let field = NSTextField()
    private let chooseButton = NSButton(title: NewTaskText.choose, target: nil, action: nil)
    private let statusIcon = UI.symbol("checkmark.circle.fill")
    private let statusText = UI.text(small: true)
    private let dropZone = FolderDropZone()
    private let choice: NSStackView
    private let picker: NSStackView

    var firstResponder: NSView? { picker.isHidden ? nil : field }

    init(context: NewTaskStepContext) {
        self.context = context
        choice = UI.column([emptyRadio, Self.indented(emptyNote), copyRadio, Self.indented(copyNote)], spacing: 4)
        choice.setCustomSpacing(14, after: choice.arrangedSubviews[1])
        let pathRow = UI.row([field, chooseButton], spacing: 8)
        let statusRow = UI.row([statusIcon, statusText], spacing: 6, alignment: .firstBaseline)
        picker = UI.column([pathRow, statusRow, dropZone], spacing: 8)
        picker.setCustomSpacing(14, after: statusRow)
        let stack = UI.column([choice, picker, UI.spacer()], spacing: 18)
        view = stack
        super.init()
        UI.fillWidth(stack)
        UI.fillWidth(choice)
        UI.fillWidth(picker)
        chooseButton.setContentHuggingPriority(.required, for: .horizontal)
        field.placeholderString = NewTaskText.folderPlaceholder
        field.delegate = self
        field.setAccessibilityLabel(NewTaskText.rowFolder)
        for radio in [emptyRadio, copyRadio] {
            radio.target = self
            radio.action = #selector(startChanged(_:))
        }
        chooseButton.target = self
        chooseButton.action = #selector(chooseFolder)
        dropZone.onDrop = { [weak self] path in self?.take(path) }
    }

    private static func indented(_ view: NSView) -> NSView {
        let row = UI.row([view])
        row.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)
        return row
    }

    func load() {
        let draft = context.draft
        guard let type = draft.type else { return }
        let optional = type.folder == .optional
        choice.isHidden = !optional
        emptyRadio.state = draft.start == .empty ? .on : .off
        copyRadio.state = draft.start == .copy ? .on : .off
        picker.isHidden = optional && draft.start != .copy
        dropZone.text = type.folderFile ? NewTaskText.dropFolderOrFile : NewTaskText.dropFolder
        if field.stringValue != draft.folder, field.currentEditor() == nil { field.stringValue = draft.folder }
        showStatus()
    }

    /// Under the path: found (green) or what is wrong with it (red). Nothing while it is empty.
    private func showStatus() {
        guard let type = context.draft.type else { return }
        let path = context.draft.folder.trimmingCharacters(in: .whitespacesAndNewlines)
        let problem = NewTaskValidation.folderProblem(path: path, type: type, probe: context.probe)
        statusIcon.isHidden = path.isEmpty
        statusText.isHidden = path.isEmpty
        guard !path.isEmpty else { return }
        let ok = problem == nil
        statusIcon.image = NSImage(systemSymbolName: ok ? "checkmark.circle.fill" : "xmark.octagon.fill", accessibilityDescription: nil)
        statusIcon.contentTintColor = ok ? .systemGreen : .systemRed
        statusText.stringValue = problem ?? NewTaskText.folderFound(type, isFile: context.probe.kind(path) == .file)
        statusText.textColor = ok ? .secondaryLabelColor : .labelColor
    }

    func controlTextDidChange(_ notification: Notification) {
        context.draft.folder = field.stringValue
        showStatus()
        context.changed()
    }

    /// A path from the open panel or a drop. Where the folder is optional, giving one is choosing "a copy".
    private func take(_ path: String) {
        context.draft.folder = path
        if context.draft.type?.folder == .optional { context.draft.start = .copy }
        field.stringValue = path
        load()
        context.changed()
    }

    @objc private func startChanged(_ sender: NSButton) {
        context.draft.start = sender === copyRadio ? .copy : .empty
        load()
        context.changed()
        if sender === copyRadio { view.window?.makeFirstResponder(field) }
    }

    @objc private func chooseFolder() {
        guard let window = view.window else { return }
        PathChooser.begin(on: window, start: field.stringValue) { [weak self] paths in
            if let path = paths.first { self?.take(path) }
        }
    }
}
