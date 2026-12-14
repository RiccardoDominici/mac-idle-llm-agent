import AppKit

/// The panes of the main window, in sidebar order.
enum SectionID: String, CaseIterable {
    case overview, queue, model, schedule, notion, freezing, lessons, journal

    var title: String {
        switch self {
        case .overview: return L("Overview")
        case .queue: return L("Queue")
        case .model: return L("Model")
        case .schedule: return L("Schedule & Limits")
        case .notion: return "Notion"
        case .freezing: return L("Freezing")
        case .lessons: return L("Lessons")
        case .journal: return L("Journal")
        }
    }

    var symbol: String {
        switch self {
        case .overview: return "gauge.with.dots.needle.33percent"
        case .queue: return "list.bullet.rectangle"
        case .model: return "cpu"
        case .schedule: return "clock"
        case .notion: return "tray.full"
        case .freezing: return "snowflake"
        case .lessons: return "lightbulb"
        case .journal: return "text.alignleft"
        }
    }
}

/// What every section needs: the API, the launch settings and the stores shared with the menu bar.
@MainActor
final class AppContext {
    let api: ApiClient
    let configuration: Configuration
    let controls: ControlFiles
    let neverFreeze: NeverFreezeStore
    /// The `freeze` key of the last status the app read (every 2 s).
    var freeze: FreezeStatus?
    /// Lets a section send the user to another one.
    var openSection: (SectionID) -> Void = { _ in }

    init(api: ApiClient, configuration: Configuration, controls: ControlFiles, neverFreeze: NeverFreezeStore) {
        self.api = api
        self.configuration = configuration
        self.controls = controls
        self.neverFreeze = neverFreeze
    }

    /// `--ui-state a,b=c`: states reached without clicking, for checking the window by hand or in screenshots.
    func uiFlag(_ name: String) -> Bool { configuration.uiState.contains(name) }

    func uiOption(_ name: String) -> String? {
        configuration.uiState.first { $0.hasPrefix(name + "=") }.map { String($0.dropFirst(name.count + 1)) }
    }
}

/// Base of the sections: an error bar on top, the section's content below, and a refresh timer that
/// runs only while the section is on screen.
@MainActor
class SectionController: NSViewController {
    let context: AppContext
    let errorBar = MessageBar()
    private var timer: Timer?
    private(set) var isOnScreen = false

    /// Seconds between automatic refreshes while visible; nil = refresh only when the section appears.
    var refreshIntervalS: TimeInterval? { nil }

    init(context: AppContext) {
        self.context = context
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override func loadView() {
        let root = NSView()
        let content = makeContent()
        let stack = UI.column([errorBar, content], spacing: 12)
        stack.edgeInsets = NSEdgeInsets(top: 14, left: UI.margin, bottom: UI.margin, right: UI.margin)
        UI.fill(root, with: stack)
        UI.fillWidth(stack)
        content.setContentHuggingPriority(.init(1), for: .vertical)
        view = root
    }

    /// The section's own view. Subclasses override.
    func makeContent() -> NSView { NSView() }

    /// Reads from the API and redraws. Subclasses override; never changes anything on the agent's side.
    func refresh() {}

    /// The status the app reads every 2 s changed its freeze information.
    func freezeChanged() {}

    func sectionDidAppear() {
        isOnScreen = true
        refresh()
        guard let interval = refreshIntervalS, timer == nil else { return }
        timer = .onMain(every: interval) { [weak self] in self?.refresh() }
    }

    func sectionDidDisappear() {
        isOnScreen = false
        timer?.invalidate()
        timer = nil
    }

    func show(_ failure: ApiFailure) { errorBar.show(failure.message, style: .error) }

    /// Unwraps a result: shows the failure in the error bar, or clears the bar and returns the answer.
    func unwrap(_ result: Result<JSONObject, ApiFailure>) -> JSONObject? {
        switch result {
        case .success(let object):
            errorBar.hide()
            return object
        case .failure(let failure):
            show(failure)
            return nil
        }
    }
}
