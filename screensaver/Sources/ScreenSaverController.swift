import AppKit

/// Window without borders covering one screen. It never becomes key or main window:
/// the user's frontmost app keeps focus.
private final class ScreenSaverWindow: NSWindow {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// Three-state machine of the screen saver: hidden → visible → farewell → hidden.
@MainActor
final class ScreenSaverController {
    private enum Mode { case hidden, visible, farewell }

    private static let farewellDurationS = 4.0
    private static let inactivityPollS = 0.5
    private static let animationPeriodS = 0.25

    private let controls: ControlFiles
    private let thresholdS: Double

    private var mode = Mode.hidden
    private var windows: [NSWindow] = []
    private var views: [ScreenSaverView] = []
    private var monitors: [Any] = []
    private var inactivityTimer: Timer?
    private var animationTimer: Timer?
    private var shownAt = Date.distantPast
    private var mouseAtShow = NSPoint.zero
    private var lastIdleness = 0.0
    private var time = 0.0
    private var manual = false

    init(controls: ControlFiles, inactivityThresholdS: Double) {
        self.controls = controls
        self.thresholdS = inactivityThresholdS
    }

    /// Called on every status read (every 2 s).
    func update(_ status: Status) {
        manual = status.manual
        switch mode {
        case .hidden:
            if status.phase.coversScreen, Idleness.seconds() >= thresholdS { show(status) }
        case .visible:
            if status.phase.coversScreen {
                views.forEach { $0.content = .work(status) }
            } else {
                // The agent finished or is stopping on its own: hide silently, without STOP_NOW.
                Log.write("overlay hidden: phase \(status.phase.rawValue)")
                hide()
            }
        case .farewell:
            break
        }
    }

    // MARK: - Transitions

    private func show(_ status: Status) {
        mode = .visible
        shownAt = Date()
        mouseAtShow = NSEvent.mouseLocation
        lastIdleness = Idleness.seconds()

        for screen in NSScreen.screens {
            let window = ScreenSaverWindow(contentRect: screen.frame, styleMask: .borderless,
                                           backing: .buffered, defer: false)
            window.isReleasedWhenClosed = false
            window.level = .screenSaver
            window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            window.backgroundColor = .black
            window.isOpaque = true
            window.hasShadow = false
            window.ignoresMouseEvents = false      // the first click stops here, it does not pass through
            window.acceptsMouseMovedEvents = true
            let view = ScreenSaverView(frame: NSRect(origin: .zero, size: screen.frame.size))
            view.content = .work(status)
            view.time = time
            window.contentView = view
            window.setFrame(screen.frame, display: true)
            window.orderFrontRegardless()          // never NSApp.activate: we do not steal focus
            windows.append(window)
            views.append(view)
        }

        installMonitors()
        inactivityTimer = .onMain(every: Self.inactivityPollS) { [weak self] in self?.checkInactivity() }
        animationTimer = .onMain(every: Self.animationPeriodS) { [weak self] in self?.animate() }
        Log.write("overlay shown on \(windows.count) screen(s)")
    }

    /// The user is back: farewell message, STOP_NOW, then disappear. Idempotent.
    private func sayFarewell(reason: String) {
        guard mode == .visible else { return }
        if manual {
            // Started by hand with "Start now": the screen saver disappears and the agent keeps running.
            Log.write("input detected (\(reason)): manual start, the agent keeps running")
            hide()
            return
        }
        mode = .farewell
        Log.write("input detected (\(reason)): farewell")
        removeMonitors()
        inactivityTimer?.invalidate()
        inactivityTimer = nil
        views.forEach { $0.content = .farewell }
        controls.stopNow()
        _ = Timer.onMain(every: Self.farewellDurationS, repeats: false) { [weak self] in self?.hide() }
    }

    private func hide() {
        guard mode != .hidden else { return }
        mode = .hidden
        removeMonitors()
        inactivityTimer?.invalidate()
        animationTimer?.invalidate()
        inactivityTimer = nil
        animationTimer = nil
        windows.forEach { $0.orderOut(nil) }
        windows.removeAll()
        views.removeAll()
        Log.write("overlay closed")
    }

    // MARK: - Detecting the user's return

    /// Reliable signal, no permissions needed: the system idle time has dropped.
    private func checkInactivity() {
        let idleness = Idleness.seconds()
        defer { lastIdleness = idleness }
        if idleness < min(2, thresholdS) || idleness < lastIdleness - 0.1 {
            sayFarewell(reason: "inactivity \(String(format: "%.1f", idleness)) s")
        }
    }

    /// Extra, faster signal: events seen by the app. Global keys arrive only if the app has
    /// Accessibility permission, which we do not ask for, so this is only a bonus.
    private func installMonitors() {
        let types: NSEvent.EventTypeMask = [.mouseMoved, .leftMouseDown, .rightMouseDown, .otherMouseDown,
                                            .scrollWheel, .keyDown, .flagsChanged]
        if let local = NSEvent.addLocalMonitorForEvents(matching: types, handler: { [weak self] event in
            MainActor.assumeIsolated { self?.eventReceived(event) }
            return nil   // the event that dismisses the screen saver is consumed
        }) { monitors.append(local) }
        if let global = NSEvent.addGlobalMonitorForEvents(matching: types, handler: { [weak self] event in
            MainActor.assumeIsolated { self?.eventReceived(event) }
        }) { monitors.append(global) }
    }

    private func removeMonitors() {
        monitors.forEach { NSEvent.removeMonitor($0) }
        monitors.removeAll()
    }

    private func eventReceived(_ event: NSEvent) {
        // Right after the window appears, synthetic mouse events can arrive: ignore them.
        guard Date().timeIntervalSince(shownAt) > 1 else { return }
        if event.type == .mouseMoved {
            let now = NSEvent.mouseLocation
            guard hypot(now.x - mouseAtShow.x, now.y - mouseAtShow.y) > 3 else { return }
        }
        sayFarewell(reason: "event")
    }

    // MARK: - Animation

    private func animate() {
        time += Self.animationPeriodS
        views.forEach { $0.time = time }
    }
}
