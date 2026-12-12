import Foundation
import Darwin

enum WorkspacePage: String { case newTask, history, expert, chat, projects, tasks, files, models, codex }

struct RunRecord: Decodable, Identifiable, Sendable {
    let version: Int
    let id: UUID
    let task: String
    let kind: String
    let started_at: String
    let finished_at: String?
    let stage: String
    let result: String?
    let response: String
    let diff: String
    let agent_finished: Bool?
    let test_result: String?
    let exit_code: Int?
    var title: String {
        let line = task.split(separator: "\n").first.map(String.init) ?? "Auftrag"
        return line.count > 36 ? String(line.prefix(36)) + "…" : line
    }
    var date: Date {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: started_at) ?? .distantPast
    }
    var outcome: String {
        switch result {
        case "passed": return kind == "tests" ? "Tests bestanden" : "Auftrag abgeschlossen"
        case "failed": return "Prüfung fehlgeschlagen"
        case "timeout": return "Zeitlimit erreicht"
        case "error": return "Auftrag unterbrochen"
        default: return "In Bearbeitung"
        }
    }
    var valid: Bool {
        version == 1 && ["job", "tests"].contains(kind) &&
        ["preparing", "coding", "testing", "restoring", "finished"].contains(stage) &&
        (result == nil || ["passed", "failed", "timeout", "error"].contains(result!)) &&
        (test_result == nil || ["passed", "failed"].contains(test_result!)) &&
        task.utf8.count <= 16384 && response.count <= 65536 && diff.count <= 65536 && date != .distantPast
    }
    static func read(from url: URL) -> RunRecord? {
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { return nil }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var metadata = stat()
        guard fstat(fd, &metadata) == 0, (metadata.st_mode & S_IFMT) == S_IFREG,
              metadata.st_size <= 1048576,
              let data = try? handle.read(upToCount: 1048577), data.count <= 1048576,
              let record = try? JSONDecoder().decode(Self.self, from: data), record.valid,
              url.deletingPathExtension().lastPathComponent.lowercased() == record.id.uuidString.lowercased() else { return nil }
        return record
    }
}
