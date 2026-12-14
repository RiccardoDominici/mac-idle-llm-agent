import AppKit

/// Notion: the integration token (written, never shown), a connection test, and the generated form
/// for the ids, the column mapping and the report settings.
@MainActor
final class NotionSection: ConfigSection {
    private let testResult = MessageBar()
    private lazy var testButton = UI.button(L("Test Connection"), self, #selector(test))
    private lazy var tokenButton = UI.button(L("Replace Token…"), self, #selector(replaceToken))
    private let spinner = NSProgressIndicator()

    init(context: AppContext) {
        super.init(context: context, sections: ["Notion", "Report"])
    }

    override func headerViews() -> [NSView] {
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        let explanation = UI.text(
            L("The queue can live in a Notion database. The integration token is kept in a file only you can read; it is never shown here, only replaced."),
            secondary: true)
        let buttons = UI.row([tokenButton, testButton, spinner, UI.spacer()], spacing: 8)
        let box = UI.column([UI.header(L("Connection")), explanation, buttons, testResult], spacing: 8)
        UI.fillWidth(box, [explanation, buttons, testResult])
        return [box]
    }

    /// Runs only when the button is pressed: it talks to Notion over the network.
    @objc private func test() {
        testButton.isEnabled = false
        spinner.startAnimation(nil)
        context.api.call("notion-test", timeout: ApiClient.networkTimeoutS) { [weak self] result in
            guard let self else { return }
            self.testButton.isEnabled = true
            self.spinner.stopAnimation(nil)
            switch result {
            case .failure(let failure): self.testResult.show(failure.message, style: .error)
            case .success(let answer): self.show(test: answer)
            }
        }
    }

    private func show(test answer: JSONObject) {
        var lines: [String] = []
        let title = answer.string("database_title")
        if !title.isEmpty { lines.append(L("Database: “%1$@”.", title)) }
        if !answer.bool("token_present") { lines.append(L("No token is saved yet.")) }
        let missing = answer.strings("missing_columns")
        if !missing.isEmpty { lines.append(L("Missing columns: %1$@.", missing.joined(separator: ", "))) }
        if !answer.string("message").isEmpty { lines.append(answer.string("message")) }
        let ok = answer.bool("ok")
        if lines.isEmpty { lines.append(ok ? L("The connection works.") : L("The connection does not work.")) }
        testResult.show(lines.joined(separator: " "), style: ok ? .success : (title.isEmpty ? .error : .warning))
    }

    @objc private func replaceToken() {
        guard let window = view.window else { return }
        let alert = NSAlert()
        alert.messageText = L("Replace the Notion token")
        alert.informativeText = L("Paste the integration token (it starts with “ntn_” or “secret_”). It replaces the one in the token file.")
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.placeholderString = L("Integration token")
        field.setAccessibilityLabel(L("Integration token"))
        alert.accessoryView = field
        alert.addButton(withTitle: L("Save Token"))
        alert.addButton(withTitle: Strings.cancel)
        alert.window.initialFirstResponder = field
        alert.beginSheetModal(for: window) { [weak self] response in
            let token = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            field.stringValue = ""
            guard response == .alertFirstButtonReturn, let self else { return }
            guard !token.isEmpty else { return self.testResult.show(L("No token entered: nothing was changed."), style: .warning) }
            self.context.api.call("notion-token-set", input: ["token": token]) { [weak self] result in
                switch result {
                case .success: self?.testResult.show(L("Token saved. Test the connection to check it."), style: .success)
                case .failure(let failure): self?.testResult.show(failure.message, style: .error)
                }
            }
        }
        if context.uiFlag("token-sheet") { Log.write("token sheet \(alert.window.windowNumber) shown") }
    }

    override func sectionDidAppear() {
        super.sectionDidAppear()
        // launch flags: `test` shows a test result, `token-sheet` the token sheet
        guard !launchStatesDone else { return }
        launchStatesDone = true
        if context.uiFlag("test") { test() }
        if context.uiFlag("token-sheet") {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.replaceToken() }
        }
    }

    private var launchStatesDone = false
}
