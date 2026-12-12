import Foundation
import Combine

struct ChatMessage: Decodable, Identifiable, Sendable {
    let id: String
    let role: String
    let text: String
    let state: String
    let error: String?
    let run_id: UUID?
    let sources: [SourceReference]?
    let citation_warning: String?
}
struct SourceReference: Decodable, Sendable, Identifiable {
    var id: String { marker }
    let marker: String; let name: String; let label: String; let document_id: UUID
    let section_id: String?; let excerpt: String?
    let url: String?; let fetched_at: String?
}
func resultText(_ text: String, sources: [SourceReference]?, warning: String?) -> String {
    var value = text
    if let warning { value += "\n\nPrüfhinweis: " + warning }
    if let sources, !sources.isEmpty { value += "\n\nQuellen der verwendeten Auszüge\n" + sources.map { "[" + $0.marker + "] " + $0.name + " · " + $0.label + ($0.url.map { "\n" + $0 } ?? "") + ($0.fetched_at.map { " · Abruf: " + $0 } ?? "") }.joined(separator: "\n") }
    return value
}
struct ChatAttachment: Decodable, Identifiable, Sendable {
    let id: UUID
    let name: String
    let size: Int
    let enabled: Bool
    let document_id: UUID?
    let section_ids: [String]?
}
struct DocumentCitation: Decodable, Identifiable, Sendable {
    var id: String { marker }
    let document_id: UUID; let section_id: String; let marker: String; let label: String; let method: String
    let excerpt: String; let truncated: Bool
}
struct ChatFileContext: Decodable, Identifiable, Sendable {
    let id: UUID
    let name: String
    let excerpt: String
    let truncated: Bool
    let used_bytes: Int
    let total_bytes: Int
    let sources: [DocumentCitation]?
}
struct ChatContext: Decodable, Sendable {
    let files: [ChatFileContext]
    let history_message_ids: [String]
    let history_omitted: Int
    let summary: String
    let input_bytes: Int
}
struct ChatConversation: Decodable, Sendable {
    let id: UUID
    let title: String
    let messages: [ChatMessage]
    let is_archived: Bool
    let last_context: ChatContext?
    let model: String?
    let model_title: String?
    let workspace_id: UUID?
    let workspace_name: String?
}
struct ChatDocument: Decodable, Sendable {
    let conversation: ChatConversation
    let attachments: [ChatAttachment]
    let active_run_id: UUID?
    let active_conversation_id: UUID?
    let cursor: Int
}
private struct ChatAccepted: Decodable, Sendable { let run_id: UUID }
private struct ChatAcknowledged: Decodable, Sendable {}

@MainActor
final class ChatStream: ObservableObject {
    @Published var text = ""
    @Published var runID: UUID?
}

@MainActor
final class ChatClient: ObservableObject {
    @Published private(set) var document: ChatDocument?
    @Published private(set) var running = false
    @Published private(set) var activeRunID: UUID?
    @Published private(set) var activeConversationID: UUID?
    @Published private(set) var working = false
    @Published private(set) var readOnly = false
    let stream = ChatStream()
    private var streamText: String { get { stream.text } set { stream.text = newValue } }
    private var streamRunID: UUID? { get { stream.runID } set { if stream.runID != newValue { stream.runID = newValue } } }
    @Published var error: String?
    @Published var draft = "" {
        didSet { if let id = document?.conversation.id { UserDefaults.standard.set(draft, forKey: "chatDraft." + id.uuidString) } }
    }
    private let archive: ArchiveClient
    private var documentCursor = 0
    private var generation = 0
    var archived: Bool { readOnly || document?.conversation.is_archived == true }
    var respondingHere: Bool { running && activeConversationID == document?.conversation.id }
    var canSend: Bool { !working && !running && !archived && document != nil && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && draft.utf8.count <= 1600 }

    init(archive: ArchiveClient) {
        self.archive = archive
        archive.onChatEvent = { [weak self] event in self?.received(event) }
    }
    func ensureConversation() async {
        guard document == nil, !working else { return }
        working = true
        defer { working = false }
        if let raw = UserDefaults.standard.string(forKey: "nativeChatID"), let id = UUID(uuidString: raw) {
            let expected = generation + 1
            await open(id, restoring: true)
            guard generation == expected else { return }
        }
        if document == nil { await createAndOpen() }
    }
    func newConversation(workspaceID: UUID? = nil, path: String? = nil, excerpt: ProjectText? = nil, mapID: UUID? = nil) async {
        guard !working else { return }
        working = true
        defer { working = false }
        await createAndOpen(workspaceID: workspaceID, path: path, excerpt: excerpt, mapID: mapID)
    }
    private func createAndOpen(workspaceID: UUID? = nil, path: String? = nil, excerpt: ProjectText? = nil, mapID: UUID? = nil) async {
        guard (mapID == nil || (path == nil && excerpt == nil)), (excerpt == nil || path != nil),
              (workspaceID != nil || (path == nil && excerpt == nil && mapID == nil)) else {
            error = "Projektkontext ist unvollständig oder widersprüchlich. Bitte erneut auswählen."; return
        }
        let expected = generation
        do {
            var params: [String: WireValue] = ["model": .text(UserDefaults.standard.string(forKey: "preferredLocalModel") ?? defaultLocalModel)]
            if let workspaceID { params["workspace_id"] = .text(workspaceID.uuidString) }
            let conversation: ChatConversation = try await archive.rpc("chat_create", params: params, as: ChatConversation.self)
            guard generation == expected else { return }
            readOnly = false
            await open(conversation.id)
            if let path {
                do {
                    var attachmentParams: [String: WireValue] = ["conversation_id": .text(conversation.id.uuidString), "path": .text(path)]
                    let method: String
                    if let excerpt {
                        guard excerpt.path == path, let start = excerpt.start_line, let end = excerpt.end_line, let hash = excerpt.sha256 else {
                            throw NSError(domain: "LocalAgent", code: 1, userInfo: [NSLocalizedDescriptionKey: "Zeilenauszug unvollständig. Erneut laden; die ganze Datei wird nicht ersatzweise angehängt."])
                        }
                        attachmentParams["start_line"] = .number(start); attachmentParams["end_line"] = .number(end)
                        attachmentParams["expected_sha256"] = .text(hash); method = "chat_attach_workspace_range"
                    } else { method = "chat_attach_workspace" }
                    let _: ChatAttachment = try await archive.rpc(method, params: attachmentParams, as: ChatAttachment.self)
                    await open(conversation.id)
                } catch { self.error = "Projektchat erstellt; Datei wurde nicht hinzugefügt: " + error.localizedDescription }
            }
            if let mapID {
                do {
                    let _: ChatAttachment = try await archive.rpc("chat_attach_repo_map", params: ["conversation_id": .text(conversation.id.uuidString), "map_id": .text(mapID.uuidString)], as: ChatAttachment.self)
                    await open(conversation.id)
                } catch { self.error = "Projektchat erstellt; Übersicht nicht angehängt: " + error.localizedDescription }
            }
            archive.sync()
        } catch { self.error = error.localizedDescription }
    }
    func open(_ id: UUID, readOnly: Bool? = nil, restoring: Bool = false) async {
        generation += 1
        let current = generation
        do {
            let loaded: ChatDocument = try await archive.rpc("chat_get", params: ["conversation_id": .text(id.uuidString)], as: ChatDocument.self)
            guard generation == current else { return }
            if document?.conversation.id == id && loaded.cursor < documentCursor { return }
            let changed = document?.conversation.id != id
            if let readOnly { self.readOnly = readOnly }
            else if changed { self.readOnly = false }
            document = loaded
            documentCursor = loaded.cursor
            activeRunID = loaded.active_run_id; activeConversationID = loaded.active_conversation_id
            running = activeRunID != nil
            streamRunID = loaded.active_conversation_id == id ? loaded.active_run_id : nil
            streamText = loaded.conversation.messages.last(where: { $0.role == "assistant" && $0.run_id == streamRunID })?.text ?? ""
            if changed { draft = UserDefaults.standard.string(forKey: "chatDraft." + id.uuidString) ?? "" }
            UserDefaults.standard.set(id.uuidString, forKey: "nativeChatID")
        } catch {
            guard generation == current else { return }
            if restoring, (error as? ArchiveFailure)?.missingRecord == true { return }
            self.error = error.localizedDescription
        }
    }
    func send() async {
        guard canSend, let id = document?.conversation.id else { return }
        working = true
        defer { working = false }
        do {
            let accepted: ChatAccepted = try await archive.rpc("chat_send", params: ["conversation_id": .text(id.uuidString), "prompt": .text(draft)], as: ChatAccepted.self)
            draft = "";activeRunID = accepted.run_id;activeConversationID = id;running = true
            await open(id)
            archive.sync()
        } catch { self.error = error.localizedDescription }
    }
    func cancel() async {
        guard let id = activeRunID else { return }
        do { let _: ChatAcknowledged = try await archive.rpc("chat_cancel", params: ["run_id": .text(id.uuidString)], as: ChatAcknowledged.self) }
        catch { self.error = error.localizedDescription }
    }
    func attach(_ url: URL, to expected: UUID) async {
        guard document?.conversation.id == expected, !archived else { error = "Bitte die Datei im gewünschten Chat erneut hinzufügen."; return }
        working = true
        defer { working = false }
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        do {
            let _: ChatAttachment = try await archive.rpc("chat_attach", params: ["conversation_id": .text(expected.uuidString), "path": .text(url.path)], as: ChatAttachment.self)
            await open(expected)
        } catch { self.error = error.localizedDescription }
    }
    func linkDocument(_ documentID: UUID, sections: [String], to expected: UUID) async {
        guard document?.conversation.id == expected, !archived else { error = "Bitte einen aktiven Chat wählen."; return }
        working = true
        defer { working = false }
        do {
            let _: ChatAttachment = try await archive.rpc("chat_link_document", params: ["conversation_id": .text(expected.uuidString), "document_id": .text(documentID.uuidString), "section_ids": .strings(sections)], as: ChatAttachment.self)
            await open(expected)
        } catch { self.error = error.localizedDescription }
    }
    func selectSections(_ attachment: ChatAttachment, ids: [String]) async {
        guard let chat = document?.conversation.id, !archived else { return }
        working = true
        defer { working = false }
        do {
            let _: ChatAttachment = try await archive.rpc("chat_document_sections", params: ["conversation_id": .text(chat.uuidString), "attachment_id": .text(attachment.id.uuidString), "section_ids": .strings(ids)], as: ChatAttachment.self)
            await open(chat)
        } catch { self.error = error.localizedDescription }
    }
    func enable(_ attachment: ChatAttachment, enabled: Bool) async {
        guard let id = document?.conversation.id else { return }
        do {
            let _: ChatAttachment = try await archive.rpc("chat_attachment_enabled", params: ["conversation_id": .text(id.uuidString), "attachment_id": .text(attachment.id.uuidString), "enabled": .flag(enabled)], as: ChatAttachment.self)
            await open(id)
        } catch { self.error = error.localizedDescription }
    }
    private func received(_ event: ArchiveEvent) {
        guard let payload = event.payload else { return }
        if event.kind.hasPrefix("conversation."), let id = payload.id, document?.conversation.id == id {
            Task { await self.open(id) }
            return
        }
        if event.kind == "chat.started" {
            running = true;activeRunID = payload.run_id;activeConversationID = payload.conversation_id
        }
        if event.kind != "chat.delta" && event.kind != "chat.started" {
            if activeRunID == payload.run_id { running = false;activeRunID = nil;activeConversationID = nil }
        }
        guard document?.conversation.id == payload.conversation_id, event.seq > documentCursor else { return }
        documentCursor = event.seq
        if event.kind == "chat.delta", let delta = payload.delta {
            streamRunID = payload.run_id
            streamText += delta
        } else if let id = payload.conversation_id { Task { await self.open(id) } }
    }
}
