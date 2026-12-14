import AppKit

/// Connects the status source, the menu bar, the screen saver and the main window with a 2 s timer.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private static let readIntervalS = 2.0

    private let configuration: Configuration
    private let source: StatusSource
    private let controls: ControlFiles
    private let mainWindow: MainWindowController
    private var menuBar: MenuBar?
    private var screenSaver: ScreenSaverController?
    private var timer: Timer?

    init(configuration: Configuration) {
        self.configuration = configuration
        self.source = configuration.demo
            ? DemoStatusSource()
            : FileStatusSource(path: configuration.statusFile, expiryS: configuration.statusExpiryS)
        self.controls = ControlFiles(directory: configuration.dataDirectory, simulated: configuration.demo)
        let backend: ApiBackend = configuration.demoApi
            ? DemoApiBackend(agentRunning: !configuration.uiState.contains("not-running"))
            : ProcessApiBackend(executable: configuration.cliPath)
        let context = AppContext(
            api: ApiClient(backend: backend), configuration: configuration, controls: controls,
            neverFreeze: NeverFreezeStore(directory: configuration.dataDirectory, simulated: configuration.demo))
        self.mainWindow = MainWindowController(context: context)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        menuBar = MenuBar(controls: controls,
                          openMainWindow: { [weak self] in self?.mainWindow.show() },
                          newTask: { [weak self] in self?.mainWindow.startNewTask() },
                          openNeverFreeze: { [weak self] in self?.mainWindow.show(.freezing) })
        // With canned answers the screen saver stays out of the way: the window is what is being looked at.
        if !configuration.demoApi {
            screenSaver = ScreenSaverController(controls: controls,
                                                inactivityThresholdS: configuration.inactivityThresholdS)
        }
        let threshold = Int(configuration.inactivityThresholdS)
        Log.write(configuration.demo
            ? "started in demo mode (inactivity threshold \(threshold) s)"
            : "started, status: \(configuration.statusFile.path) (inactivity threshold \(threshold) s)")

        refresh()
        timer = .onMain(every: Self.readIntervalS) { [weak self] in self?.refresh() }

        if let name = configuration.openSection {
            mainWindow.show(SectionID(rawValue: name) ?? .overview)
        }
    }

    /// The app launched again from Finder or Spotlight while it is already running: show the window.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        mainWindow.show()
        return false
    }

    @objc func openMainWindow(_ sender: Any?) { mainWindow.show() }

    @objc func newTask(_ sender: Any?) { mainWindow.startNewTask() }

    private func refresh() {
        let status = source.read()
        menuBar?.update(status)
        screenSaver?.update(status)
        mainWindow.update(freeze: status.freeze)
    }
}
