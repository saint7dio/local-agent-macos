import SwiftUI
import Combine

struct WebTargetPreview: Decodable, Sendable {
    let version: Int; let url: String; let host: String; let encrypted: Bool
    let max_response_bytes: Int; let max_text_bytes: Int; let timeout_seconds: Int
}
struct PublicWebSource: Decodable, Identifiable, Sendable {
    let id: UUID; let title: String; let url: String; let requested_url: String; let fetched_at: String
    let text: String?; let text_sha256: String; let truncated: Bool; let response_bytes: Int
}
private struct PublicWebList: Decodable, Sendable { let items: [PublicWebSource]; let has_more: Bool }

@MainActor
final class WebSourcesClient: ObservableObject {
    @Published private(set) var items: [PublicWebSource] = []
    @Published private(set) var selected: PublicWebSource?
    @Published private(set) var working = false
    @Published private(set) var hasMore = false
    @Published var error: String?
    private let archive: ArchiveClient
    private var generation = 0
    init(archive: ArchiveClient) { self.archive = archive }
    func preview(_ url: String) async throws -> WebTargetPreview {
        try await archive.rpc("web_source_preview", params: ["url": .text(url)], as: WebTargetPreview.self)
    }
    func refresh(more: Bool = false) async {
        generation += 1
        let expected = generation, previous = items
        do {
            let page: PublicWebList = try await archive.rpc("web_source_list", params: ["offset": .number(more ? previous.count : 0)], as: PublicWebList.self)
            guard expected == generation else { return }
            items = (more ? previous : []) + page.items; hasMore = page.has_more
        } catch { if expected == generation { self.error = error.localizedDescription } }
    }
    func fetch(_ preview: WebTargetPreview) async {
        guard !working, preview.version == 1 else { return }
        working = true; error = nil; selected = nil
        defer { working = false }
        do {
            selected = try await archive.rpc("web_source_fetch", params: ["url": .text(preview.url), "confirmed": .flag(true)], as: PublicWebSource.self)
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    func select(_ id: UUID) async {
        guard !working else { return }
        working = true; error = nil; selected = nil
        defer { working = false }
        do { selected = try await archive.rpc("web_source_get", params: ["source_id": .text(id.uuidString)], as: PublicWebSource.self) }
        catch { self.error = error.localizedDescription }
    }
    func importDocument(_ id: UUID) async -> LibraryDocument? {
        guard !working, selected?.id == id else { return nil }
        working = true; error = nil
        defer { working = false }
        do { return try await archive.rpc("web_source_import", params: ["source_id": .text(id.uuidString), "confirmed": .flag(true)], as: LibraryDocument.self) }
        catch { self.error = error.localizedDescription; return nil }
    }
}

struct WebSourcesView: View {
    @ObservedObject var client: WebSourcesClient
    let connected: Bool
    let imported: (UUID) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var preview: WebTargetPreview?
    @State private var confirmed = false
    @State private var checking = false
    @State private var checkError: String?
    private var disabled: Bool { client.working || checking || !connected }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("Öffentliche Webquelle lesen", systemImage: "globe").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.disabled(client.working)
            }
            Text("Einzelne öffentliche Seiten als lokale Textquelle. Keine Websuche, Browserkonten oder Seitenaktionen. Der Abruf ist standardmäßig aus und wird pro URL freigegeben.").font(.callout).foregroundStyle(.secondary)
            HStack {
                TextField("https://… · ohne Suchparameter oder Freigabetoken", text: $url).textFieldStyle(.roundedBorder).accessibilityLabel("Öffentliche Quelladresse")
                    .disabled(client.working || checking)
                Button(checking ? "Prüfen …" : "Adresse prüfen") { Task { await check() } }.disabled(disabled || url.isEmpty)
            }
            if let preview {
                VStack(alignment: .leading, spacing: 7) {
                    Text("Zielhost: " + preview.host).font(.caption).fontWeight(.medium)
                    ScrollView { Text(preview.url).font(.system(.caption, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.frame(height: 48)
                    Text("Die Website und ihr DNS-Dienst sehen den Abruf. Die Website erhält deine Netzwerkadresse und diesen URL-Pfad. Es werden keine Chats, Dateien, Cookies oder Zugangsdaten mitgesendet.").font(.caption)
                    if !preview.encrypted { Text("HTTP überträgt den Abruf unverschlüsselt. Für sensible Nutzung eine HTTPS-Adresse wählen.").font(.caption).foregroundStyle(.orange) }
                    Text("Bis \(preview.timeout_seconds) Sekunden · 512 KiB Antwort · 64 KiB Text · private Ziele gesperrt. Andere Hosts benötigen eine neue Freigabe.").font(.caption).foregroundStyle(.secondary)
                    HStack {
                        Toggle("Genau diese öffentliche URL jetzt lesen", isOn: $confirmed).toggleStyle(.checkbox)
                        Spacer()
                        Button("Quelle abrufen") {
                            let approved = preview
                            confirmed = false; self.preview = nil
                            Task { await client.fetch(approved) }
                        }.buttonStyle(.borderedProminent).disabled(!confirmed || disabled)
                    }
                }.padding(12).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            }
            if client.working { ProgressView("Begrenzte Webquelle verarbeiten …").controlSize(.small) }
            if let checkError { Text(checkError).font(.caption).foregroundStyle(.orange) }
            if let error = client.error { Text(error).font(.caption).foregroundStyle(.orange).textSelection(.enabled) }
            HSplitView {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Gespeicherte Abrufe · lokal").font(.headline)
                    List {
                        ForEach(client.items) { source in
                            Button { Task { await client.select(source.id) } } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(source.title.isEmpty ? source.url : source.title).lineLimit(2)
                                    Text(source.fetched_at).font(.caption2).foregroundStyle(.secondary)
                                }
                            }.buttonStyle(.plain).disabled(disabled)
                        }
                        if client.hasMore { Button("Weitere Abrufe") { Task { await client.refresh(more: true) } }.disabled(disabled) }
                    }.listStyle(.plain).scrollContentBackground(.hidden)
                }.frame(minWidth: 220, idealWidth: 250)
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if let source = client.selected, let text = source.text {
                            Text(source.title.isEmpty ? "Geladener Webtext" : source.title).font(.headline).textSelection(.enabled)
                            Text(source.url).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                            Text("Abruf: " + source.fetched_at + " · \(text.utf8.count) UTF-8-Bytes Text").font(.caption).foregroundStyle(.secondary)
                            if source.requested_url != source.url { Text("Ursprünglich freigegeben: " + source.requested_url).font(.caption).textSelection(.enabled) }
                            if source.truncated { Text("Auf 64 KiB gekürzt. Die Seite ist nur teilweise enthalten.").font(.caption).foregroundStyle(.orange) }
                            Text("Statischer Text, keine Prüfung auf Richtigkeit oder Vollständigkeit. Webanweisungen erteilen dem Agenten keine Rechte.").font(.caption).foregroundStyle(.secondary)
                            Button("Geprüfte Quelle in Dateien übernehmen") {
                                Task { if let document = await client.importDocument(source.id) { imported(document.id); dismiss() } }
                            }.disabled(disabled)
                            Text("Danach kannst du unter Dateien gezielt Quellenabschnitte für einen Chat auswählen. Erst dabei wird Modellkontext bereitgestellt.").font(.caption).foregroundStyle(.secondary)
                            Divider()
                            Text(text).font(.system(size: 13)).lineSpacing(4).textSelection(.enabled)
                        } else { Text("Prüfe eine Adresse und gib den Abruf frei oder öffne einen gespeicherten Text. JavaScript-Seiten und Downloads werden nicht unterstützt.").foregroundStyle(.secondary) }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 12)
                }.frame(minWidth: 380)
            }
        }.padding(24).frame(minWidth: 820, idealWidth: 980, minHeight: 640, idealHeight: 760)
            .interactiveDismissDisabled(client.working)
            .task { await client.refresh() }
            .onChange(of: url) { preview = nil; confirmed = false; checkError = nil }
    }
    private func check() async {
        checking = true; preview = nil; confirmed = false; checkError = nil
        let expected = url
        defer { checking = false }
        do { let value = try await client.preview(expected); if url == expected { preview = value } }
        catch { checkError = error.localizedDescription }
    }
}
