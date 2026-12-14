import AppKit

/// `list` and `command`: one text per row. Lists may hold paths or patterns, so both typing and
/// "Choose…" are offered; a command keeps its order and can be rearranged.
final class ListFieldRow: FieldRow {
    private let editor: EditableTable

    override init(field: ConfigField) {
        let isCommand = field.type == "command"
        editor = EditableTable(columns: [""], reorder: isCommand, monospaced: isCommand, label: field.label)
        super.init(field: field)
        editor.onChange = { [weak self] in self?.edited() }
        let choose = UI.button(isCommand ? L("Insert Path…") : L("Choose…"), self, #selector(choose))
        choose.toolTip = isCommand ? L("Adds the path of a file or folder as one argument")
                                   : L("Adds folders or files; patterns with * can be typed with +")
        editor.addExtraButton(choose)
        controls.alignment = .top
        install([editor], stretch: true)
    }

    override func display(_ value: Any?) {
        editor.setRows((value as? [Any] ?? []).map { [JSONValue.text($0)] })
    }

    /// Rows left empty are not part of the list.
    override func read() -> Any? {
        editor.rows.map { $0[0] }.filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    override func isSetAfterEdit() -> Bool { loaded != nil || !((read() as? [String]) ?? []).isEmpty }

    @objc private func choose() {
        guard let window else { return }
        PathChooser.begin(on: window, multiple: true) { [weak self] paths in
            self?.editor.insert(paths.map { [$0] })
        }
    }
}

/// `mapping`: a key → value table. Values are text; what parses as JSON (numbers, true/false, nested
/// objects) is stored as such.
final class MappingFieldRow: FieldRow {
    private let editor: EditableTable

    override init(field: ConfigField) {
        editor = EditableTable(columns: [L("Key"), L("Value")], label: field.label)
        super.init(field: field)
        editor.onChange = { [weak self] in self?.edited() }
        controls.alignment = .top
        install([editor], stretch: true)
    }

    override func display(_ value: Any?) {
        let object = value as? JSONObject ?? [:]
        editor.setRows(object.keys.sorted().map { [$0, JSONValue.text(object[$0])] })
    }

    override func read() -> Any? {
        var object: JSONObject = [:]
        for row in editor.rows where !row[0].trimmingCharacters(in: .whitespaces).isEmpty {
            object[row[0].trimmingCharacters(in: .whitespaces)] = JSONValue.parse(row[1])
        }
        return object
    }

    override func isSetAfterEdit() -> Bool { loaded != nil || !((read() as? JSONObject) ?? [:]).isEmpty }
}

/// `object`: a small fixed set of numeric sub-keys (the names come from `choices`, the default and
/// the configuration), each with its own field. An empty field leaves the sub-key out.
final class ObjectFieldRow: FieldRow, NSTextFieldDelegate {
    private let grid = NSGridView()
    private var inputs: [(key: String, field: NSTextField)] = []

    override init(field: ConfigField) {
        super.init(field: field)
        grid.rowSpacing = 6
        grid.columnSpacing = 8
        controls.alignment = .top
        install([grid])
        var keys = field.choices.compactMap { $0 as? String }
        keys += (field.defaultValue as? JSONObject ?? [:]).keys.sorted()
        addInputs(for: keys)
    }

    private func addInputs(for keys: [String]) {
        for key in keys where !inputs.contains(where: { $0.key == key }) {
            let label = UI.label(key)
            label.textColor = .secondaryLabelColor
            let input = NSTextField()
            input.delegate = self
            input.alignment = .right
            input.placeholderString = JSONValue.text((field.defaultValue as? JSONObject)?[key])
            input.font = .monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
            input.widthAnchor.constraint(equalToConstant: 110).isActive = true
            input.setAccessibilityLabel("\(field.label): \(key)")
            grid.addRow(with: [label, input])
            inputs.append((key, input))
        }
        if grid.numberOfColumns > 0 { grid.column(at: 0).xPlacement = .trailing }
        grid.rowAlignment = .firstBaseline
    }

    override func display(_ value: Any?) {
        let object = value as? JSONObject ?? [:]
        addInputs(for: object.keys.sorted())
        for (key, input) in inputs { input.stringValue = JSONValue.text(object[key]) }
    }

    override func read() -> Any? {
        var object: JSONObject = [:]
        for (key, input) in inputs where !input.stringValue.trimmingCharacters(in: .whitespaces).isEmpty {
            object[key] = JSONValue.parse(input.stringValue)
        }
        return object
    }

    /// All fields emptied and nothing in the file: the key stays absent.
    override func isSetAfterEdit() -> Bool {
        loaded != nil || inputs.contains { !$0.field.stringValue.isEmpty }
    }

    func controlTextDidChange(_ notification: Notification) { edited() }
}
