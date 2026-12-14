import AppKit

/// One editable key of the configuration, as `api config` describes it in `fields`.
struct ConfigField {
    var key: String
    var section: String
    var label: String
    var type: String
    var choices: [Any]
    var defaultValue: Any?
    var doc: String
    var restartNeeded: Bool
    var advanced: Bool
    var minimum: Double?
    var maximum: Double?

    init(json: JSONObject) {
        minimum = JSONValue.double(json["min"])
        maximum = JSONValue.double(json["max"])
        key = json.string("key")
        section = json.string("section")
        // label and doc are only shown: the agent's English is replaced by its translation, if there is one
        label = json.string("label").isEmpty ? json.string("key")
            : Localization.agentText("config.\(json.string("key")).label", json.string("label"))
        type = json.string("type")
        choices = json["choices"] as? [Any] ?? []
        defaultValue = json["default"].flatMap { $0 is NSNull ? nil : $0 }
        doc = Localization.agentText("config.\(json.string("key")).doc", json.string("doc"))
        restartNeeded = json.bool("restart_needed")
        advanced = json.bool("advanced")
    }
}

/// What a row would send to `api config-set`.
enum FieldChange {
    case none
    case set(Any)
    case reset              // null: the key is removed and its default applies again
    case invalid(String)    // what the user typed cannot be sent
}

/// One row of a generated form: the label on the left; on the right the control, a "Reset" button
/// while the key is set, a validation error, and the field's documentation in small grey text.
/// Subclasses provide the control for one field type (see `FieldRow.make`).
@MainActor
class FieldRow: NSView {
    static let labelWidth: CGFloat = 180

    let field: ConfigField
    var onChange: (() -> Void)?
    /// The value in the configuration file; nil when the key is absent (the default applies).
    private(set) var loaded: Any?
    /// False while the row shows the default because the key is, or would become, absent.
    var isSet = false

    let controls = NSStackView()
    private let resetButton = NSButton(title: L("Reset"), target: nil, action: nil)
    private let errorLabel = UI.text(small: true)

    init(field: ConfigField) {
        self.field = field
        super.init(frame: .zero)

        let label = UI.text(field.label)
        label.alignment = .right
        label.toolTip = field.key
        label.setContentHuggingPriority(.required, for: .horizontal)

        controls.orientation = .horizontal
        controls.alignment = .firstBaseline
        controls.spacing = 8
        resetButton.target = self
        resetButton.action = #selector(resetPressed)
        resetButton.controlSize = .small
        resetButton.bezelStyle = .accessoryBarAction
        resetButton.toolTip = L("Remove this key from the configuration: its default applies again (%1$@)", defaultDescription)
        resetButton.setContentHuggingPriority(.required, for: .horizontal)
        errorLabel.textColor = .systemRed
        errorLabel.isHidden = true

        // Almost every key needs a restart: saying so under each row would be noise. The tooltip says
        // it, and after Apply the form offers the restart.
        let doc = UI.text(field.doc, secondary: true, small: true)
        doc.isHidden = field.doc.isEmpty
        let restart = field.restartNeeded ? L("The agent reads this at start: restart it after a change.")
                                          : L("The agent picks this up without a restart.")
        toolTip = field.doc.isEmpty ? restart : field.doc + "\n\n" + restart

        let right = UI.column([controls, errorLabel, doc], spacing: 4)
        UI.fillWidth(right)
        for view in [label, right] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            addSubview(view)
        }
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: leadingAnchor),
            label.widthAnchor.constraint(equalToConstant: Self.labelWidth),
            label.topAnchor.constraint(equalTo: topAnchor, constant: labelTopOffset),
            right.leadingAnchor.constraint(equalTo: label.trailingAnchor, constant: 10),
            right.trailingAnchor.constraint(equalTo: trailingAnchor),
            right.topAnchor.constraint(equalTo: topAnchor),
            right.bottomAnchor.constraint(equalTo: bottomAnchor),
        ])
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    /// Called by subclasses once their control exists.
    func install(_ views: [NSView], stretch: Bool = false) {
        for view in views { controls.addArrangedSubview(view) }
        if !stretch { controls.addArrangedSubview(UI.spacer()) }
        controls.addArrangedSubview(resetButton)
    }

    /// Distance of the label from the top, so that it lines up with the control's text.
    var labelTopOffset: CGFloat { 3 }

    var defaultDescription: String {
        guard let value = field.defaultValue else { return L("default: worked out by the agent") }
        let text = JSONValue.text(value)
        return text.isEmpty ? L("default: empty") : L("default: %1$@", text)
    }

    // MARK: - For subclasses

    /// Puts a value in the control. `value` is nil only when there is no default either.
    func display(_ value: Any?) {}

    /// The control's value as it would be written to the configuration.
    func read() -> Any? { nil }

    /// Why the control's content cannot be sent, if so.
    var inputError: String? { nil }

    /// Whether the control's content counts as "set" after an edit. Text rows say no when emptied.
    func isSetAfterEdit() -> Bool { true }

    /// Subclasses call this on every edit by the user.
    func edited() {
        isSet = isSetAfterEdit()
        refreshState()
        onChange?()
    }

    // MARK: - For the form

    /// Shows the configuration's value, or the default when the key is absent.
    func load(_ value: Any?) {
        loaded = value
        isSet = value != nil
        display(value ?? field.defaultValue)
        refreshState()
    }

    /// As if the user had entered `value` (launch flags only).
    func enter(_ value: Any) {
        display(value)
        edited()
    }

    var change: FieldChange {
        guard isSet else { return loaded == nil ? .none : .reset }
        if let inputError { return .invalid(inputError) }
        guard let value = read() else { return .none }
        return JSONValue.equal(value, loaded) ? .none : .set(value)
    }

    var isDirty: Bool {
        if case .none = change { return false }
        return true
    }

    func setError(_ text: String?) {
        errorLabel.stringValue = text ?? ""
        errorLabel.isHidden = text == nil
    }

    private func refreshState() {
        // kept in place when it does not apply, so that all the controls end at the same edge
        resetButton.alphaValue = isSet ? 1 : 0
        resetButton.isEnabled = isSet
        setError(isSet ? inputError : nil)
    }

    @objc private func resetPressed() {
        window?.makeFirstResponder(nil)
        isSet = false
        display(field.defaultValue)
        refreshState()
        onChange?()
    }

    // MARK: - Factory

    static func make(_ field: ConfigField) -> FieldRow {
        switch field.type {
        case "bool": return BoolFieldRow(field: field)
        case "enum": return EnumFieldRow(field: field)
        case "int", "float": return NumberFieldRow(field: field)
        case "string", "path": return TextFieldRow(field: field)
        case "list", "command": return ListFieldRow(field: field)
        case "mapping": return MappingFieldRow(field: field)
        case "object": return ObjectFieldRow(field: field)
        default: return ReadOnlyFieldRow(field: field)
        }
    }
}

// MARK: - Simple types

final class BoolFieldRow: FieldRow {
    private let toggle = NSSwitch()

    override init(field: ConfigField) {
        super.init(field: field)
        toggle.target = self
        toggle.action = #selector(changed)
        toggle.controlSize = .small
        toggle.setAccessibilityLabel(field.label)
        controls.alignment = .centerY
        install([toggle])
    }

    override var labelTopOffset: CGFloat { 2 }
    override func display(_ value: Any?) { toggle.state = JSONValue.bool(value) == true ? .on : .off }
    override func read() -> Any? { toggle.state == .on }
    @objc private func changed() { edited() }
}

final class EnumFieldRow: FieldRow {
    private let popup = NSPopUpButton()
    private var options: [Any] = []

    override init(field: ConfigField) {
        super.init(field: field)
        options = field.choices
        popup.target = self
        popup.action = #selector(changed)
        popup.setAccessibilityLabel(field.label)
        rebuild()
        install([popup])
    }

    private func rebuild() {
        popup.removeAllItems()
        popup.addItems(withTitles: options.map { JSONValue.text($0) })
    }

    override func display(_ value: Any?) {
        guard let value else { return }
        // A value the agent did not list (hand-edited file) is still shown, not replaced.
        if !options.contains(where: { JSONValue.equal($0, value) }) {
            options.append(value)
            rebuild()
        }
        popup.selectItem(at: options.firstIndex { JSONValue.equal($0, value) } ?? 0)
    }

    override func read() -> Any? {
        options.indices.contains(popup.indexOfSelectedItem) ? options[popup.indexOfSelectedItem] : nil
    }

    @objc private func changed() { edited() }
}

/// Text fields: an emptied field means "not set" and shows the default as its placeholder.
class TextFieldRow: FieldRow, NSTextFieldDelegate {
    let input = NSTextField()

    override init(field: ConfigField) {
        super.init(field: field)
        input.delegate = self
        input.placeholderString = field.defaultValue == nil ? L("automatic") : JSONValue.text(field.defaultValue)
        input.lineBreakMode = .byTruncatingMiddle
        input.cell?.usesSingleLineMode = true
        input.setAccessibilityLabel(field.label)
        input.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        if field.type == "path" {
            input.widthAnchor.constraint(greaterThanOrEqualToConstant: 240).isActive = true
            install([input, UI.button(L("Choose…"), self, #selector(choose))], stretch: true)
        } else {
            configureWidth()
        }
    }

    func configureWidth() {
        input.widthAnchor.constraint(greaterThanOrEqualToConstant: 240).isActive = true
        install([input], stretch: true)
    }

    override func display(_ value: Any?) {
        // an unset key shows the default as placeholder, not as text
        input.stringValue = isSet ? JSONValue.text(value) : ""
    }

    override func enter(_ value: Any) {
        isSet = true
        super.enter(value)
    }

    override func read() -> Any? { input.stringValue }

    override func isSetAfterEdit() -> Bool {
        // an empty field is "set" only when the file really holds an empty string
        !input.stringValue.isEmpty || (loaded as? String) == ""
    }

    func controlTextDidChange(_ notification: Notification) { edited() }

    @objc private func choose() {
        guard let window else { return }
        PathChooser.begin(on: window, start: input.stringValue) { [weak self] paths in
            guard let self, let path = paths.first else { return }
            self.isSet = true
            self.input.stringValue = path
            self.edited()
        }
    }
}

final class NumberFieldRow: TextFieldRow {
    private var isInteger: Bool { field.type == "int" }

    override func configureWidth() {
        input.formatter = NumericInputFormatter(allowsDecimals: !isInteger)
        input.alignment = .right
        input.font = .monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        input.widthAnchor.constraint(equalToConstant: 110).isActive = true
        install([input])
    }

    override func isSetAfterEdit() -> Bool { !input.stringValue.isEmpty }

    private static func plain(_ number: Double) -> String { NSNumber(value: number).stringValue }

    override var inputError: String? {
        let text = input.stringValue
        guard let number = Double(text), !isInteger || Int(text) != nil else {
            return isInteger ? L("Enter a whole number.") : L("Enter a number.")
        }
        if let minimum = field.minimum, number < minimum { return L("The smallest value allowed is %1$@.", Self.plain(minimum)) }
        if let maximum = field.maximum, number > maximum { return L("The largest value allowed is %1$@.", Self.plain(maximum)) }
        return nil
    }

    override func read() -> Any? {
        isInteger ? Int(input.stringValue).map { $0 as Any } : Double(input.stringValue).map { $0 as Any }
    }
}

/// Lets only digits, a sign and (optionally) a decimal point be typed; the text stays the value.
final class NumericInputFormatter: Formatter {
    private let allowed: CharacterSet

    init(allowsDecimals: Bool) {
        allowed = CharacterSet(charactersIn: allowsDecimals ? "0123456789-.eE" : "0123456789-")
        super.init()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override func string(for obj: Any?) -> String? { obj as? String ?? (obj as? NSNumber)?.stringValue }

    override func getObjectValue(_ obj: AutoreleasingUnsafeMutablePointer<AnyObject?>?, for string: String,
                                 errorDescription error: AutoreleasingUnsafeMutablePointer<NSString?>?) -> Bool {
        obj?.pointee = string as NSString
        return true
    }

    override func isPartialStringValid(_ partialString: String, newEditingString newString: AutoreleasingUnsafeMutablePointer<NSString?>?,
                                       errorDescription error: AutoreleasingUnsafeMutablePointer<NSString?>?) -> Bool {
        partialString.unicodeScalars.allSatisfy(allowed.contains)
    }
}

/// A type this version of the app does not know: shown, never changed.
final class ReadOnlyFieldRow: FieldRow {
    private let value = UI.text(secondary: true)

    override init(field: ConfigField) {
        super.init(field: field)
        value.isSelectable = true
        install([value], stretch: true)
    }

    override func display(_ value: Any?) {
        self.value.stringValue = L("%1$@  (type “%2$@”: edit it in the configuration file)", JSONValue.text(value), field.type)
    }

    override var change: FieldChange { .none }
}

/// "Choose…": an open panel for folders and files; paths under the home folder come back with ~.
@MainActor
enum PathChooser {
    static func begin(on window: NSWindow, start: String = "", multiple: Bool = false,
                      completion: @escaping @MainActor ([String]) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = multiple
        panel.showsHiddenFiles = true
        panel.prompt = L("Choose")
        let expanded = (start as NSString).expandingTildeInPath
        if !start.isEmpty, FileManager.default.fileExists(atPath: expanded) {
            panel.directoryURL = URL(fileURLWithPath: expanded)
        }
        panel.beginSheetModal(for: window) { response in
            completion(response == .OK ? panel.urls.map { ($0.path as NSString).abbreviatingWithTildeInPath } : [])
        }
    }
}
