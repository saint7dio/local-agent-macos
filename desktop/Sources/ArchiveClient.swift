import Foundation
import Combine
import CryptoKit
import Darwin

enum WireValue: Encodable, Sendable {
    case text(String), number(Int), flag(Bool), strings([String]), groups([[String]])
    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .text(let value): try container.encode(value)
        case .number(let value): try container.encode(value)
        case .flag(let value): try container.encode(value)
        case .strings(let value): try container.encode(value)
        case .groups(let value): try container.encode(value)
        }
    }
}

struct ArchiveSummary: Decodable, Identifiable, Sendable, Equatable {
    let id: UUID
    let kind: String
    let mode: String?
    let run_id: UUID
    let conversation_id: UUID
    let title: String
    let created_at: String
    let state: String
    let is_archived: Bool
    let run_is_archived: Bool?
    let conversation_is_archived: Bool
    let effective_is_archived: Bool
    let can_archive: Bool
    var archived: Bool { is_archived || conversation_is_archived }
    var date: Date {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: created_at) ?? ISO8601DateFormatter().date(from: created_at) ?? .distantPast
    }
    var outcome: String {
        switch state {
        case "completed": return mode == "task" ? "Schritte bearbeitet · Ziel ungeprüft" : mode == "chat" ? "Antwort abgeschlossen" : "Abgeschlossen"
        case "queued": return "In der Warteschlange"
        case "awaiting_approval": return "Plan wartet auf Freigabe"
        case "paused": return "Pausiert"
        case "pausing": return "Pause nach diesem Schritt"
        case "cancelling": return "Wird abgebrochen"
        case "idle": return "Noch keine Nachrichten"
        case "failed": return "Fehlgeschlagen"
        case "interrupted": return "Unterbrochen · Ergebnis offen"
        case "cancelled": return "Abgebrochen"
        case "budget_exceeded": return mode == "chat" ? "Antwortlimit erreicht" : "Zeitlimit erreicht"
        case "running": return "In Bearbeitung"
        default: return "Status unbekannt"
        }
    }
}

struct ArchivePage: Decodable, Sendable { let items: [ArchiveSummary]; let has_more: Bool }
struct ArchiveDetail: Decodable, Sendable {
    let record: RunRecord
    let run_id: UUID
    let conversation_id: UUID
    let is_archived: Bool
    let conversation_is_archived: Bool
    let can_archive: Bool
    var archived: Bool { is_archived || conversation_is_archived }
}
private struct ArchiveInfo: Decodable, Sendable { let backend_root: String; let `protocol`: Int }
private struct EmptyResult: Decodable, Sendable {}
private struct RPCRequest: Encodable, Sendable {
    let version = 1
    let type = "request"
    let id: String
    let method: String
    let params: [String: WireValue]
}
private struct RPCResponse<Value: Decodable & Sendable>: Decodable, Sendable {
    let version: Int
    let type: String
    let id: String?
    let ok: Bool
    let result: Value?
    let error: String?
}
struct ChatEventPayload: Decodable, Sendable {
    let id: UUID?
    let conversation_id: UUID?
    let run_id: UUID?
    let delta: String?
    let step_id: UUID?
}
struct ArchiveEvent: Decodable, Sendable {
    let version: Int; let type: String; let seq: Int; let kind: String
    let payload: ChatEventPayload?
}

enum ArchiveFailure: LocalizedError {
    case unavailable, invalid, denied, remote(String)
    var missingRecord: Bool {
        if case .remote("Datensatz nicht gefunden.") = self { return true }
        return false
    }
    var errorDescription: String? {
        switch self {
        case .unavailable: return "Der Archivdienst ist nicht erreichbar. Bitte erneut verbinden."
        case .invalid: return "Der Archivdienst hat eine ungültige Antwort geliefert."
        case .remote(let message): return message
        case .denied: return "Die Aktion ist nicht möglich. Laufende Aufträge müssen zuerst beendet sein."
        }
    }
}

/// One connection is owned by one background task. Cancellation only shuts down
/// its descriptor; close happens at deinit, preventing descriptor-reuse races.
private final class ArchiveSocket: @unchecked Sendable {
    private var fd: Int32
    private var pending = Data()
    private let maximum = 1_048_576
    init(path: String, timeoutSeconds: Int = 2) throws {
        fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw ArchiveFailure.unavailable }
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8) + [0]
        let capacity = MemoryLayout.size(ofValue: address.sun_path)
        guard bytes.count <= capacity else { Darwin.close(fd); fd = -1; throw ArchiveFailure.invalid }
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes + Array(repeating: 0, count: capacity - bytes.count)) }
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        var timeout = timeval(tv_sec: timeoutSeconds, tv_usec: 0)
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &yes, socklen_t(MemoryLayout<Int32>.size))
        let result = withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        guard result == 0 else { Darwin.close(fd); fd = -1; throw ArchiveFailure.unavailable }
        var user: uid_t = 0
        var group: gid_t = 0
        guard getpeereid(fd, &user, &group) == 0, user == getuid() else { Darwin.close(fd); fd = -1; throw ArchiveFailure.unavailable }
    }
    deinit { if fd >= 0 { Darwin.close(fd) } }
    func stop() { Darwin.shutdown(fd, SHUT_RDWR) }
    func send(_ data: Data) throws {
        guard data.count < maximum else { throw ArchiveFailure.invalid }
        var bytes = data; bytes.append(10)
        try bytes.withUnsafeBytes { buffer in
            var sent = 0
            while sent < buffer.count {
                let count = Darwin.write(fd, buffer.baseAddress!.advanced(by: sent), buffer.count - sent)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw ArchiveFailure.unavailable }
                sent += count
            }
        }
    }
    func line(stream: Bool = false) throws -> Data {
        while !Task.isCancelled {
            if let end = pending.firstIndex(of: 10) {
                guard end + 1 <= maximum else { throw ArchiveFailure.invalid }
                let line = Data(pending[..<end]); pending.removeSubrange(...end)
                return line
            }
            guard pending.count <= maximum else { throw ArchiveFailure.invalid }
            var bytes = [UInt8](repeating: 0, count: 65536)
            let count = Darwin.read(fd, &bytes, bytes.count)
            if count < 0 && errno == EINTR { continue }
            if count < 0 && stream && (errno == EAGAIN || errno == EWOULDBLOCK) { continue }
            guard count > 0 else { throw ArchiveFailure.unavailable }
            pending.append(contentsOf: bytes.prefix(count))
        }
        throw CancellationError()
    }
}

@MainActor
final class ArchiveClient: ObservableObject {
    @Published private(set) var connected = false
    @Published private(set) var working = false
    @Published private(set) var active: [ArchiveSummary] = []
    @Published private(set) var rows: [ArchiveSummary] = []
    @Published private(set) var detail: ArchiveDetail?
    @Published private(set) var hasMore = false
    @Published var message: String?
    @Published var archived = false
    @Published var kind = "run"
    @Published var query = ""
    var onChatEvent: ((ArchiveEvent) -> Void)?
    var onTaskEvent: ((ArchiveEvent) -> Void)?
    var onDocumentEvent: (() -> Void)?
    let backendRoot: URL
    let dataRoot: URL
    private var stream: Task<Void, Never>?
    private var cursor = 0
    private var generation = 0
    private var detailGeneration = 0
    private var limit = 20
    private var reconnecting = false
    private var pendingRefresh: Task<Void, Never>?
    var socketPath: String { dataRoot.appendingPathComponent("agent.sock").path }

    init(root: URL) {
        backendRoot = root
        let digest = SHA256.hash(data: Data(root.path.utf8)).prefix(6).map { String(format: "%02x", $0) }.joined()
        dataRoot = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Local Agent Archive/" + digest)
    }
    deinit { stream?.cancel(); pendingRefresh?.cancel() }

    nonisolated private static func call<Value: Decodable & Sendable>(_ method: String, params: [String: WireValue], path: String, as type: Value.Type) throws -> Value {
        let connection = try ArchiveSocket(path: path, timeoutSeconds: ["task_context_preview", "task_approve"].contains(method) ? 10 : method == "web_source_fetch" ? 35 : method == "codex_diagnostics" ? 60 : method.hasPrefix("codex_") || method.hasPrefix("practice_") ? 30 : method.hasPrefix("workspace_") || method.hasPrefix("document_") || method == "chat_attach" ? 180 : (method.hasPrefix("model_") ? 10 : 2))
        let request = RPCRequest(id: UUID().uuidString, method: method, params: params)
        try connection.send(JSONEncoder().encode(request))
        let response = try JSONDecoder().decode(RPCResponse<Value>.self, from: connection.line())
        guard response.version == 1, response.type == "response", response.id == request.id else { throw ArchiveFailure.invalid }
        guard response.ok else { throw ArchiveFailure.remote(response.error ?? "Aktion konnte nicht ausgeführt werden.") }
        guard let value = response.result else { throw ArchiveFailure.invalid }
        return value
    }
    func rpc<Value: Decodable & Sendable>(_ method: String, params: [String: WireValue] = [:], as type: Value.Type) async throws -> Value {
        let path = socketPath
        return try await Task.detached(priority: .utility) { try Self.call(method, params: params, path: path, as: type) }.value
    }
    func start() async {
        guard !reconnecting else { return }
        reconnecting = true
        defer { reconnecting = false }
        do {
            do {
                let _: ArchiveInfo = try await rpc("desktop_info", as: ArchiveInfo.self)
            } catch {
                try FileManager.default.createDirectory(at: dataRoot, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                let process = Process()
                process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                process.arguments = [backendRoot.appendingPathComponent("scripts/archive_service.py").path, "--data", dataRoot.path, "--legacy-root", backendRoot.path]
                process.environment = ["PATH":"/usr/bin:/bin:/usr/sbin:/sbin", "LANG":"en_US.UTF-8", "PYTHONDONTWRITEBYTECODE":"1"]
                process.currentDirectoryURL = backendRoot
                process.standardInput = FileHandle.nullDevice
                process.standardOutput = FileHandle.nullDevice
                process.standardError = FileHandle.nullDevice
                try process.run()
                for _ in 0..<30 {
                    try await Task.sleep(for: .milliseconds(100))
                    if (try? await rpc("desktop_info", as: ArchiveInfo.self)) != nil { break }
                }
            }
            let info: ArchiveInfo = try await rpc("desktop_info", as: ArchiveInfo.self)
            guard info.backend_root == backendRoot.path, info.protocol == 1 else { throw ArchiveFailure.invalid }
            connected = true; message = nil
            await refresh()
            subscribe()
        } catch { connected = false; message = error.localizedDescription }
    }
    func sync() {
        pendingRefresh?.cancel()
        pendingRefresh = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(80))
            guard !Task.isCancelled else { return }
            await self?.refresh()
        }
    }
    func refresh(reset: Bool = false) async {
        if reset { limit = 20 }
        generation += 1
        let current = generation
        do {
            let activePage: ArchivePage = try await rpc("desktop_list", params: ["kind": .text("conversation"), "limit": .number(20)], as: ArchivePage.self)
            let history: ArchivePage = try await rpc("desktop_list", params: ["kind": .text(kind), "archived": .flag(archived), "query": .text(query), "limit": .number(limit)], as: ArchivePage.self)
            guard current == generation else { return }
            applySummaries(active: activePage.items.filter { $0.mode == "chat" || $0.run_is_archived != true },
                           rows: history.items, hasMore: history.has_more)
            if let selected = detail {
                let loaded: ArchiveDetail = try await rpc("desktop_get", params: ["run_id": .text(selected.run_id.uuidString)], as: ArchiveDetail.self)
                if current == generation && detail?.run_id == selected.run_id { detail = loaded }
            }
        } catch { if current == generation { message = error.localizedDescription; connected = false } }
    }
    // Polling and tool events often return identical summaries. Publishing them
    // again invalidates the entire app through its archive observation bridge.
    func applySummaries(active nextActive: [ArchiveSummary], rows nextRows: [ArchiveSummary], hasMore nextHasMore: Bool) {
        if active != nextActive { active = nextActive }
        if rows != nextRows { rows = nextRows }
        if hasMore != nextHasMore { hasMore = nextHasMore }
        if !connected { connected = true }
        if message != nil { message = nil }
    }
    func more() async { limit = min(limit + 20, 200); await refresh() }
    func load(_ row: ArchiveSummary) async { await loadRun(row.run_id) }
    func loadRun(_ id: UUID, restoring: Bool = false) async {
        detailGeneration += 1
        let current = detailGeneration
        do {
            let loaded: ArchiveDetail = try await rpc("desktop_get", params: ["run_id": .text(id.uuidString)], as: ArchiveDetail.self)
            if current == detailGeneration { detail = loaded }
        } catch {
            guard current == detailGeneration else { return }
            if restoring, (error as? ArchiveFailure)?.missingRecord == true { return }
            message = error.localizedDescription
        }
    }
    func action(_ row: ArchiveSummary, restore: Bool) async -> Bool {
        guard !working else { return false }
        working = true
        defer { working = false }
        do {
            let method = (restore ? "restore_" : "archive_") + row.kind
            let key = row.kind == "run" ? "run_id" : "conversation_id"
            let _: EmptyResult = try await rpc(method, params: [key: .text(row.id.uuidString)], as: EmptyResult.self)
            await refresh()
            return true
        } catch { message = error.localizedDescription; return false }
    }
    private func subscribe() {
        stream?.cancel()
        let path = socketPath, after = cursor
        stream = Task.detached(priority: .utility) { [weak self] in
            do {
                let socket = try ArchiveSocket(path: path)
                try await withTaskCancellationHandler {
                    let request = RPCRequest(id: UUID().uuidString, method: "subscribe", params: ["after": .number(after)])
                    try socket.send(JSONEncoder().encode(request))
                    let ack = try JSONDecoder().decode(RPCResponse<EmptyResult>.self, from: socket.line())
                    guard ack.version == 1, ack.type == "response", ack.id == request.id, ack.ok else { throw ArchiveFailure.invalid }
                    while !Task.isCancelled {
                        let event = try JSONDecoder().decode(ArchiveEvent.self, from: socket.line(stream: true))
                        guard event.version == 1, event.type == "event" else { throw ArchiveFailure.invalid }
                        await self?.received(event)
                    }
                } onCancel: { socket.stop() }
            } catch {
                if !Task.isCancelled { await self?.disconnected() }
            }
        }
    }
    private func received(_ event: ArchiveEvent) {
        guard event.seq > cursor else { return }
        cursor = event.seq
        if event.kind.hasPrefix("chat.") || event.kind.hasPrefix("conversation.") { onChatEvent?(event) }
        if event.kind.hasPrefix("document.") { onDocumentEvent?() }
        if event.kind.hasPrefix("workflow.") || event.kind.hasPrefix("task.") || event.kind.hasPrefix("run.") || event.kind.hasPrefix("conversation.") { onTaskEvent?(event) }
        if event.kind != "chat.delta" && event.kind != "task.delta" { sync() }
    }
    private func disconnected() async {
        connected = false; message = "Verbindung zum Archivdienst unterbrochen; wird erneut aufgebaut …"
        try? await Task.sleep(for: .seconds(1))
        guard !Task.isCancelled else { return }
        await start()
    }
}
