import AppKit

/// Read-only, greyed list of the apps the agent never pauses on its own: the built-in ones
/// and those named in its configuration (status.json → freeze.builtin_never / config_never).
@MainActor
final class ProtectedAppsList: NSObject, NSTableViewDataSource, NSTableViewDelegate {
    let view: NSScrollView
    private let table: AppTableView
    private var rows: [(name: String, origin: String)] = []

    private static let rowHeight: CGFloat = 22
    /// Six rows and a half: the cut row tells there is more to scroll.
    static let height = rowHeight * 6.5 + 2

    override init() {
        (view, table) = AppTable.make(rowHeight: Self.rowHeight)
        super.init()
        table.selectionHighlightStyle = .none
        table.allowsEmptySelection = true
        table.refusesFirstResponder = true
        table.dataSource = self
        table.delegate = self
    }

    func show(_ freeze: FreezeStatus) {
        var seen = Set<String>()
        var list: [(name: String, origin: String)] = []
        // The agent's order is kept: its built-in entries are groups ("Terminal emulators and shells").
        for (names, origin) in [(freeze.configNever, Strings.fromConfiguration), (freeze.builtinNever, Strings.builtIn)] {
            for name in names where seen.insert(name.lowercased()).inserted {
                list.append((name, origin))
            }
        }
        rows = list
        table.reloadData()
    }

    func flashScrollers() { view.flashScrollers() }

    func numberOfRows(in tableView: NSTableView) -> Int { rows.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("protected")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) as? AppCellView ?? AppCellView(style: .plain)
        cell.identifier = id
        cell.show(title: rows[row].name, detail: rows[row].origin, dimmed: true)
        cell.toolTip = rows[row].name   // long group names are cut in the middle
        return cell
    }

    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { false }
}
