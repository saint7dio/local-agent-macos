import SwiftUI
import Combine

struct RepoMapSource: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let sha256: String; let bytes: Int
}
struct RepoMapRecord: Decodable, Identifiable, Sendable {
    let id: UUID; let workspace_id: UUID; let workspace_name: String
    let sources: [RepoMapSource]; let text: String; let sha256: String
    let source_bytes: Int; let map_budget_bytes: Int; let engine_version: String
    let warnings_count: Int; let elapsed_seconds: Double; let created_at: String
}
private struct RepoMapList: Decodable, Sendable { let items: [RepoMapRecord]; let has_more: Bool }

@MainActor
final class RepoMapClient: ObservableObject {
    @Published private(set) var items: [RepoMapRecord] = []
    @Published private(set) var selected: RepoMapRecord?
    @Published private(set) var working = false
    @Published private(set) var hasMore = false
    @Published var error: String?
    private let archive: ArchiveClient
    private var generation = 0
    init(archive: ArchiveClient) { self.archive = archive }
    func refresh(_ workspace: UUID, more: Bool = false) async {
        generation += 1
        let expected = generation, previous = items
        do {
            let result: RepoMapList = try await archive.rpc("workspace_repo_maps", params: ["workspace_id": .text(workspace.uuidString), "offset": .number(more ? previous.count : 0)], as: RepoMapList.self)
            guard expected == generation else { return }
            items = (more ? previous : []) + result.items; hasMore = result.has_more
            if selected?.workspace_id != workspace { selected = result.items.first }
        } catch { if expected == generation { self.error = error.localizedDescription } }
    }
    func choose(_ value: RepoMapRecord) { selected = value }
    func create(_ workspace: UUID, paths: [String]) async {
        guard !working else { return }
        working = true; error = nil; generation += 1
        defer { working = false }
        do {
            selected = try await archive.rpc("workspace_repo_map", params: ["workspace_id": .text(workspace.uuidString), "paths": .strings(paths.sorted())], as: RepoMapRecord.self)
            await refresh(workspace)
        } catch { self.error = error.localizedDescription }
    }
}

struct RepoMapSheet: View {
    @ObservedObject var client: RepoMapClient
    @ObservedObject var projects: ProjectClient
    let project: ProjectRecord
    let useInChat: (RepoMapRecord) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var paths: Set<String> = []
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("Projektübersicht", systemImage: "point.3.connected.trianglepath.dotted").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.disabled(client.working)
            }
            Text(project.name).font(.headline)
            Text("Aider ermittelt eine kompakte Auswahl von Symbolen. Nur ausgewählte Python-Dateien werden statisch gelesen; kein Modell, kein Netzwerk und keine Ausführung deines Codes. Die Übersicht ist noch kein Chat-Anhang.").font(.callout).foregroundStyle(.secondary)
            HSplitView {
                VStack(alignment: .leading, spacing: 10) {
                    Text("\(paths.count) / 8 Dateien · je bis 64 KiB, zusammen 128 KiB").font(.caption)
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 9) {
                            ForEach(projects.files.filter { !$0.directory && $0.path.hasSuffix(".py") }) { file in
                                Toggle(isOn: Binding(get: { paths.contains(file.path) }, set: { if $0 { paths.insert(file.path) } else { paths.remove(file.path) } })) {
                                    Text(file.path).font(.system(.caption, design: .monospaced))
                                }.disabled(client.working || file.excluded || file.size > 65536 || (!paths.contains(file.path) && paths.count >= 8))
                            }
                            if projects.hasMore { Button("Weitere Dateien") { Task { await projects.more() } } }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }
                    Button(client.working ? "Parser arbeitet …" : "Übersicht erstellen") { Task { await client.create(project.id, paths: Array(paths)) } }
                        .buttonStyle(.borderedProminent).disabled(client.working || paths.isEmpty)
                    Text("Die Dateiliste folgt dem aktuellen Projektfilter. Fehlende Dateien zuerst in der Projektansicht suchen.").font(.caption2).foregroundStyle(.secondary)
                }.frame(minWidth: 235, idealWidth: 280)
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if let value = client.selected, value.workspace_id == project.id {
                            Text("Geladene Übersicht · Aider " + value.engine_version).font(.headline)
                            Text("\(value.text.utf8.count) UTF-8-Bytes aus \(value.sources.count) Dateien / \(value.source_bytes) Quellbytes").font(.caption).foregroundStyle(.secondary)
                            Text(value.text).font(.system(size: 12, design: .monospaced)).textSelection(.enabled)
                            Text("Kein vollständiges Projektverständnis: Die Übersicht kann Definitionen auslassen. Ihr Budget wird in Bytes geführt, nicht in gemessenen Modell-Tokens. Der tatsächlich verwendete Chatkontext bleibt begrenzt.").font(.caption).foregroundStyle(.secondary)
                            if value.warnings_count > 0 { Text("Der Parser hat \(value.warnings_count) Hinweise gemeldet; Übersicht prüfen.").font(.caption).foregroundStyle(.orange) }
                            Button("Diese Übersicht in neuem Projektchat verwenden") { useInChat(value); dismiss() }.disabled(client.working)
                            DisclosureGroup("Ausgewählte Quelldateien") {
                                ForEach(value.sources) { source in Text(source.path).font(.system(.caption, design: .monospaced)) }
                            }
                        } else { Text("Wähle Dateien und erstelle eine Übersicht oder öffne eine gespeicherte Fassung.").foregroundStyle(.secondary) }
                        if let error = client.error { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
                        Divider()
                        Text("Gespeicherte Fassungen").font(.headline)
                        ForEach(client.items) { item in
                            Button(item.created_at + " · \(item.sources.count) Dateien") { client.choose(item) }.font(.caption).disabled(client.working)
                        }
                        if client.hasMore { Button("Weitere Fassungen") { Task { await client.refresh(project.id, more: true) } } }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minWidth: 310)
            }
            if client.working { ProgressView("Statische Analyse in begrenzter Arbeitskopie …").controlSize(.small) }
        }.padding(24).frame(minWidth: 750, idealWidth: 900, minHeight: 570, idealHeight: 680)
            .interactiveDismissDisabled(client.working)
            .task(id: project.id) { await client.refresh(project.id) }
    }
}
