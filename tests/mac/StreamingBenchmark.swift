// Standalone, synthetic fixture using production message rendering. No backend,
// files, model, permissions, accounts or real conversation storage are opened.
import SwiftUI
import AppKit

@main
struct StreamingBenchmark {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = FixtureDelegate()
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}

// Explicit test-only host: saved SwiftUI scene restoration must not silently
// skip a test. Production message views below still use their normal renderer.
@MainActor private final class FixtureDelegate: NSObject, NSApplicationDelegate {
    private var window: NSWindow?
    func applicationDidFinishLaunching(_ notification: Notification) {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1000, height: 740),
            styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Synthetic streaming check"
        window.isRestorable = false
        window.collectionBehavior = [.moveToActiveSpace]
        window.minSize = NSSize(width: 900, height: 600)
        window.contentView = NSHostingView(rootView: StreamingFixture(stream: ChatStream()).preferredColorScheme(.dark))
        window.center()
        self.window = window
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        NSApplication.shared.activate()
    }
}

private struct StreamingFixture: View {
    let stream: ChatStream
    private let run = UUID(uuidString: "00000000-0000-4000-8000-000000000001")!
    @State private var finished = false
    @State private var completedText: String?
    @State private var renderer = BenchmarkRenderer.bounded
    @State private var status = "Prüfszene wird vorbereitet …"
    @State private var startRequested = false
    private let scenario = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_SCENARIO"] ?? "lines"
    private func fragment(_ i: Int) -> String {
        if scenario == "paragraph-completion" {
            return i == 599 ? "\n\n**Abgeschlossen**\n```swift\nlet example = 42\n```" : "🟣 Wort \(i) mit langem Absatz ohne Zeilenumbruch. "
        }
        return "🟣 Fragment \(i)\n"
    }
    private var messages: [ChatMessage] {
        (0..<100).map { i in
            ChatMessage(id: "history-\(i)", role: i.isMultiple(of: 2) ? "user" : "assistant",
                text: "Feste Nachricht \(i)\n" + String(repeating: "Lesbarer Beispieltext für den Scrolltest. ", count: 8)
                    + "\n```swift\nlet example = 42\n```", state: "completed", error: nil, run_id: nil, sources: nil, citation_warning: nil)
        } + [ChatMessage(id: "live", role: "assistant", text: completedText ?? "", state: completedText == nil ? "running" : "completed", error: nil, run_id: run, sources: nil, citation_warning: nil)]
    }
    private var comparison: Bool { ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_COMPARE"] == "1" }
    private var foregroundVisible: Bool {
        NSApplication.shared.isActive && NSApplication.shared.windows.contains {
            $0.isVisible && $0.occlusionState.contains(.visible)
        }
    }
    var body: some View {
        VStack {
            Text("Synthetischer Test · \(scenario) · 100 Nachrichten · kein Modell")
            Text(status).font(.callout).lineLimit(1).frame(height: 24)
            if manualStart && !startRequested {
                VStack(spacing: 8) {
                    Text("Drei Darstellungen werden in diesem Fenster geprüft. Kein Modell, keine Projektdateien.")
                    Button("Vergleich starten") { requestStart() }.buttonStyle(.borderedProminent)
                    Text("Bitte danach etwa zwei Minuten hier bleiben. Nicht im Chat bestätigen.").font(.caption)
                }.padding(12)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 24) {
                        ChatMessagesView(messages: messages, stream: stream) { _, _ in }
                    }.padding(30)
                }
                .task { await runFixture(proxy: proxy) }
            }
            if finished { Text("Ablauf beendet · Framedaten separat prüfen") }
        }.frame(minWidth: 900, minHeight: 600)
            .environment(\.benchmarkRenderer, renderer)
    }
    private enum FixtureError: Error { case timeout, cancelled, focusRetries, recordingEnded }
    private var manualStart: Bool { ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_START_FILE"] != nil }
    private var recordingEnded: Bool {
        ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_STOP_FILE"].map { FileManager.default.fileExists(atPath: $0) } ?? false
    }
    @MainActor private func requestStart() {
        guard foregroundVisible else { status = "Bitte am Mac dieses Fenster aktivieren und dann den Startknopf anklicken."; return }
        guard let path = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_START_FILE"] else { return }
        do {
            try Data(String(ProcessInfo.processInfo.processIdentifier).utf8).write(to: URL(fileURLWithPath: path), options: .withoutOverwriting)
            startRequested = true
            status = "Aufzeichnung wird vorbereitet · bitte etwa zwei Minuten im Testfenster bleiben"
        } catch { status = "Startsignal fehlgeschlagen: \(error)" }
    }

    @MainActor private func waitForForeground(deadline: ContinuousClock.Instant) async throws {
        if !foregroundVisible { status = "Bitte dieses Testfenster anklicken – hier nicht antworten. Test wartet auf Aktivierung." }
        while !foregroundVisible {
            if recordingEnded { throw FixtureError.recordingEnded }
            guard ContinuousClock.now < deadline else { throw FixtureError.timeout }
            try await Task.sleep(for: .milliseconds(100))
        }
    }
    @MainActor private func runFixture(proxy: ScrollViewProxy) async {
        let deadline = ContinuousClock.now.advanced(by: .seconds(manualStart ? 1200 : 240))
        var reports: [[String: Any]] = []
        var failure: String?
        do {
            precondition(["lines", "paragraph-completion"].contains(scenario))
            precondition(!comparison || scenario == "lines")
            stream.runID = run; stream.text = ""
            if let ready = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_READY"] {
                try Data(String(ProcessInfo.processInfo.processIdentifier).utf8).write(to: URL(fileURLWithPath: ready), options: .withoutOverwriting)
            }
            if let gate = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_WAIT_FILE"] {
                while !FileManager.default.fileExists(atPath: gate) {
                    if recordingEnded { throw FixtureError.recordingEnded }
                    guard ContinuousClock.now < deadline else { throw FixtureError.timeout }
                    try await Task.sleep(for: .milliseconds(100))
                }
            }
            // Equal parsing warm-up, before either measured phase.
            for message in messages where message.role == "assistant" && message.state == "completed" {
                _ = ReplyRenderCache.shared.document(for: message.text)
            }
            let modes = comparison ? BenchmarkRenderer.allCases : [.bounded]
            for (index, mode) in modes.enumerated() {
                var accepted = false
                for attempt in 1...3 {
                    if Task.isCancelled { throw FixtureError.cancelled }
                    if comparison { try await waitForForeground(deadline: deadline) }
                    renderer = mode; completedText = nil; stream.text = ""
                    status = "Vergleich \(index + 1)/\(modes.count) · \(mode.rawValue) · etwa 30 Sekunden"
                    proxy.scrollTo("history-30", anchor: .bottom)
                    try await Task.sleep(for: .seconds(comparison ? 2 : 5))
                    if comparison && !foregroundVisible { continue }
                    let report = try await runPhase(proxy: proxy, mode: mode, attempt: attempt, deadline: deadline)
                    reports.append(report)
                    if report["accepted"] as? Bool == true { accepted = true; break }
                }
                guard accepted else { throw FixtureError.focusRetries }
            }
        } catch { failure = String(describing: error) }
        finished = true
        status = failure == nil ? "Vergleich beendet – Ergebnis gespeichert" : "Vergleich unvollständig: \(failure!)"
        var result: [String: Any]
        if !comparison, failure == nil, let report = reports.first { result = report }
        else { result = ["comparison": comparison, "phases": reports, "accepted": failure == nil,
                        "pid": ProcessInfo.processInfo.processIdentifier, "frame_rate_proven": false,
                        "synthetic": true, "error": failure as Any? ?? NSNull()] }
        do {
            let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
            FileHandle.standardOutput.write(data + Data("\n".utf8))
            if let path = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_RESULT"] {
                try data.write(to: URL(fileURLWithPath: path), options: .withoutOverwriting)
            }
        } catch { status = "Ergebnis konnte nicht gespeichert werden: \(error)" }
        if ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_QUIT"] == "1" {
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { NSApplication.shared.terminate(nil) }
        }
    }

    @MainActor private func runPhase(proxy: ScrollViewProxy, mode: BenchmarkRenderer, attempt: Int,
                                      deadline: ContinuousClock.Instant) async throws -> [String: Any] {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let startedAt = formatter.string(from: Date())
        let start = ContinuousClock.now
        var foregroundSamples = 0; var visibleSamples = 0; var count = 0; var scrolls = 0
        let scrollingEnabled = ProcessInfo.processInfo.environment["LOCAL_AGENT_BENCH_NO_SCROLL"] != "1"
        precondition(!comparison || scrollingEnabled)
        var interrupted = false
        for i in 0..<600 {
            if Task.isCancelled { throw FixtureError.cancelled }
            if i.isMultiple(of: 20), recordingEnded { throw FixtureError.recordingEnded }
            guard ContinuousClock.now < deadline else { throw FixtureError.timeout }
            if comparison && !foregroundVisible { interrupted = true; break }
            if NSApplication.shared.isActive { foregroundSamples += 1 }
            if NSApplication.shared.windows.contains(where: { $0.isVisible && $0.occlusionState.contains(.visible) }) { visibleSamples += 1 }
            stream.text += fragment(i); count += 1
            if scrollingEnabled && i.isMultiple(of: 20) {
                proxy.scrollTo((i / 20).isMultiple(of: 2) ? "live" : "history-30", anchor: .bottom)
                scrolls += 1
            } else if !scrollingEnabled && i == 0 {
                proxy.scrollTo("live", anchor: .top)
                scrolls += 1
            }
            try await Task.sleep(for: .milliseconds(50))
        }
        if comparison && !foregroundVisible { interrupted = true }
        let streamingElapsed = String(describing: start.duration(to: .now))
        var completionProbe: [Double] = []
        if !interrupted {
            precondition(stream.text == (0..<600).map { fragment($0) }.joined())
            if scenario == "paragraph-completion" {
                completedText = stream.text
                proxy.scrollTo("live", anchor: .bottom)
                var previous = ContinuousClock.now
                for _ in 0..<20 {
                    try await Task.sleep(for: .milliseconds(100))
                    let now = ContinuousClock.now
                    let gap = previous.duration(to: now).components
                    completionProbe.append(Double(gap.seconds) * 1000 + Double(gap.attoseconds) / 1e15)
                    previous = now
                }
                precondition(completedText == stream.text)
            }
        }
        return ["renderer": mode.rawValue, "attempt": attempt, "accepted": !interrupted && (!comparison || (foregroundSamples == 600 && visibleSamples == 600)),
                "fragments": count, "scroll_requests": scrolls, "scrolling_enabled": scrollingEnabled, "ordered_text_verified": !interrupted,
                "elapsed": streamingElapsed, "started_at": startedAt, "ended_at": formatter.string(from: Date()),
                "synthetic": true, "frame_rate_proven": false, "scenario": scenario,
                "pid": ProcessInfo.processInfo.processIdentifier, "completed_state_applied": completedText != nil,
                "completion_main_actor_gaps_ms": completionProbe, "reply_utf8_bytes": stream.text.utf8.count,
                "foreground_samples": foregroundSamples, "visible_samples": visibleSamples]
    }
}
