import Foundation
import Combine

struct ProjectStats: Decodable, Sendable {
    let included: Int
    let excluded: Int
    let copy_bytes: Int
    let context_bytes: Int
    let tracked_excluded: Int
}
struct ProjectPermissions: Decodable, Sendable {
    let read_copy: Bool
    let write_copy: Bool
    let execute: Bool
    let write_source: Bool
}
struct ProjectRecord: Decodable, Identifiable, Sendable {
    let id: UUID
    let name: String
    let source: String
    let path: String
    let is_git: Bool
    let stats: ProjectStats
    let permissions: ProjectPermissions
    let practice: PracticeProvenance?
}
struct ProjectFile: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String
    let excluded: Bool
    let reason: String
    let size: Int
    let directory: Bool
}
struct ProjectPreview: Decodable, Identifiable, Sendable {
    var id: String { ticket }
    let ticket: String
    let name: String
    let source: String
    let is_git: Bool
    let stats: ProjectStats
    let items: [ProjectFile]
    let has_more: Bool
    let total: Int
}
private struct ProjectList: Decodable, Sendable { let items: [ProjectRecord] }
private struct ProjectFiles: Decodable, Sendable { let items: [ProjectFile]; let has_more: Bool; let total: Int }
struct ProjectText: Decodable, Sendable {
    let path: String
    let text: String
    let truncated: Bool
    let total_bytes: Int
    let shown_bytes: Int
    let start_line: Int?
    let end_line: Int?
    let total_lines: Int?
    let sha256: String?
}

struct ProjectActivityItem: Decodable, Identifiable, Sendable {
    let id: UUID; let title: String; let state: String; let model: String?; let model_title: String?; let coding: Bool
}
struct ProjectActivity: Decodable, Sendable {
    let workspace_id: UUID; let chats: [ProjectActivityItem]; let runs: [ProjectActivityItem]; let has_more: Bool
}

@MainActor
final class ProjectClient: ObservableObject {
    @Published private(set) var contentSearch: ProjectContentSearch?
    @Published private(set) var searchingContent = false
    private var contentGeneration = 0
    @Published private(set) var activity: ProjectActivity?
    @Published private(set) var projects: [ProjectRecord] = []
    @Published private(set) var selected: ProjectRecord?
    @Published private(set) var files: [ProjectFile] = []
    @Published private(set) var text: ProjectText?
    @Published private(set) var hasMore = false
    @Published private(set) var working = false
    @Published private(set) var status = ""
    @Published var preview: ProjectPreview?
    @Published var error: String?
    private let archive: ArchiveClient
    let repoMaps: RepoMapClient
    private var generation = 0
    private var textGeneration = 0
    private var activityGeneration = 0
    private var query = ""
    init(archive: ArchiveClient) { self.archive = archive; self.repoMaps = RepoMapClient(archive: archive) }

    func refresh() async {
        do {
            let result = try await archive.rpc("workspace_list", as: ProjectList.self)
            projects = result.items
            if let selected, !projects.contains(where: { $0.id == selected.id }) { projects.append(selected) }
            if selected == nil, let raw = UserDefaults.standard.string(forKey: "projectID"), let id = UUID(uuidString: raw) {
                if let project = projects.first(where: { $0.id == id }) { await select(project) }
                else { await open(id, restoring: true) }
            }
        } catch { self.error = error.localizedDescription }
    }
    func inspect(_ path: String) async {
        guard !working else { return }
        working = true; status = "Dateiliste und Ausschlüsse werden geprüft …"
        defer { working = false; status = "" }
        do { preview = try await archive.rpc("workspace_inspect", params: ["path": .text(path)], as: ProjectPreview.self) }
        catch { self.error = error.localizedDescription }
    }
    func create(_ value: ProjectPreview) async {
        guard !working else { return }
        working = true; status = "Separate Projektkopie wird erstellt …"
        defer { working = false; status = "" }
        do {
            let project = try await archive.rpc("workspace_create", params: ["ticket": .text(value.ticket), "confirmed": .flag(true)], as: ProjectRecord.self)
            preview = nil
            await refresh()
            if !projects.contains(where: { $0.id == project.id }) { projects.append(project) }
            await select(project)
        } catch { self.error = error.localizedDescription; preview = nil }
    }
    func open(_ id: UUID, restoring: Bool = false) async {
        do {
            let project = try await archive.rpc("workspace_get", params: ["workspace_id": .text(id.uuidString)], as: ProjectRecord.self)
            if !projects.contains(where: { $0.id == id }) { projects.append(project) }
            await select(project)
        } catch {
            if restoring, (error as? ArchiveFailure)?.missingRecord == true { return }
            self.error = error.localizedDescription
        }
    }
    func practicePreview() async throws -> PracticePreview {
        try await archive.rpc("practice_preview", as: PracticePreview.self)
    }
    func preparePractice(_ preview: PracticePreview) async throws -> PreparedPractice {
        guard !working else { throw ArchiveFailure.invalid }
        working = true; status = "Frische Übungsdateien und Projektkopie anlegen …"
        defer { working = false; status = "" }
        let value = try await archive.rpc("practice_prepare", params: ["ticket": .text(preview.ticket.uuidString), "confirmed": .flag(true)], as: PreparedPractice.self)
        guard value.supported else { throw ArchiveFailure.invalid }
        await refresh()
        if !projects.contains(where: { $0.id == value.workspace.id }) { projects.append(value.workspace) }
        await select(value.workspace)
        return value
    }
    func select(_ project: ProjectRecord) async {
        generation += 1; textGeneration += 1; contentGeneration += 1
        contentSearch = nil; searchingContent = false
        activityGeneration += 1
        selected = project; activity = nil; text = nil; files = []; query = ""
        UserDefaults.standard.set(project.id.uuidString, forKey: "projectID")
        await search(""); await refreshActivity()
    }
    func refreshActivity(more: Bool = false) async {
        guard let project = selected else { return }
        activityGeneration += 1
        let expected = activityGeneration
        let previous = activity
        do {
            let offset = more ? max(activity?.chats.count ?? 0, activity?.runs.count ?? 0) : 0
            let value = try await archive.rpc("project_activity", params: ["workspace_id": .text(project.id.uuidString), "offset": .number(offset)], as: ProjectActivity.self)
            guard expected == activityGeneration, selected?.id == project.id else { return }
            activity = ProjectActivity(workspace_id: value.workspace_id, chats: (more ? previous?.chats ?? [] : []) + value.chats, runs: (more ? previous?.runs ?? [] : []) + value.runs, has_more: value.has_more)
        } catch { self.error = error.localizedDescription }
    }
    func search(_ value: String) async {
        guard let project = selected else { return }
        generation += 1
        let expected = generation
        query = String(value.prefix(256))
        do {
            let page = try await archive.rpc("workspace_files", params: ["workspace_id": .text(project.id.uuidString), "query": .text(query), "limit": .number(100)], as: ProjectFiles.self)
            guard generation == expected else { return }
            files = page.items; hasMore = page.has_more
        } catch { if generation == expected { self.error = error.localizedDescription } }
    }
    func more() async {
        guard let project = selected else { return }
        let expected = generation, offset = files.count
        do {
            let page = try await archive.rpc("workspace_files", params: ["workspace_id": .text(project.id.uuidString), "query": .text(query), "offset": .number(offset), "limit": .number(100)], as: ProjectFiles.self)
            guard generation == expected, files.count == offset else { return }
            files += page.items; hasMore = page.has_more
        } catch { self.error = error.localizedDescription }
    }
    func searchContents(_ query: String) async {
        guard let project = selected else { return }
        contentGeneration += 1
        let expected = contentGeneration
        searchingContent = true; contentSearch = nil; error = nil
        defer { if expected == contentGeneration { searchingContent = false } }
        do {
            let result: ProjectContentSearch = try await archive.rpc("workspace_search_content", params: ["workspace_id": .text(project.id.uuidString), "query": .text(query)], as: ProjectContentSearch.self)
            if expected == contentGeneration, selected?.id == project.id { contentSearch = result }
        } catch { if expected == contentGeneration { self.error = error.localizedDescription } }
    }
    func readRange(path: String, start: Int, end: Int) async {
        guard let project = selected else { return }
        textGeneration += 1
        let expected = textGeneration
        do {
            let result: ProjectText = try await archive.rpc("workspace_read_range", params: ["workspace_id": .text(project.id.uuidString), "path": .text(path), "start_line": .number(start), "end_line": .number(end)], as: ProjectText.self)
            if expected == textGeneration, selected?.id == project.id { text = result }
        } catch { if expected == textGeneration { self.error = error.localizedDescription } }
    }
    func read(_ file: ProjectFile) async {
        guard let project = selected, !file.excluded else { return }
        textGeneration += 1
        let expected = textGeneration
        do {
            let result = try await archive.rpc("workspace_read", params: ["workspace_id": .text(project.id.uuidString), "path": .text(file.path)], as: ProjectText.self)
            if textGeneration == expected { text = result }
        } catch { if textGeneration == expected { self.error = error.localizedDescription } }
    }
    func editorPreview(_ request: EditorRequest) async throws -> EditorPreview {
        var params: [String: WireValue] = ["workspace_id": .text(request.project.id.uuidString)]
        if let path = request.path { params["path"] = .text(path) }
        return try await archive.rpc("workspace_editor_preview", params: params, as: EditorPreview.self)
    }
    func openEditor(_ request: EditorRequest) async throws -> EditorLaunch {
        guard !working, selected?.id == request.project.id else {
            throw NSError(domain: "LocalAgent", code: 1, userInfo: [NSLocalizedDescriptionKey: "Projektwechsel oder laufende Anfrage. Übergabe erneut prüfen."])
        }
        working = true; status = "Projektkopie an VS Code übergeben …"
        defer { working = false; status = "" }
        var params: [String: WireValue] = ["workspace_id": .text(request.project.id.uuidString), "confirmed": .flag(true)]
        if let path = request.path { params["path"] = .text(path) }
        return try await archive.rpc("workspace_editor_open", params: params, as: EditorLaunch.self)
    }
}
