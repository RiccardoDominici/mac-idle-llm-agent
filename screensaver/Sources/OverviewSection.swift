import AppKit

/// Overview: what the agent is doing right now, and the three controls of the menu bar.
@MainActor
final class OverviewSection: SectionController {
    private let notRunning = MessageBar()
    private let notice = MessageBar()
    private let dot = DotView(diameter: 14)
    private let phase = UI.title("—")
    private let task = UI.text()
    private let message = UI.text(secondary: true)
    private let speed = StatTile(caption: L("Speed"))
    private let memory = StatTile(caption: L("Free memory"))
    private let swap = StatTile(caption: L("Swap in use"))
    private let session = StatTile(caption: L("This session"))
    private lazy var startButton = UI.button(L("Start Now"), self, #selector(startNow))
    private lazy var stopButton = UI.button(L("Stop Now"), self, #selector(stopNow))
    private lazy var dontStart = NSButton(checkboxWithTitle: L("Don’t start tonight"), target: self, action: #selector(toggleDontStart))
    private lazy var queueLink = UI.button(L("Open the Queue in Notion"), self, #selector(openQueue))
    private let footer = UI.text(secondary: true, small: true)
    private let language = LanguagePicker()
    private var queueURL: URL?
    private var stack: NSStackView?
    private var loading = false

    override var refreshIntervalS: TimeInterval? { 2 }

    override func makeContent() -> NSView {
        let heading = UI.row([dot, phase], spacing: 10)
        let tiles = UI.row([speed, memory, swap, session], spacing: 12)
        tiles.distribution = .fillEqually

        queueLink.bezelStyle = .accessoryBarAction
        queueLink.image = NSImage(systemSymbolName: "arrow.up.right.square", accessibilityDescription: nil)
        queueLink.imagePosition = .imageLeading
        let controls = UI.row([startButton, stopButton, dontStart, UI.spacer(), queueLink], spacing: 12)
        footer.isSelectable = true

        let stack = UI.column([notRunning, heading, task, message, tiles, UI.header(L("Controls")), controls, notice,
                               UI.spacer(), language.view, footer], spacing: 10)
        stack.setCustomSpacing(4, after: heading)
        stack.setCustomSpacing(18, after: message)
        self.stack = stack
        stack.setCustomSpacing(22, after: tiles)
        stack.setCustomSpacing(14, after: language.view)
        UI.fillWidth(stack, [notRunning, task, message, tiles, controls, notice, footer])
        dontStart.state = context.controls.dontStart ? .on : .off
        return stack
    }

    override func refresh() {
        guard !loading else { return }
        loading = true
        context.api.call("status") { [weak self] result in
            guard let self else { return }
            self.loading = false
            guard let answer = self.unwrap(result) else { return }
            self.show(answer)
        }
    }

    private func show(_ answer: JSONObject) {
        let running = answer.bool("agent_running")
        // the same expiry rule as the menu bar, so that the two never disagree about the phase
        let status = ((answer["status"] as? JSONObject).map(Status.init(json:)) ?? .empty)
            .expiring(after: context.configuration.statusExpiryS)
        if let problem = answer.optionalString("config_error"), !problem.isEmpty {
            notRunning.show(L("The configuration file is not valid: %1$@", problem), style: .error)
        } else if running {
            notRunning.hide()
        } else {
            notRunning.show(L("The agent is not running: nothing will start on its own."), style: .warning,
                            button: L("Restart Agent")) { [weak self] in self?.restart() }
        }
        dot.color = running ? MenuBar.color(status.phase) : .systemOrange
        phase.stringValue = running ? status.phase.title : L("Agent not running")
        task.stringValue = Strings.taskRow(status)
        message.stringValue = status.message
        message.isHidden = status.message.isEmpty
        stack?.setCustomSpacing(status.message.isEmpty ? 18 : 2, after: task)
        speed.show(status.tokensPerS.map { String(format: "%.1f", locale: Locale.current, $0) } ?? "—", unit: status.tokensPerS == nil ? "" : L("tokens/s"))
        memory.show(status.freeMemoryPct.map(String.init) ?? "—", unit: status.freeMemoryPct == nil ? "" : "%")
        swap.show(status.swapMb.map(String.init) ?? "—", unit: status.swapMb == nil ? "" : L("MB"))
        session.show("\(status.sessionDone)", unit: L("done · %1$ld failed", status.sessionFailed))
        queueURL = status.queueLink
        queueLink.isHidden = queueURL == nil
        dontStart.state = context.controls.dontStart ? .on : .off

        var parts: [String] = []
        if !answer.string("app_version").isEmpty { parts.append(L("Agent %1$@", answer.string("app_version"))) }
        if let pid = answer.int("agent_pid") { parts.append("pid \(pid)") }
        if !answer.string("config_path").isEmpty { parts.append(L("Configuration: %1$@", answer.string("config_path"))) }
        if !answer.string("data_dir").isEmpty { parts.append(L("Data: %1$@", answer.string("data_dir"))) }
        footer.stringValue = parts.joined(separator: "  ·  ")
    }

    // MARK: - Actions

    /// The three controls go through the same control files as the menu (ControlFiles).
    private func requested(_ written: Bool, done: String) {
        if written {
            notice.show(done, style: .success)
        } else {
            notice.show(L("The request could not be written in %1$@.", context.controls.directory.path), style: .error)
        }
        dontStart.state = context.controls.dontStart ? .on : .off
        refresh()
    }

    @objc private func startNow() {
        requested(context.controls.startNow(),
                  done: L("Asked the agent to start now. It works until the queue is empty, even while you use the Mac."))
    }

    @objc private func stopNow() {
        requested(context.controls.stopNow(),
                  done: L("Asked the agent to stop. It stays stopped until you start it or the next idle period."))
    }

    @objc private func toggleDontStart() {
        let on = dontStart.state == .on
        requested(context.controls.setDontStart(on),
                  done: on ? L("The agent will not start tonight.") : L("The agent may start tonight."))
    }

    @objc private func openQueue() {
        if let queueURL { NSWorkspace.shared.open(queueURL) }
    }

    private func restart() {
        notRunning.setButtonEnabled(false)
        AgentRestart.run(api: context.api, window: view.window) { [weak self] ok, message in
            self?.notice.show(message, style: ok ? .success : .error)
            self?.notRunning.setButtonEnabled(true)
            self?.refresh()
        }
    }
}

/// One figure of the overview: a small caption, a large value and its unit.
@MainActor
final class StatTile: NSView {
    private let value = NSTextField(labelWithString: "—")
    private let unit = NSTextField(labelWithString: "")

    init(caption: String) {
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = 8
        let title = NSTextField(labelWithString: caption)
        title.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        title.textColor = .secondaryLabelColor
        value.font = .monospacedDigitSystemFont(ofSize: 24, weight: .medium)
        unit.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        unit.textColor = .secondaryLabelColor
        unit.lineBreakMode = .byTruncatingTail
        unit.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let figures = UI.row([value, unit], spacing: 5, alignment: .firstBaseline)
        let stack = UI.column([title, figures], spacing: 4)
        UI.fill(self, with: stack, insets: NSEdgeInsets(top: 10, left: 12, bottom: 10, right: 12))
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    func show(_ value: String, unit: String) {
        self.value.stringValue = value
        self.unit.stringValue = unit
    }

    override func updateLayer() {
        layer?.backgroundColor = NSColor.quaternaryLabelColor.withAlphaComponent(0.08).cgColor
        layer?.borderColor = NSColor.separatorColor.cgColor
        layer?.borderWidth = 1
    }

    override var wantsUpdateLayer: Bool { true }
}
