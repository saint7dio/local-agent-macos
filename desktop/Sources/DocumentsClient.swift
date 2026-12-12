import Foundation
import Combine
import AppKit
import UniformTypeIdentifiers

struct LibraryDocument: Decodable, Identifiable, Sendable {
    let id: UUID; let name: String; let format: String; let size: Int
    let section_count: Int; let warnings: [String]
    let source_url: String?; let fetched_at: String?
}
struct DocumentSection: Decodable, Identifiable, Sendable {
    let id: String; let label: String; let text: String; let method: String; let truncated: Bool
}
struct DocumentPage: Decodable, Sendable {
    let document: LibraryDocument; let sections: [DocumentSection]; let has_more: Bool; let total: Int
}
struct DocumentResult: Decodable, Identifiable, Sendable {
    let id: UUID; let title: String; let format: String; let size: Int; let warnings: [String]
}
struct ResultPage: Decodable, Sendable { let result: DocumentResult; let preview: String }
private struct LibraryList: Decodable, Sendable { let items: [LibraryDocument]; let has_more: Bool }
private struct ResultList: Decodable, Sendable { let items: [DocumentResult] }
private struct ExportedResult: Decodable, Sendable { let state: String; let name: String }

@MainActor
final class DocumentsClient: ObservableObject {
    @Published private(set) var items: [LibraryDocument] = []
    @Published private(set) var results: [DocumentResult] = []
    @Published private(set) var preview: DocumentPage?
    @Published private(set) var activeResult: ResultPage?
    @Published private(set) var working = false
    @Published private(set) var status = ""
    @Published private(set) var hasMore = false
    @Published var showResults = UserDefaults.standard.bool(forKey: "libraryShowResults") {
        didSet { UserDefaults.standard.set(showResults, forKey: "libraryShowResults") }
    }
    @Published var selectedSections = Set<String>()
    @Published var error: String?
    private let archive: ArchiveClient
    let webSources: WebSourcesClient
    private var generation = 0
    private var resultGeneration = 0
    private var refreshTask: Task<Void,Never>?
    static var types: [UTType] { [.text, .sourceCode, .json, .pdf, UTType(filenameExtension: "docx") ?? .data, UTType(filenameExtension: "xlsx") ?? .data] }

    init(archive: ArchiveClient) {
        self.archive = archive
        self.webSources = WebSourcesClient(archive: archive)
        archive.onDocumentEvent = { [weak self] in
            self?.refreshTask?.cancel()
            self?.refreshTask = Task { [weak self] in
                do { try await Task.sleep(for: .milliseconds(80)) } catch { return }
                await self?.refresh()
            }
        }
    }
    deinit { refreshTask?.cancel() }
    func refresh() async {
        do {
            let list = try await archive.rpc("document_list", as: LibraryList.self)
            items = list.items; hasMore = list.has_more
            let created = try await archive.rpc("document_results", as: ResultList.self)
            results = created.items
            if preview == nil, let raw = UserDefaults.standard.string(forKey: "libraryDocumentID"), let id = UUID(uuidString: raw) { await open(id) }
            if activeResult == nil, let raw = UserDefaults.standard.string(forKey: "libraryResultID"), let id = UUID(uuidString: raw) { await openResult(id) }
        } catch { self.error = error.localizedDescription }
    }
    func more() async {
        do {
            let list = try await archive.rpc("document_list", params: ["offset": .number(items.count)], as: LibraryList.self)
            items += list.items; hasMore = list.has_more
        } catch { self.error = error.localizedDescription }
    }
    func importURLs(_ urls: [URL]) async {
        guard !working else { error = "Eine Datei wird bereits verarbeitet. Bitte kurz warten."; return }
        working = true; showResults = false
        defer { working = false; status = "" }
        for url in urls.prefix(8) {
            guard url.isFileURL else { error = "Bitte eine lokale Datei wählen."; continue }
            status = url.lastPathComponent + " wird lokal ausgelesen …"
            let access = url.startAccessingSecurityScopedResource()
            do {
                let imported = try await archive.rpc("document_import", params: ["path": .text(url.path)], as: LibraryDocument.self)
                await open(imported.id)
            } catch { self.error = error.localizedDescription }
            if access { url.stopAccessingSecurityScopedResource() }
        }
        await refresh()
    }
    func open(_ id: UUID, query: String = "", more: Bool = false) async {
        generation += 1
        let expected = generation
        let old = preview
        if old?.document.id != id { selectedSections = [] }
        do {
            let value = try await archive.rpc("document_get", params: ["document_id": .text(id.uuidString), "query": .text(query), "offset": .number(more ? old?.sections.count ?? 0 : 0)], as: DocumentPage.self)
            guard expected == generation else { return }
            preview = DocumentPage(document: value.document, sections: more ? (old?.sections ?? []) + value.sections : value.sections, has_more: value.has_more, total: value.total)
            UserDefaults.standard.set(id.uuidString, forKey: "libraryDocumentID")
        } catch { if expected == generation { self.error = error.localizedDescription } }
    }
    func prepare(title: String, content: String, format: String) async -> Bool {
        guard !working else { return false }
        working = true; status = "Ergebnisdatei wird lokal vorbereitet …"
        defer { working = false; status = "" }
        do {
            let result = try await archive.rpc("document_prepare_result", params: ["title": .text(title), "content": .text(content), "format": .text(format)], as: DocumentResult.self)
            await openResult(result.id); showResults = true; await refresh(); return activeResult?.result.id == result.id
        } catch { self.error = error.localizedDescription; return false }
    }
    func openResult(_ id: UUID) async {
        resultGeneration += 1
        let expected = resultGeneration
        do {
            let value = try await archive.rpc("document_result", params: ["result_id": .text(id.uuidString)], as: ResultPage.self)
            if expected == resultGeneration { activeResult = value; UserDefaults.standard.set(id.uuidString, forKey: "libraryResultID") }
        }
        catch { self.error = error.localizedDescription }
    }
    func save(_ result: DocumentResult) {
        guard !working else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [UTType(filenameExtension: result.format) ?? .data]
        panel.canCreateDirectories = true
        let title = result.title.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-").trimmingCharacters(in: .whitespacesAndNewlines)
        panel.nameFieldStringValue = (title.isEmpty || title.hasPrefix(".") ? "Ergebnis" : title) + "." + result.format
        panel.message = "Neue Datei speichern. Vorhandene Dateien werden vom Backend nicht überschrieben; wähle bei Bedarf einen neuen Namen."
        panel.begin { [weak self] response in
            guard response == .OK, let url = panel.url else { return }
            Task { @MainActor in await self?.export(result, to: url) }
        }
    }
    private func export(_ result: DocumentResult, to url: URL) async {
        guard !working else { return }
        working = true; status = "Ergebnis wird gespeichert …"
        defer { working = false }
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        do {
            let exported = try await archive.rpc("document_export", params: ["result_id": .text(result.id.uuidString), "destination": .text(url.path), "confirmed": .flag(true)], as: ExportedResult.self)
            status = exported.state == "exported" ? "Gespeichert: " + exported.name : "Speicherstatus prüfen."
        } catch { status = ""; self.error = error.localizedDescription }
    }
}

@MainActor
func localDropURLs(_ providers: [NSItemProvider]) async -> [URL] {
    var values: [URL] = []
    for provider in providers.prefix(8) {
        let url: URL? = await withCheckedContinuation { continuation in
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                let value: URL?
                if let url = item as? URL { value = url }
                else if let data = item as? Data { value = URL(dataRepresentation: data, relativeTo: nil) }
                else { value = nil }
                continuation.resume(returning: value?.isFileURL == true ? value : nil)
            }
        }
        if let url { values.append(url) }
    }
    return values
}
