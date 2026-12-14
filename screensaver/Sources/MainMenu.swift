import AppKit

/// A menu-bar-only app shows no main menu, but AppKit still routes key equivalents through it.
/// This minimal one gives the app's windows the standard shortcuts (close, quit, edit commands).
@MainActor
enum MainMenu {
    static func make() -> NSMenu {
        let main = NSMenu()

        let app = NSMenu()
        // Sent up the responder chain: the application delegate answers it.
        app.addItem(withTitle: Strings.openMainWindow, action: #selector(AppDelegate.openMainWindow(_:)), keyEquivalent: ",")
        app.addItem(withTitle: NewTaskText.menuItem, action: #selector(AppDelegate.newTask(_:)), keyEquivalent: "n")
        app.addItem(.separator())
        app.addItem(withTitle: L("Quit Idle Agent"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        add(app, to: main)

        let edit = NSMenu(title: L("Edit"))
        edit.addItem(withTitle: L("Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: L("Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: L("Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: L("Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: L("Select All"), action: #selector(NSResponder.selectAll(_:)), keyEquivalent: "a")
        add(edit, to: main)

        let window = NSMenu(title: L("Window"))
        window.addItem(withTitle: L("Close"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        window.addItem(withTitle: L("Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        add(window, to: main)
        return main
    }

    private static func add(_ submenu: NSMenu, to main: NSMenu) {
        let item = NSMenuItem()
        item.submenu = submenu
        main.addItem(item)
    }
}
