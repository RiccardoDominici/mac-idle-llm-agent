import AppKit

/// The lower half of the Queue: everything about the selected task, and what can be done with it.
@MainActor
final class TaskDetailView: NSView {
    private let api: ApiClient
    /// Reports the outcome of an action (cancel, accept, reject) to the section, which refreshes.
    private let onAction: (String, MessageBar.Style) -> Void

    private var task: TaskItem?
    private var shownStamp = ""
    private var resultFile: URL?
    private var resultLink: URL?

    private let empty = UI.label(L("Select a task to see its details."))
    private let content = NSStackView()
    private let title = UI.label()
    private let badge = Badge()
    private let meta = UI.text(secondary: true, small: true)
    private let instructions = UI.text()
    private let outcome = UI.text()
    private let outcomeHeader = TaskDetailView.caption(L("Outcome"))
    private let resultHeader = TaskDetailView.caption(L("Result"))
    private let (resultScroll, resultText) = UI.textPane(monospaced: true)
    private lazy var openResult = UI.button(L("Open Result File"), self, #selector(openResultFile))
    private lazy var reveal = UI.button(L("Reveal in Finder"), self, #selector(revealResult))
    private lazy var openNotion = UI.button(L("Open in Notion"), self, #selector(openInNotion))
    private lazy var cancelButton = UI.button(L("Cancel Task"), self, #selector(cancelTask))
    private lazy var rejectButton = UI.button(L("Reject…"), self, #selector(reject))
    private lazy var acceptButton = UI.button(L("Accept…"), self, #selector(accept))

    init(api: ApiClient, onAction: @escaping (String, MessageBar.Style) -> Void) {
        self.api = api
        self.onAction = onAction
        super.init(frame: .zero)

        title.font = .systemFont(ofSize: 15, weight: .semibold)
        let heading = UI.row([title, badge, UI.spacer()], spacing: 8)
        instructions.isSelectable = true
        outcome.isSelectable = true
        instructions.maximumNumberOfLines = 4
        outcome.maximumNumberOfLines = 4
        let buttons = UI.row([openResult, reveal, openNotion, UI.spacer(), cancelButton, rejectButton, acceptButton], spacing: 8)

        content.orientation = .vertical
        content.alignment = .leading
        content.spacing = 4
        for view in [heading, meta, Self.caption(L("Instructions")), instructions, outcomeHeader, outcome,
                     resultHeader, resultScroll, buttons] as [NSView] {
            content.addArrangedSubview(view)
        }
        content.setCustomSpacing(2, after: heading)
        content.setCustomSpacing(10, after: meta)
        content.setCustomSpacing(10, after: instructions)
        content.setCustomSpacing(10, after: outcome)
        content.setCustomSpacing(10, after: resultScroll)
        UI.fill(self, with: content, insets: NSEdgeInsets(top: 10, left: 0, bottom: 0, right: 0))
        UI.fillWidth(content)
        resultScroll.setContentHuggingPriority(.init(1), for: .vertical)
        resultScroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 60).isActive = true

        empty.textColor = .secondaryLabelColor
        empty.translatesAutoresizingMaskIntoConstraints = false
        addSubview(empty)
        NSLayoutConstraint.activate([
            empty.centerXAnchor.constraint(equalTo: centerXAnchor),
            empty.centerYAnchor.constraint(equalTo: centerYAnchor),
        ])
        show(nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    private static func caption(_ text: String) -> NSTextField {
        let label = UI.label(text)
        label.font = .systemFont(ofSize: NSFont.smallSystemFontSize, weight: .semibold)
        label.textColor = .secondaryLabelColor
        return label
    }

    /// Shows a task from the list at once, then asks for its result text. Called on every refresh:
    /// the details are fetched again only when the task changed.
    func show(_ task: TaskItem?) {
        let previous = self.task
        self.task = task
        content.isHidden = task == nil
        empty.isHidden = task != nil
        guard let task else { shownStamp = ""; return }

        title.stringValue = task.title
        title.toolTip = task.title
        badge.show(task.stateText, color: TaskItem.color(state: task.state))
        var parts = [task.type, L("Priority: %1$@", task.priorityText)]
        if let attempts = task.json.int("attempts"), attempts > 0 { parts.append(attempts == 1 ? L("1 attempt") : L("%1$ld attempts", attempts)) }
        if let minutes = task.json.int("duration_min"), minutes > 0 { parts.append(L("%1$ld min", minutes)) }
        parts.append(L("created %1$@", JSONValue.shortDate(task.json["created"])))
        if task.json.bool("proactive") { parts.append(L("proposed by the agent")) }
        else if !task.json.string("requested_by").isEmpty { parts.append(L("requested by %1$@", task.json.string("requested_by"))) }
        if !task.json.string("folder").isEmpty { parts.append(L("folder %1$@", task.json.string("folder"))) }
        parts.append(L("id %1$@", task.id))
        meta.stringValue = parts.joined(separator: " · ")
        let instructionsText = task.json.string("instructions")
        instructions.stringValue = instructionsText.isEmpty ? "—" : instructionsText
        instructions.toolTip = instructionsText
        let outcomeText = task.json.string("outcome")
        outcome.stringValue = outcomeText
        outcome.toolTip = outcomeText
        outcome.isHidden = outcomeText.isEmpty
        outcomeHeader.isHidden = outcomeText.isEmpty

        openNotion.isHidden = task.notionURL == nil
        cancelButton.isHidden = !task.isQueued
        acceptButton.isHidden = !task.needsReview
        rejectButton.isHidden = !task.needsReview

        let stamp = "\(task.id)|\(task.state)|\(task.modified)|\(task.json.string("result"))"
        if previous?.id != task.id { showResult(text: nil, of: task) }
        guard stamp != shownStamp else { return }
        shownStamp = stamp
        api.call("task", [task.id]) { [weak self] result in
            guard let self, self.task?.id == task.id, case .success(let answer) = result else { return }
            self.showResult(text: answer.optionalString("result_text"), of: task, log: answer.strings("log_tail"))
        }
    }

    /// The result is a file (previewed, can be opened), a link, or a short text.
    private func showResult(text: String?, of task: TaskItem, log: [String] = []) {
        let result = task.json.string("result")
        let path = (result as NSString).expandingTildeInPath
        resultFile = !result.isEmpty && path.hasPrefix("/") && FileManager.default.fileExists(atPath: path) ? URL(fileURLWithPath: path) : nil
        resultLink = result.hasPrefix("http://") || result.hasPrefix("https://") ? URL(string: result) : nil
        openResult.isHidden = resultFile == nil && resultLink == nil
        openResult.title = resultLink != nil ? L("Open Result") : L("Open Result File")
        reveal.isHidden = resultFile == nil

        var body = text ?? ""
        if body.isEmpty, resultFile == nil { body = result }
        var header = text != nil && !result.isEmpty ? L("Result — %1$@", result) : L("Result")
        if body.isEmpty, !log.isEmpty {
            header = L("Last journal lines")
            body = log.joined(separator: "\n")
        }
        resultHeader.stringValue = header
        resultHeader.isHidden = body.isEmpty
        resultScroll.isHidden = body.isEmpty
        resultText.string = body
        resultText.scroll(.zero)
    }

    // MARK: - Actions

    @objc private func openResultFile() {
        if let url = resultFile ?? resultLink { NSWorkspace.shared.open(url) }
    }

    @objc private func revealResult() {
        if let resultFile { NSWorkspace.shared.activateFileViewerSelecting([resultFile]) }
    }

    @objc private func openInNotion() {
        if let url = task?.notionURL { NSWorkspace.shared.open(url) }
    }

    @objc private func cancelTask() {
        guard let task else { return }
        UI.confirm(on: window, title: L("Cancel “%1$@”?", task.title), text: L("The task leaves the queue and will not run."),
                   button: L("Cancel Task"), destructive: true) { [weak self] in
            self?.api.call("cancel", [task.id]) { [weak self] result in
                switch result {
                case .success: self?.onAction(L("Task cancelled."), .success)
                case .failure(let failure): self?.onAction(failure.message, .error)
                }
            }
        }
    }

    @objc private func accept() { review(verdict: "accept") }

    @objc private func reject() { review(verdict: "reject") }

    /// Accept or reject, with an optional note for the agent.
    private func review(verdict: String) {
        guard let task, let window else { return }
        let accepting = verdict == "accept"
        let alert = NSAlert()
        alert.messageText = accepting ? L("Accept “%1$@”?", task.title) : L("Reject “%1$@”?", task.title)
        alert.informativeText = accepting
            ? L("The result is marked as accepted. You can add a note.")
            : L("The result is refused. A note tells the agent what was wrong.")
        let note = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        note.placeholderString = L("Note (optional)")
        alert.accessoryView = note
        alert.addButton(withTitle: accepting ? L("Accept") : L("Reject"))
        alert.addButton(withTitle: Strings.cancel)
        alert.window.initialFirstResponder = note
        alert.beginSheetModal(for: window) { [weak self] response in
            guard response == .alertFirstButtonReturn else { return }
            self?.api.call("review", [task.id], input: ["verdict": verdict, "note": note.stringValue]) { [weak self] result in
                switch result {
                case .failure(let failure): self?.onAction(failure.message, .error)
                case .success(let answer):
                    var message = accepting ? L("Accepted.") : L("Rejected.")
                    if let lessons = answer.int("lessons_created"), accepting, lessons > 0 || task.type == "self_improvement" {
                        message = lessons == 1 ? L("Accepted. 1 lesson created.") : L("Accepted. %1$ld lessons created.", lessons)
                    }
                    self?.onAction(message, .success)
                }
            }
        }
    }
}
