import AppKit

/// A small table of editable text cells with + and − (and optionally ↑ ↓) under it: the editor behind
/// list, command and mapping fields. Rows are arrays of strings, one per column.
@MainActor
final class EditableTable: NSView, NSTableViewDataSource, NSTableViewDelegate, NSTextFieldDelegate {
    private(set) var rows: [[String]] = []
    var onChange: (() -> Void)?

    private let columnTitles: [String]
    private let table = AppTableView()
    private let scroll = NSScrollView()
    private let buttons: NSSegmentedControl
    private let extras = NSStackView()
    private let monospaced: Bool
    private var height: NSLayoutConstraint?
    private static let rowHeight: CGFloat = 22

    /// `columns`: header titles (one empty title = a plain list without header). `reorder`: show ↑ ↓.
    init(columns: [String], reorder: Bool = false, monospaced: Bool = false, label: String) {
        columnTitles = columns
        self.monospaced = monospaced
        var images = [NSImage(named: NSImage.addTemplateName)!, NSImage(named: NSImage.removeTemplateName)!]
        if reorder {
            images += ["chevron.up", "chevron.down"].compactMap { NSImage(systemSymbolName: $0, accessibilityDescription: nil) }
        }
        buttons = NSSegmentedControl(images: images, trackingMode: .momentary, target: nil, action: nil)
        super.init(frame: .zero)

        for (index, title) in columns.enumerated() {
            let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("c\(index)"))
            column.title = title
            column.width = 160
            column.resizingMask = index == columns.count - 1 ? .autoresizingMask : .userResizingMask
            table.addTableColumn(column)
        }
        if columns.count == 1 { table.headerView = nil }
        table.rowHeight = Self.rowHeight
        table.style = .fullWidth
        table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.allowsEmptySelection = true
        table.allowsMultipleSelection = true
        table.dataSource = self
        table.delegate = self
        table.onDelete = { [weak self] in self?.removeSelected() }
        table.setAccessibilityLabel(label)
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .bezelBorder

        buttons.segmentStyle = .smallSquare
        buttons.target = self
        buttons.action = #selector(buttonPressed)
        let tips = [L("Add a row"), L("Remove the selected rows"), L("Move up"), L("Move down")]
        for segment in 0..<buttons.segmentCount {
            buttons.setWidth(26, forSegment: segment)
            buttons.setToolTip(tips[segment], forSegment: segment)
        }
        extras.orientation = .horizontal
        extras.spacing = 8
        let bar = UI.row([buttons, extras, UI.spacer()], spacing: 8)
        let stack = UI.column([scroll, bar], spacing: 5)
        UI.fill(self, with: stack)
        UI.fillWidth(stack)
        height = scroll.heightAnchor.constraint(equalToConstant: 60)
        height?.isActive = true
        setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        update()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    /// A button next to + and −, e.g. "Choose…".
    func addExtraButton(_ button: NSButton) {
        button.controlSize = .small
        extras.addArrangedSubview(button)
    }

    func setRows(_ rows: [[String]]) {
        window?.makeFirstResponder(nil)
        self.rows = rows
        table.reloadData()
        update()
    }

    /// Adds rows after the selection (or at the end) and selects them.
    func insert(_ new: [[String]], edit: Bool = false) {
        guard !new.isEmpty else { return }
        window?.makeFirstResponder(nil)
        let at = table.selectedRowIndexes.last.map { $0 + 1 } ?? rows.count
        rows.insert(contentsOf: new, at: at)
        table.reloadData()
        update()
        table.selectRowIndexes(IndexSet(integersIn: at..<(at + new.count)), byExtendingSelection: false)
        table.scrollRowToVisible(at)
        if edit {
            table.editColumn(0, row: at, with: nil, select: true)
        } else {
            onChange?()
        }
    }

    private func removeSelected() {
        let selected = table.selectedRowIndexes
        guard !selected.isEmpty else { return }
        window?.makeFirstResponder(nil)
        rows = rows.enumerated().filter { !selected.contains($0.offset) }.map(\.element)
        table.reloadData()
        update()
        onChange?()
    }

    private func move(by offset: Int) {
        let row = table.selectedRow
        guard table.numberOfSelectedRows == 1, rows.indices.contains(row), rows.indices.contains(row + offset) else { return }
        window?.makeFirstResponder(nil)
        rows.swapAt(row, row + offset)
        table.reloadData()
        table.selectRowIndexes([row + offset], byExtendingSelection: false)
        onChange?()
    }

    @objc private func buttonPressed() {
        switch buttons.selectedSegment {
        case 0: insert([Array(repeating: "", count: columnTitles.count)], edit: true)
        case 1: removeSelected()
        case 2: move(by: -1)
        default: move(by: 1)
        }
    }

    /// Between two and seven rows are shown without scrolling.
    private func update() {
        let header: CGFloat = columnTitles.count > 1 ? 28 : 0
        height?.constant = CGFloat(min(max(rows.count, 2), 7)) * Self.rowHeight + header + 3
        let selection = table.selectedRowIndexes
        buttons.setEnabled(!selection.isEmpty, forSegment: 1)
        if buttons.segmentCount > 2 {
            buttons.setEnabled(selection.count == 1 && selection.first != 0, forSegment: 2)
            buttons.setEnabled(selection.count == 1 && selection.first != rows.count - 1, forSegment: 3)
        }
    }

    // MARK: - Table

    func numberOfRows(in tableView: NSTableView) -> Int { rows.count }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("editable")
        let cell: NSTableCellView
        if let reused = tableView.makeView(withIdentifier: id, owner: nil) as? NSTableCellView {
            cell = reused
        } else {
            cell = NSTableCellView()
            cell.identifier = id
            let field = NSTextField()
            field.isBordered = false
            field.drawsBackground = false
            field.isEditable = true
            field.lineBreakMode = .byTruncatingMiddle
            field.cell?.usesSingleLineMode = true
            field.delegate = self
            if monospaced { field.font = .monospacedSystemFont(ofSize: 12, weight: .regular) }
            field.translatesAutoresizingMaskIntoConstraints = false
            cell.addSubview(field)
            cell.textField = field
            NSLayoutConstraint.activate([
                field.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 4),
                field.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                field.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
            ])
        }
        let column = tableColumn.flatMap { tableView.tableColumns.firstIndex(of: $0) } ?? 0
        cell.textField?.stringValue = rows[row][column]
        cell.textField?.toolTip = rows[row][column]
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) { update() }

    // Every keystroke counts as a change, so "Apply" lights up while typing.
    func controlTextDidChange(_ notification: Notification) { store(notification) }

    func controlTextDidEndEditing(_ notification: Notification) { store(notification) }

    private func store(_ notification: Notification) {
        guard let field = notification.object as? NSTextField else { return }
        let row = table.row(for: field), column = table.column(for: field)
        guard rows.indices.contains(row), column >= 0, rows[row][column] != field.stringValue else { return }
        rows[row][column] = field.stringValue
        onChange?()
    }
}
