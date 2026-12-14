import AppKit

/// Lessons: what the agent learned from the proposals you accepted, and whether it helped.
@MainActor
final class LessonsSection: SectionController, NSTableViewDataSource, NSTableViewDelegate {
    private var lessons: [JSONObject] = []
    private let scroll: NSScrollView
    private let table: AppTableView
    private let notice = MessageBar()
    private lazy var removeButton = UI.button(L("Remove…"), self, #selector(removeSelected))
    private var placeholder: NSTextField?

    override init(context: AppContext) {
        (scroll, table) = UI.table(columns: [("type", L("Type"), 100), ("text", L("Lesson"), 300), ("created", L("Created"), 84),
                                             ("before", L("Before"), 54), ("after", L("After"), 54), ("verdict", L("Verdict"), 140)],
                                   flexible: "text", rowHeight: 40)
        super.init(context: context)
    }

    override func makeContent() -> NSView {
        let explanation = UI.text(
            L("When you accept a self-improvement task, each of its proposals becomes a lesson added to the prompts of that task type. “Before” and “After” count the tasks that passed their checks at the first attempt."),
            secondary: true)
        table.dataSource = self
        table.delegate = self
        table.onDelete = { [weak self] in self?.removeSelected() }
        table.setAccessibilityLabel(L("Lessons"))
        let holder = NSView()
        UI.fill(holder, with: scroll)
        placeholder = AppTable.placeholder(over: scroll, in: holder)
        placeholder?.stringValue = L("No lessons yet.")
        let bar = UI.row([removeButton, UI.spacer()], spacing: 8)
        let stack = UI.column([explanation, holder, notice, bar], spacing: 10)
        UI.fillWidth(stack)
        holder.setContentHuggingPriority(.init(1), for: .vertical)
        removeButton.isEnabled = false
        return stack
    }

    override func refresh() {
        context.api.call("lessons") { [weak self] result in
            guard let self, let answer = self.unwrap(result) else { return }
            let selected = self.table.selectedRow >= 0 ? self.lessons[self.table.selectedRow].string("id") : nil
            self.lessons = answer.objects("lessons")
            self.table.reloadData()
            if let row = self.lessons.firstIndex(where: { $0.string("id") == selected }) {
                self.table.selectRowIndexes([row], byExtendingSelection: false)
            }
            self.placeholder?.isHidden = !self.lessons.isEmpty
            self.removeButton.isEnabled = self.table.selectedRow >= 0
        }
    }

    @objc private func removeSelected() {
        let row = table.selectedRow
        guard lessons.indices.contains(row) else { return }
        let lesson = lessons[row]
        UI.confirm(on: view.window, title: L("Remove this lesson?"),
                   text: L("“%1$@”\n\nIt is no longer added to the prompts.", lesson.string("text")), button: L("Remove"), destructive: true) { [weak self] in
            self?.context.api.call("lessons-remove", [lesson.string("id")]) { [weak self] result in
                switch result {
                case .success: self?.notice.show(L("Lesson removed."), style: .success)
                case .failure(let failure): self?.notice.show(failure.message, style: .error)
                }
                self?.refresh()
            }
        }
    }

    private static func share(_ counts: JSONObject) -> String {
        guard let total = counts.int("total"), total > 0 else { return "—" }
        return "\(counts.int("passed") ?? 0)/\(total)"
    }

    func numberOfRows(in tableView: NSTableView) -> Int { lessons.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let lesson = lessons[row]
        let inactive = lesson["active"] != nil && !lesson.bool("active")
        switch tableColumn?.identifier.rawValue {
        case "type": return UI.cell(in: tableView, id: "type", text: lesson.string("type"), secondary: true)
        case "created": return UI.cell(in: tableView, id: "created", text: JSONValue.shortDate(lesson["created"], time: false), secondary: true)
        case "before": return UI.cell(in: tableView, id: "before", text: Self.share(lesson.object("before")), secondary: true)
        case "after": return UI.cell(in: tableView, id: "after", text: Self.share(lesson.object("after")), secondary: true)
        case "verdict":
            let verdict = inactive ? L("not in use") : lesson.string("verdict")
            return UI.cell(in: tableView, id: "verdict", text: verdict.isEmpty ? "—" : verdict, secondary: true, tooltip: verdict)
        default:
            let text = lesson.string("text")
            let cell = UI.cell(in: tableView, id: "text", text: text, secondary: inactive,
                               tooltip: lesson.string("source_task").isEmpty ? text : L("%1$@\n\nFrom task %2$@", text, lesson.string("source_task")))
            cell.textField?.maximumNumberOfLines = 2
            cell.textField?.lineBreakMode = .byWordWrapping
            cell.textField?.cell?.truncatesLastVisibleLine = true
            return cell
        }
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        removeButton.isEnabled = table.selectedRow >= 0
    }
}
