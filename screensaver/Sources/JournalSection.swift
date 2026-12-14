import AppKit

/// Journal: the agent's last events, newest first.
@MainActor
final class JournalSection: SectionController, NSTableViewDataSource, NSTableViewDelegate {
    private static let limit = 200
    private var events: [JSONObject] = []
    private var loading = false
    private let scroll: NSScrollView
    private let table: AppTableView
    private let (detailScroll, detail) = UI.textPane(monospaced: true)
    private var placeholder: NSTextField?

    override var refreshIntervalS: TimeInterval? { 5 }

    override init(context: AppContext) {
        (scroll, table) = UI.table(columns: [("time", L("Time"), 130), ("event", L("Event"), 130), ("details", L("Details"), 360)],
                                   flexible: "details", rowHeight: 22)
        super.init(context: context)
    }

    override func makeContent() -> NSView {
        table.dataSource = self
        table.delegate = self
        table.setAccessibilityLabel(L("Events"))
        let holder = NSView()
        UI.fill(holder, with: scroll)
        placeholder = AppTable.placeholder(over: scroll, in: holder)
        placeholder?.stringValue = L("No events.")
        let stack = UI.column([holder, detailScroll], spacing: 10)
        UI.fillWidth(stack)
        holder.setContentHuggingPriority(.init(1), for: .vertical)
        detailScroll.heightAnchor.constraint(equalToConstant: 120).isActive = true
        detail.string = L("Select an event to see all of it.")
        return stack
    }

    override func refresh() {
        guard !loading else { return }
        loading = true
        context.api.call("journal", ["--limit", "\(Self.limit)"]) { [weak self] result in
            guard let self else { return }
            self.loading = false
            guard let answer = self.unwrap(result) else { return }
            // the command lists oldest first; the newest event is the interesting one
            let events = Array(answer.objects("events").reversed())
            guard !Self.same(events, self.events) else { return }
            let selected = self.table.selectedRow >= 0 ? self.events[self.table.selectedRow] : nil
            self.events = events
            self.table.reloadData()
            if let selected, let row = events.firstIndex(where: { ($0 as NSDictionary).isEqual(to: selected) }) {
                self.table.selectRowIndexes([row], byExtendingSelection: false)
            }
            self.placeholder?.isHidden = !events.isEmpty
        }
    }

    private static func same(_ a: [JSONObject], _ b: [JSONObject]) -> Bool { (a as NSArray).isEqual(to: b) }

    private static func details(_ event: JSONObject) -> String {
        event.keys.sorted().filter { $0 != "time" && $0 != "event" }
            .map { "\($0): \(JSONValue.text(event[$0]))" }.joined(separator: "  ·  ")
    }

    func numberOfRows(in tableView: NSTableView) -> Int { events.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let event = events[row]
        switch tableColumn?.identifier.rawValue {
        case "time": return UI.cell(in: tableView, id: "time", text: JSONValue.shortDate(event["time"]), secondary: true)
        case "event": return UI.cell(in: tableView, id: "event", text: event.string("event"))
        default: return UI.cell(in: tableView, id: "details", text: Self.details(event), secondary: true)
        }
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        let row = table.selectedRow
        guard events.indices.contains(row), let data = JSONValue.data(events[row], pretty: true) else { return }
        detail.string = String(decoding: data, as: UTF8.self)
    }
}
