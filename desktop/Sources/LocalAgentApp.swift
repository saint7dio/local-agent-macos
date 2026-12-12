import SwiftUI
@preconcurrency import UserNotifications

@main
struct LocalAgentApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()

    init() {
        if CommandLine.arguments.contains("--notification-diagnostics") {
            NativeChecks.notificationDiagnostics()
        }
        if CommandLine.arguments.contains("--self-test") {
            NativeChecks.run()
            exit(0)
        }
    }

    var body: some Scene {
        // The attached delegate hides this singleton instead of closing it;
        // otherwise SwiftUI can terminate the primary Window and its menu host.
        Window("Local Agent", id: "main") {
            MainView(model: model)
                .background(WindowSetup(delegate: delegate, model: model))
                .preferredColorScheme(.dark)
                .tint(AgentTheme.accent)
                .task { await model.start(); await model.refreshNotificationStatus() }
        }
        .defaultSize(width: 1200, height: 800)
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.automatic)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(after: .windowSize) {
                WindowSizeMenu(layout: delegate.layout) { delegate.resizeContent(to: $0) }
            }
            CommandMenu("Agent") {
                Button("Chat") { model.page = .chat }.keyboardShortcut("1")
                Button("Aufgaben") { model.showTasks(coding: false) }.keyboardShortcut("2")
                Button("Code") { model.showTasks(coding: true) }.keyboardShortcut("3")
                Button("Dateien") { model.page = .files }.keyboardShortcut("4")
                Button("Verlauf") { model.page = .history }.keyboardShortcut("5")
                if model.page == .history {
                    Button("Verlauf durchsuchen") {
                        NotificationCenter.default.post(name: HistoryView.focusSearch, object: nil)
                    }.keyboardShortcut("f")
                }
                Divider()
                Button("Projekte") { model.page = .projects }.keyboardShortcut("6")
                Button("Modelle") { model.page = .models }.keyboardShortcut("7")
                Button("Ansicht aktualisieren") { model.reload() }.keyboardShortcut("r").disabled(model.isBusy)
                Divider()
                Menu("Demo-Workspace") {
                    Button("Demo-Auftrag öffnen") { model.newTask() }.disabled(model.isBusy)
                    Button("Demo-Tests ausführen") { Task { await model.run() } }.disabled(model.isBusy)
                }
            }
        }
        MenuBarExtra("Local Agent", systemImage: "terminal") {
            MenuActions(model: model, delegate: delegate)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, UNUserNotificationCenterDelegate {
    weak var window: NSWindow?
    weak var model: AppModel?
    let layout = WindowLayoutState()
    func windowDidResize(_ notification: Notification) {
        if let window = notification.object as? NSWindow { layout.update(window) }
    }
    func resizeContent(to requested: CGSize) {
        guard let window, let screen = window.screen else { return }
        let visible = screen.visibleFrame
        // hiddenTitleBar uses a full-size content view. frameRect(forContentRect:)
        // would add the title bar again and produce 900 × 632 instead of 900 × 600.
        let content = window.contentView?.bounds.size ?? window.contentRect(forFrameRect: window.frame).size
        let chrome = CGSize(width: max(0, window.frame.width - content.width),
                            height: max(0, window.frame.height - content.height))
        let maximum = CGSize(width: visible.width - chrome.width, height: visible.height - chrome.height)
        let size = WindowLayout.fitted(requested, maximum: maximum)
        var frame = NSRect(origin: .zero, size: CGSize(width: size.width + chrome.width, height: size.height + chrome.height))
        frame.origin.x = max(visible.minX, min(window.frame.minX, visible.maxX - frame.width))
        frame.origin.y = max(visible.minY, min(window.frame.maxY - frame.height, visible.maxY - frame.height))
        window.setFrame(frame, display: true, animate: false)
        layout.update(window)
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        revealWindow()
    }
    @discardableResult func revealWindow() -> Bool {
        guard let window = window ?? NSApp.windows.first(where: { $0.frameAutosaveName == "LocalAgentMainWindow" }) else { return false }
        self.window = window
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        return true
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping () -> Void) {
        Task { @MainActor in
            self.model?.page = .history
            if !self.revealWindow() {
                let configuration = NSWorkspace.OpenConfiguration()
                configuration.activates = true
                NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: configuration) { _, _ in }
            }
        }
        completionHandler()
    }
}

struct WindowSetup: NSViewRepresentable {
    let delegate: AppDelegate
    let model: AppModel
    func makeNSView(context: Context) -> WindowTrackingView {
        let view = WindowTrackingView()
        view.delegate = delegate; view.model = model
        return view
    }
    func updateNSView(_ nsView: WindowTrackingView, context: Context) { nsView.configure() }
}

@MainActor
final class WindowTrackingView: NSView {
    weak var delegate: AppDelegate?
    weak var model: AppModel?
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        // makeNSView can run before attachment; observe the actual lifecycle
        // instead of relying on one early dispatch that can see a nil window.
        DispatchQueue.main.async { [weak self] in self?.configure() }
    }
    func configure() {
        guard let window, let delegate, let model else { return }
        delegate.window = window; delegate.model = model
        delegate.layout.update(window)
        if window.delegate !== delegate { window.delegate = delegate }
        if window.frameAutosaveName != "LocalAgentMainWindow" { window.setFrameAutosaveName("LocalAgentMainWindow") }
        window.titlebarAppearsTransparent = true
        // Full-size content already includes the hidden title bar. Keep the
        // native frame minimum in the same coordinate space as MainView.
        window.minSize = WindowLayout.minimum
        window.backgroundColor = NSColor(calibratedWhite: 0.035, alpha: 1)
        window.isMovableByWindowBackground = false
    }
}

struct MenuActions: View {
    @ObservedObject var model: AppModel
    let delegate: AppDelegate
    @Environment(\.openWindow) private var openWindow
    var body: some View {
        Text(model.status)
        Button("Fenster öffnen") { reveal() }
        Button("Review öffnen") { model.page = .history; reveal() }
        Divider()
        Button("Demo-Tests ausführen") { Task { await model.run() } }.disabled(model.isBusy || model.starting)
        Button(model.notifications) { Task { await model.authorizeNotifications() } }
        Divider()
        Button("Local Agent beenden") { NSApp.terminate(nil) }.keyboardShortcut("q")
    }
    private func reveal() {
        if !delegate.revealWindow() { openWindow(id: "main"); NSApp.activate() }
    }
}
