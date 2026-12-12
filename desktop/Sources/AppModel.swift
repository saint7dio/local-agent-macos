import SwiftUI
import Combine
@preconcurrency import UserNotifications
import Darwin

struct BackendResponse: Decodable, Sendable {
    let ok: Bool
    let state: String
    let message: String?
    let run_id: String?
    let operation_busy: Bool?
    let coding_busy: Bool?
}

struct ResultEvent: Decodable, Sendable {
    let version: Int
    let id: UUID
    let kind: String
    let result: String
    let run_id: UUID
    let parent_job_id: UUID?
    let finished_at: String
    static func read(from url: URL) -> ResultEvent? {
        // Open without following symlinks; bound the read itself, not just a
        // preceding path lookup. Logs are writable by the confined agent.
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { return nil }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var metadata = stat()
        guard fstat(fd, &metadata) == 0, (metadata.st_mode & S_IFMT) == S_IFREG,
              metadata.st_size >= 0, metadata.st_size <= 4096,
              let data = try? handle.read(upToCount: 4097), data.count <= 4096,
              let event = try? JSONDecoder().decode(ResultEvent.self, from: data), event.valid else { return nil }
        return event
    }
    var valid: Bool {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let timestamp = formatter.date(from: finished_at) ?? ISO8601DateFormatter().date(from: finished_at)
        return version == 1 && ["job_finished", "tests_finished"].contains(kind) &&
        ["passed", "failed", "timeout", "error"].contains(result) &&
        timestamp != nil
    }
    var title: String {
        let subject = kind == "job_finished" ? "Auftrag" : "Testlauf"
        switch result {
        case "passed": return "\(subject) erfolgreich"
        case "timeout": return "\(subject): Zeitlimit erreicht"
        case "failed": return "\(subject) fehlgeschlagen"
        default: return "\(subject) konnte nicht abgeschlossen werden"
        }
    }
}

@MainActor
final class AppModel: ObservableObject {
    @Published var selection = SurfaceKind(rawValue: UserDefaults.standard.string(forKey: "selection") ?? "coding") ?? .coding {
        didSet {
            UserDefaults.standard.set(selection.rawValue, forKey: "selection")
            if ready && page == .expert { Task { await selectedSurface.prepare() } }
        }
    }
    @Published var page = WorkspacePage(rawValue: UserDefaults.standard.string(forKey: "workspacePage") ?? "newTask") ?? .newTask {
        didSet { UserDefaults.standard.set(page.rawValue, forKey: "workspacePage") }
    }
    @Published var selectedRunID = UserDefaults.standard.string(forKey: "selectedRun").flatMap(UUID.init(uuidString:)) {
        didSet { UserDefaults.standard.set(selectedRunID?.uuidString, forKey: "selectedRun") }
    }
    @Published var runs: [RunRecord] = []
    @Published var draft = UserDefaults.standard.string(forKey: "taskDraft") ?? "" {
        didSet { UserDefaults.standard.set(draft, forKey: "taskDraft") }
    }
    let archive: ArchiveClient
    let chat: ChatClient
    let projects: ProjectClient
    let tasks: TaskClient
    let documents: DocumentsClient
    let codex: CodexClient
    private var taskChanges: AnyCancellable?
    private var taskNavigationChanges: AnyCancellable?
    private var chatChanges: AnyCancellable?
    var isBusy: Bool { busy || chat.running || tasks.running }
    private var archiveChanges: AnyCancellable?
    @Published var pendingRestore: ArchiveSummary?
    var selectedRun: RunRecord? {
        if let detail = archive.detail, detail.run_id == selectedRunID { return detail.record }
        return runs.first { $0.id == selectedRunID }
    }
    var selectedArchived: Bool { archive.detail?.run_id == selectedRunID && archive.detail?.archived == true }
    func selectRow(_ row: ArchiveSummary) {
        if row.mode == "task" {
            page = .tasks
            Task { await tasks.open(row.run_id) }
            return
        }
        if row.mode == "chat" {
            page = .chat
            Task { await chat.open(row.conversation_id, readOnly: row.archived) }
            return
        }
        Task {
            await archive.load(row)
            if archive.detail?.run_id == row.run_id { selectedRunID = row.run_id; page = .newTask }
        }
    }
    func archiveAction(_ row: ArchiveSummary, restore: Bool) {
        if restore && row.kind == "run" && row.conversation_is_archived { pendingRestore = row; return }
        Task { await performArchive(row, restore: restore) }
    }
    func performArchive(_ row: ArchiveSummary, restore: Bool) async {
        if await archive.action(row, restore: restore) {
            if row.mode == "task", tasks.document?.run.id == row.run_id {
                await tasks.open(row.run_id)
                if !restore { page = .history }
                return
            }
            if row.mode == "chat", chat.document?.conversation.id == row.conversation_id {
                await chat.open(row.conversation_id, readOnly: !restore)
                if !restore { page = .history }
            } else if !restore, selectedRunID == row.run_id { newTask(); page = .history }
        }
    }
    func showTasks(coding: Bool) {
        if tasks.codingMode != coding { tasks.resumePlan(coding: coding) }
        page = .tasks
    }
    func newTask() { selectedRunID = nil; page = .newTask }
    func selectRun(_ run: RunRecord) {
        selectedRunID = run.id; page = .newTask
        Task { await archive.loadRun(run.id) }
    }
    func showExpert(_ kind: SurfaceKind = .coding) {
        page = .expert; selection = kind
        if ready { Task { await selectedSurface.prepare() } }
    }
    func scanRuns() {
        let folder = root.appendingPathComponent("state/desktop-runs")
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        runs = files.filter { $0.pathExtension == "json" }.compactMap(RunRecord.read).sorted { $0.date > $1.date }
        archive.sync()
    }
    func submitDraft() async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.utf8.count <= 16384 else { return }
        await run(task: text)
    }
    @Published var ready = false
    @Published var busy = false
    @Published var starting = false
    @Published var status = "Lokale Umgebung"
    @Published var lastResult = "Noch kein neuer Abschluss"
    @Published var error: String?
    @Published var showJob = false
    @Published var notifications = "Mitteilungen aktivieren"
    let root: URL
    let coding = WebSurface(.coding)
    let review = WebSurface(.review)
    private var watchers: [DispatchSourceFileSystemObject] = []
    private var seen = Set<String>()
    private var started = false
    var selectedSurface: WebSurface { selection == .coding ? coding : review }

    init() {
        root = URL(fileURLWithPath: Bundle.main.object(forInfoDictionaryKey: "BackendRoot") as? String ?? "/nonexistent")
        archive = ArchiveClient(root: root)
        chat = ChatClient(archive: archive)
        projects = ProjectClient(archive: archive)
        tasks = TaskClient(archive: archive)
        documents = DocumentsClient(archive: archive)
        codex = CodexClient(archive: archive)
        taskChanges = tasks.$running.removeDuplicates().sink { [weak self] running in self?.inferenceStateChanged(running) }
        // Navigation depends on mode, never on every live response fragment.
        taskNavigationChanges = tasks.codingModeChanges.dropFirst().sink { [weak self] _ in self?.objectWillChange.send() }
        chatChanges = chat.$running.removeDuplicates().sink { [weak self] running in self?.inferenceStateChanged(running) }
        archiveChanges = archive.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        coding.select = { [weak self] in self?.selection = $0 }
        review.select = { [weak self] in self?.selection = $0 }
    }

    func openProject(_ id: UUID) async {
        await projects.refresh()
        if let project = projects.projects.first(where: { $0.id == id }) { await projects.select(project) }
        else { await projects.open(id) }
        guard projects.selected?.id == id else {
            error = "Die zugehörige Projektkopie ist nicht verfügbar."; return
        }
        page = .projects
    }

    private func inferenceStateChanged(_ running: Bool) {
        objectWillChange.send()
        // A launch during a native answer sees the shared operation lock as
        // busy. Reconcile after release; native plans emit no legacy job file.
        if !running && started {
            Task {
                if let response = try? await request(["status"]) {
                    apply(response)
                    ready = response.ok && response.state != "stopped"
                }
            }
        }
    }

    nonisolated static func call(root: URL, arguments: [String]) throws -> BackendResponse {
        guard ["start", "status", "run-job", "run-tests"].contains(arguments.first ?? "") else { throw URLError(.unsupportedURL) }
        let script = root.appendingPathComponent("scripts/desktop_control.py")
        guard FileManager.default.fileExists(atPath: script.path) else { throw CocoaError(.fileNoSuchFile) }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script.path] + arguments
        process.currentDirectoryURL = root
        process.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"]
        let output = Pipe()
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.standardInput = FileHandle.nullDevice
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard data.count <= 65536 else { throw CocoaError(.fileReadCorruptFile) }
        return try JSONDecoder().decode(BackendResponse.self, from: data)
    }

    func request(_ arguments: [String]) async throws -> BackendResponse {
        let root = root
        return try await Task.detached(priority: .userInitiated) { try Self.call(root: root, arguments: arguments) }.value
    }

    func start() async {
        guard !starting else { return }
        starting = true
        status = "Lokale Dienste werden geprüft …"
        defer { starting = false }
        if !started {
            started = true
            do { try observeEvents() } catch { self.error = "Ergebnisbeobachtung nicht verfügbar: \(error.localizedDescription)" }
        }
        await archive.start()
        await tasks.refresh()
        if page == .chat { await chat.ensureConversation() }
        if let id = selectedRunID { await archive.loadRun(id, restoring: true) }
        do {
            let response = try await request(["start"])
            apply(response)
            if response.ok && response.state != "stopped" {
                ready = true
                if !busy && page == .expert { await selectedSurface.prepare() }
            }
        } catch { self.error = "Die lokale Umgebung konnte nicht gestartet werden. Prüfe den Backend-Ordner und die lokalen Logs."; status = "Start nicht möglich" }
    }

    private func apply(_ response: BackendResponse) {
        busy = response.operation_busy == true || (response.state == "busy" && response.coding_busy != true)
        status = busy ? "Hintergrundauftrag läuft · Coding pausiert" : response.coding_busy == true ? "Coding arbeitet …" : response.state == "ready" ? "Lokal · Qwen2.5-Coder 7B" : "Lokale Dienste nicht bereit"
        if !response.ok { error = response.message ?? "Aktion konnte nicht ausgeführt werden." }
    }

    func run(task: String? = nil) async {
        guard !isBusy, !starting else { return }
        starting = true
        defer { starting = false }
        do {
            let response = try await request(task.map { ["run-job", $0] } ?? ["run-tests"])
            if response.ok {
                busy = true; status = "Hintergrundauftrag läuft · Coding pausiert"
                selectedRunID = response.run_id.flatMap(UUID.init(uuidString:))
                page = .newTask
                if task != nil { draft = "" }
                scanRuns()
            }
            else { error = response.message ?? "Coding oder ein anderer Auftrag läuft bereits." }
        } catch { self.error = "Auftrag konnte nicht an den lokalen Controller übergeben werden." }
    }

    func reload() {
        guard !busy else { return }
        scanRuns()
        if page == .expert { selectedSurface.reload() }
    }

    func refreshNotificationStatus() async {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .authorized, .provisional: notifications = "Mitteilungen aktiviert"
        case .denied: notifications = "Mitteilungen in macOS deaktiviert"
        default: notifications = "Mitteilungen aktivieren"
        }
    }

    func authorizeNotifications() async {
        notifications = "Freigabe in macOS bestätigen …"
        let center = UNUserNotificationCenter.current()
        let settings = await center.notificationSettings()
        if settings.authorizationStatus != .authorized && settings.authorizationStatus != .provisional {
            do {
                _ = try await center.requestAuthorization(options: [.alert, .sound, .badge])
            } catch {
                let detail = "Mitteilungsabfrage: \(error.localizedDescription)\n"
                let path = root.appendingPathComponent("logs/desktop-notifications.log")
                if !FileManager.default.fileExists(atPath: path.path) { FileManager.default.createFile(atPath: path.path, contents: nil) }
                if let handle = try? FileHandle(forWritingTo: path) {
                    _ = try? handle.seekToEnd(); try? handle.write(contentsOf: Data(detail.utf8)); try? handle.close()
                }
            }
        }
        await refreshNotificationStatus()
    }

    private var eventFolders: [URL] {
        [root.appendingPathComponent("state/desktop-events"), root.appendingPathComponent("logs/test-events")]
    }
    private func eventFiles() -> [URL] {
        eventFolders.flatMap { (try? FileManager.default.contentsOfDirectory(at: $0, includingPropertiesForKeys: [.fileSizeKey, .isSymbolicLinkKey])) ?? [] }.filter { $0.pathExtension == "json" }
    }
    private func observeEvents() throws {
        for folder in eventFolders { try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true) }
        // Historical events are visible in Review; do not replay old banners.
        seen = Set(eventFiles().map(\.lastPathComponent))
        for folder in eventFolders {
            let fd = open(folder.path, O_EVTONLY | O_NOFOLLOW)
            guard fd >= 0 else { throw CocoaError(.fileReadNoPermission) }
            let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: [.write, .rename, .delete], queue: .main)
            source.setEventHandler { [weak self] in Task { @MainActor in self?.scanEvents() } }
            source.setCancelHandler { close(fd) }
            source.resume()
            watchers.append(source)
        }
        let runFolder = root.appendingPathComponent("state/desktop-runs")
        try FileManager.default.createDirectory(at: runFolder, withIntermediateDirectories: true)
        scanRuns()
        let runFD = open(runFolder.path, O_EVTONLY | O_NOFOLLOW)
        if runFD >= 0 {
            let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: runFD, eventMask: [.write], queue: .main)
            source.setEventHandler { [weak self] in Task { @MainActor in self?.scanRuns() } }
            source.setCancelHandler { close(runFD) }
            source.resume(); watchers.append(source)
        }
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.coding.accessibilityChanged(); self?.review.accessibilityChanged() }
        }
    }
    private func scanEvents() {
        for url in eventFiles() where !seen.contains(url.lastPathComponent) {
            seen.insert(url.lastPathComponent)
            guard let event = ResultEvent.read(from: url),
                  url.deletingPathExtension().lastPathComponent.lowercased() == event.id.uuidString.lowercased() else { continue }
            if url.deletingLastPathComponent().lastPathComponent == "test-events" && event.kind != "tests_finished" { continue }
            // Test events inside jobs are archived but their job emits the final banner.
            guard event.parent_job_id == nil else { continue }
            lastResult = event.title
            let content = UNMutableNotificationContent()
            content.title = event.title
            content.body = "Änderungen und Ergebnisse im lokalen Review prüfen."
            content.sound = .default
            let request = UNNotificationRequest(identifier: event.id.uuidString, content: content, trigger: nil)
            UNUserNotificationCenter.current().add(request) { _ in }
            Task {
                let wasBackground = self.busy
                for _ in 0..<10 {
                    try? await Task.sleep(for: .milliseconds(500))
                    if let response = try? await self.request(["status"]) {
                        self.apply(response)
                        if response.state == "ready" {
                            self.ready = true
                            if self.page == .expert { await self.selectedSurface.prepare() }
                            if wasBackground && self.coding.webView != nil { self.coding.reload() }
                            self.review.reload()
                            break
                        }
                    }
                }
            }
        }
    }
}
