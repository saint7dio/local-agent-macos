import SwiftUI
import Combine

struct CodexReadiness: Decodable, Sendable {
    let found: Bool; let signature_verified: Bool; let cli_version: String?
    let restricted_reads: Bool; let protocol_compatible: Bool; let execution_available: Bool
    let authentication_checked: Bool; let cloud_contacted: Bool; let message: String
}
struct CodexSource: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let text: String; let bytes: Int; let total_bytes: Int
    let truncated: Bool; let sha256: String
}
struct CodexPacket: Decodable, Sendable {
    let recipient: String; let project_name: String; let prompt: String; let sources: [CodexSource]
}
struct CodexHandoff: Decodable, Sendable {
    let id: UUID; let title: String; let workspace_id: UUID; let created_at: String
    let context_bytes: Int; let payload_bytes: Int; let packet_sha256: String
    let transmitted: Bool; let is_archived: Bool; let notice: String; let packet: CodexPacket
}
struct CodexHandoffSummary: Decodable, Identifiable, Sendable {
    let id: UUID; let title: String; let context_bytes: Int; let is_archived: Bool
}
private struct CodexHandoffList: Decodable, Sendable { let items: [CodexHandoffSummary]; let has_more: Bool }

@MainActor
final class CodexClient: ObservableObject {
    @Published private(set) var readiness: CodexReadiness?
    @Published private(set) var document: CodexHandoff?
    @Published private(set) var items: [CodexHandoffSummary] = []
    @Published private(set) var hasMore = false
    @Published private(set) var working = false
    @Published var error: String?
    private let archive: ArchiveClient
    private var listGeneration = 0
    private var documentGeneration = 0
    init(archive: ArchiveClient) { self.archive = archive }

    func diagnose() async {
        guard !working else { return }
        working = true; error = nil
        defer { working = false }
        do { readiness = try await archive.rpc("codex_diagnostics", as: CodexReadiness.self) }
        catch { self.error = error.localizedDescription }
    }
    func refresh(archived: Bool, more: Bool = false) async {
        listGeneration += 1
        let generation = listGeneration, previous = items
        let offset = more ? previous.count : 0
        do {
            let value: CodexHandoffList = try await archive.rpc("codex_handoff_list", params: ["archived": .flag(archived), "offset": .number(offset)], as: CodexHandoffList.self)
            guard generation == listGeneration else { return }
            items = (more ? previous : []) + value.items; hasMore = value.has_more
        } catch { if generation == listGeneration { self.error = error.localizedDescription } }
    }
    func prepare(workspace: UUID, paths: [String], prompt: String, archived: Bool) async {
        guard !working else { return }
        working = true; error = nil; documentGeneration += 1
        defer { working = false }
        do {
            document = try await archive.rpc("codex_handoff_prepare", params: ["workspace_id": .text(workspace.uuidString), "paths": .strings(paths.sorted()), "prompt": .text(prompt)], as: CodexHandoff.self)
            await refresh(archived: archived)
        } catch { self.error = error.localizedDescription }
    }
    func open(_ id: UUID) async {
        documentGeneration += 1
        let generation = documentGeneration
        do {
            let value: CodexHandoff = try await archive.rpc("codex_handoff_get", params: ["handoff_id": .text(id.uuidString)], as: CodexHandoff.self)
            if generation == documentGeneration { document = value }
        } catch { if generation == documentGeneration { self.error = error.localizedDescription } }
    }
    func setArchive(_ value: CodexHandoff, restore: Bool, showArchived: Bool) async {
        guard !working else { return }
        working = true; error = nil; documentGeneration += 1
        defer { working = false }
        do {
            document = try await archive.rpc(restore ? "codex_handoff_restore" : "codex_handoff_archive", params: ["handoff_id": .text(value.id.uuidString)], as: CodexHandoff.self)
            await refresh(archived: showArchived)
        } catch { self.error = error.localizedDescription }
    }
}

struct CodexHandoffView: View {
    @ObservedObject var client: CodexClient
    @ObservedObject var projects: ProjectClient
    let connected: Bool
    @State private var prompt = ""
    @State private var paths: Set<String> = []
    @State private var search = ""
    @State private var archived = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                readinessPanel
                if let error = client.error { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
                VStack(alignment: .leading, spacing: 12) {
                    Text("Übergabe zuerst prüfen").font(.title2).fontWeight(.semibold)
                    Text("Hier bereitest du eine lokale Vorschau vor. Es wird noch nichts an Codex gesendet, keine Anmeldung gestartet und kein Auftrag ausgeführt. Nur die gespeicherte Vorschau enthält die bewusst gewählten Auszüge.").foregroundStyle(.secondary)
                    Menu {
                        ForEach(projects.projects) { project in
                            Button(project.name) { Task { await projects.select(project) } }
                        }
                    } label: { Label(projects.selected?.name ?? "Projektkopie wählen", systemImage: "folder") }
                        .disabled(client.working || projects.projects.isEmpty)
                    if projects.projects.isEmpty { Text("Lege zunächst unter Projekte eine bestätigte Arbeitskopie an.").font(.callout).foregroundStyle(.secondary) }
                    if projects.selected != nil {
                        TextField("Dateien der Kopie suchen", text: $search).textFieldStyle(.roundedBorder)
                        Text("\(paths.count) von höchstens 8 Dateien · zusammen höchstens 64 KiB Textauszüge").font(.caption).foregroundStyle(.secondary)
                        ScrollView { LazyVStack(alignment: .leading, spacing: 8) {
                            ForEach(projects.files.filter { !$0.directory }) { file in
                                Toggle(isOn: Binding(get: { paths.contains(file.path) }, set: { if $0 { paths.insert(file.path) } else { paths.remove(file.path) } })) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(file.path).font(.system(.caption, design: .monospaced))
                                        if file.excluded { Text(file.reason).font(.caption2).foregroundStyle(.secondary) }
                                    }
                                }.disabled(client.working || file.excluded || (!paths.contains(file.path) && paths.count >= 8))
                            }
                            if projects.hasMore { Button("Weitere Dateien") { Task { await projects.more() } } }
                        } }.frame(maxWidth: .infinity, minHeight: 100, maxHeight: 260, alignment: .leading)
                        if !paths.isEmpty {
                            Text("Gewählt: " + paths.sorted().joined(separator: ", ")).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                            Button("Dateiauswahl leeren") { paths = [] }.disabled(client.working)
                        }
                    }
                    Text("Auftrag für Codex").font(.headline)
                    TextEditor(text: $prompt).font(.system(size: 14)).frame(height: 105)
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(AgentTheme.line))
                        .accessibilityLabel("Auftrag für die lokale Codex-Vorschau")
                        .disabled(client.working)
                    Button(client.working ? "Wird geprüft …" : "Lokale Vorschau speichern") {
                        guard let id = projects.selected?.id else { return }
                        Task { await client.prepare(workspace: id, paths: Array(paths), prompt: prompt, archived: archived) }
                    }.buttonStyle(.borderedProminent)
                        .disabled(!connected || client.working || projects.selected == nil || paths.isEmpty || prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                if let document = client.document {
                    CodexPacketView(value: document, working: client.working || !connected) { restore in
                        Task { await client.setArchive(document, restore: restore, showArchived: archived) }
                    }
                }
                Divider()
                HStack {
                    Text("Gespeicherte Vorschauen").font(.headline)
                    Spacer()
                    Toggle("Archiv", isOn: $archived).toggleStyle(.checkbox)
                }
                ForEach(client.items) { item in
                    Button { Task { await client.open(item.id) } } label: {
                        HStack { Text(item.title).lineLimit(1); Spacer(); Text("Nur lokal · \(item.context_bytes) Bytes").font(.caption).foregroundStyle(.secondary) }
                    }.disabled(client.working)
                }
                if client.hasMore { Button("Weitere Vorschauen") { Task { await client.refresh(archived: archived, more: true) } } }
            }.padding(28)
        }
        .task { if connected { await projects.refresh(); await client.refresh(archived: archived) } }
        .onChange(of: connected) { _, value in if value { Task { await projects.refresh(); await client.refresh(archived: archived) } } }
        .onChange(of: projects.selected?.id) { paths = []; search = "" }
        .onChange(of: archived) { Task { await client.refresh(archived: archived) } }
        .task(id: search) {
            do { try await Task.sleep(for: .milliseconds(200)) } catch { return }
            await projects.search(search)
        }
    }
    private var readinessPanel: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Codex · Übergabevorbereitung", systemImage: "lock.shield").font(.headline)
            Text("Ausführung noch gesperrt").font(.callout).foregroundStyle(.orange)
            if let readiness = client.readiness {
                Text(readiness.cli_version ?? "Keine geprüfte Version").font(.system(.caption, design: .monospaced))
                Text(readiness.message).font(.callout)
                Text(readiness.signature_verified ? "Signatur geprüft · keine Anmeldung oder Cloud-Anfrage" : "Keine verwendbare Signaturprüfung").font(.caption).foregroundStyle(.secondary)
            } else {
                Text("Die lokale Versionsprüfung startet ausschließlich Metadatenbefehle ohne Netzwerk- oder Home-Leserechte. Es werden keine bestehenden Codex-Anmeldungen geprüft.").font(.callout).foregroundStyle(.secondary)
            }
            Button(client.working ? "Bitte warten …" : "Lokale Codex-Version prüfen") { Task { await client.diagnose() } }
                .disabled(!connected || client.working)
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}

private struct CodexPacketView: View {
    let value: CodexHandoff
    let working: Bool
    let setArchive: (Bool) -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Gespeicherte Vorschau" + (value.is_archived ? " · Archiv" : "")).font(.headline)
                Spacer()
                Button(value.is_archived ? "Wiederherstellen" : "Archivieren") { setArchive(value.is_archived) }.disabled(working)
            }
            Label(value.transmitted ? "Übertragungsstatus prüfen" : "Nicht übertragen", systemImage: "externaldrive").foregroundStyle(AgentTheme.accent)
            Text(value.notice).font(.callout).foregroundStyle(.secondary)
            Text("Vorgesehener Empfänger: " + value.packet.recipient).font(.callout)
            Text("Projekt: " + value.packet.project_name + " · Nutzdaten: \(value.payload_bytes) UTF-8-Bytes").font(.caption)
            Text(value.packet.prompt).textSelection(.enabled)
            ForEach(value.packet.sources) { source in
                DisclosureGroup {
                    Text(source.text).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } label: {
                    Text(source.path + " · \(source.bytes) Bytes" + (source.truncated ? " · Ausschnitt von \(source.total_bytes) Bytes" : ""))
                        .font(.system(.caption, design: .monospaced))
                }
            }
            Text("Prüfsumme: " + value.packet_sha256).font(.system(.caption2, design: .monospaced)).textSelection(.enabled)
            Text("Diese Fassung bleibt eingefroren. Spätere Änderungen an Dateien oder am Eingabefeld verändern die Vorschau nicht. Für eine neue Fassung erneut speichern. Anmeldung, Cloud-Freigabe und Ausführung sind separate, noch nicht angeschlossene Schritte.").font(.caption).foregroundStyle(.secondary)
        }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}
