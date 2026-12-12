import SwiftUI
import UniformTypeIdentifiers

struct ProjectsView: View {
    @ObservedObject var client: ProjectClient
    let connected: Bool
    let startChat: (UUID, String?) -> Void
    let startRangeChat: (UUID, ProjectText) -> Void
    let startMapChat: (UUID, UUID) -> Void
    let startPlan: (UUID, Bool) -> Void
    let openChat: (UUID) -> Void
    let openRun: (UUID) -> Void
    @State private var showRepoMap = false
    @State private var editorRequest: EditorRequest?
    @State private var showFiles = false
    @State private var importing = false
    @State private var path = ""
    @State private var search = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Menu {
                    ForEach(client.projects) { project in
                        Button(project.name) { search = ""; Task { await client.select(project) } }
                    }
                } label: { Label(client.selected?.name ?? "Deine Projektkopien", systemImage: "folder") }
                .disabled(client.projects.isEmpty || client.working)
                Spacer()
                Button { importing = true } label: { Label("Projekt auswählen", systemImage: "folder.badge.plus") }
                    .buttonStyle(.borderedProminent).disabled(client.working || !connected)
            }
            DisclosureGroup("Projekt über Dateipfad hinzufügen") {
                HStack {
                    TextField("Absoluten Projektpfad eingeben …", text: $path).textFieldStyle(.roundedBorder)
                        .accessibilityLabel("Projektpfad")
                    Button("Prüfen") { Task { await client.inspect(NSString(string: path).expandingTildeInPath) } }
                        .disabled(path.isEmpty || client.working || !connected)
                }.padding(.top, 8)
            }.font(.callout)
            if client.working { HStack { ProgressView().controlSize(.small); Text(client.status).font(.callout) } }
            if let project = client.selected {
                ProjectAccessSummary(project: project)
                Button("Projektkopie in VS Code …") { editorRequest = EditorRequest(project: project, path: nil) }.disabled(!connected || client.working)
                Picker("Projektbereich", selection: $showFiles) { Text("Arbeitsbereich").tag(false); Text("Dateien").tag(true) }.pickerStyle(.segmented)
                if showFiles {
                HStack {
                    Text("Dateien der Momentaufnahme").font(.headline)
                    Button("Projektübersicht …") { showRepoMap = true }.disabled(!connected || client.working)
                    Spacer()
                    TextField("Dateien suchen", text: $search).textFieldStyle(.roundedBorder).frame(maxWidth: 220)
                        .accessibilityLabel("Projektdateien suchen")
                }
                ProjectContentSearchView(client: client)
                HSplitView {
                    List {
                        ForEach(client.files) { file in
                            if file.excluded {
                                ProjectFileRow(file: file).accessibilityLabel(file.path + ", ausgeschlossen: " + file.reason)
                            } else {
                                Button { Task { await client.read(file) } } label: { ProjectFileRow(file: file, selected: client.text?.path == file.path) }
                                    .buttonStyle(.plain).accessibilityLabel(file.path + ", Vorschau öffnen")
                                    .accessibilityAddTraits(client.text?.path == file.path ? .isSelected : [])
                            }
                        }
                        if client.files.isEmpty { Text(search.isEmpty ? "Keine Dateien geladen." : "Keine Dateien für diese Suche.").font(.callout).foregroundStyle(.secondary) }
                        if client.hasMore { Button("Weitere Dateien laden") { Task { await client.more() } } }
                    }.listStyle(.plain).scrollContentBackground(.hidden).frame(minWidth: 210, idealWidth: 280)
                    VStack(alignment: .leading, spacing: 12) {
                        Label("Lokale Vorschau · noch kein Modellzugriff", systemImage: "eye")
                            .font(.caption).foregroundStyle(.secondary)
                        if let text = client.text {
                            Button("Diese Datei in VS Code …") { editorRequest = EditorRequest(project: project, path: text.path) }.disabled(!connected || client.working)
                            if text.start_line != nil {
                                Button("Diesen angezeigten Auszug in neuem Chat verwenden") { startRangeChat(project.id, text) }.disabled(!connected || client.working)
                            } else {
                                Button("Diese Datei in neuem Projektchat verwenden") { startChat(project.id, text.path) }.disabled(!connected || client.working)
                            }
                            ProjectRangeControls(client: client, text: text)
                        }
                        ProjectFilePreview(value: client.text)
                    }.frame(minWidth: 240)
                }
                } else {
                    ProjectActivityView(client: client, project: project, connected: connected, startChat: startChat, startPlan: startPlan, openChat: openChat, openRun: openRun)
                }
            } else {
                Spacer()
                VStack(alignment: .leading, spacing: 16) {
                    Image(systemName: "folder.badge.shield.checkmark").font(.system(size: 38)).foregroundStyle(AgentTheme.accent)
                    Text("Ein sicherer Anfang für dein Projekt.").font(.title2).fontWeight(.semibold)
                    Text("Wähle einen einzelnen Projektordner. Prüfe zuerst Dateien und Ausschlüsse. Erst nach deiner Bestätigung erstellen wir eine unabhängige Kopie.")
                        .foregroundStyle(.secondary).lineSpacing(5)
                    Text("Chats und Aufträge bleiben der konkreten Projektkopie zugeordnet. Dateien und Coding-Rechte werden ausdrücklich ausgewählt.")
                        .font(.callout).foregroundStyle(.secondary)
                }.frame(maxWidth: 560).frame(maxWidth: .infinity, alignment: .center)
                Spacer()
            }
        }.padding(.horizontal, 28).padding(.bottom, 22)
        .task { if connected { await client.refresh() } }
        .onChange(of: connected) { _, value in if value { Task { await client.refresh() } } }
        .task(id: search) {
            do { try await Task.sleep(for: .milliseconds(200)) } catch { return }
            await client.search(search)
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.folder]) { result in
            if case .success(let url) = result { Task { await client.inspect(url.path) } }
        }
        .sheet(isPresented: $showRepoMap) {
            if let project = client.selected {
                RepoMapSheet(client: client.repoMaps, projects: client, project: project) { value in startMapChat(project.id, value.id) }
            }
        }
        .sheet(item: $client.preview) { preview in ProjectApprovalSheet(client: client, preview: preview) }
        .sheet(item: $editorRequest) { request in EditorHandoffView(client: client, request: request, connected: connected) }
        .alert("Projektkopie", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
            Button("OK") { client.error = nil }
        } message: { Text(client.error ?? "") }
    }
}

private struct ProjectFileRow: View {
    let file: ProjectFile
    var selected = false
    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            Image(systemName: file.excluded ? "minus.circle" : "doc.text")
                .foregroundStyle(file.excluded ? Color.secondary : AgentTheme.accent)
            VStack(alignment: .leading, spacing: 5) {
                Text(file.path).font(.system(size: 12, design: .monospaced)).lineLimit(2)
                Text(file.excluded ? "Ausgeschlossen · " + file.reason : ByteCountFormatter.string(fromByteCount: Int64(file.size), countStyle: .file))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
        }.padding(9).frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? AgentTheme.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
    }
}

private struct ProjectAccessSummary: View {
    let project: ProjectRecord
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Projektansicht liest nur die Kopie", systemImage: "lock.shield").font(.callout).fontWeight(.medium)
            Text("Schreiben und Tests einzeln freigeben. Änderungen an Originalen im Review bestätigen.")
                .fixedSize(horizontal: false, vertical: true)
            DisclosureGroup("Speicherorte & Importumfang") {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Original: " + project.source).textSelection(.enabled)
                    Text("Kopie: " + project.path).textSelection(.enabled)
                    Text("Beim Import: \(project.stats.included) für Kontext erlaubt · \(project.stats.excluded) ausgeschlossen · ca. \(ByteCountFormatter.string(fromByteCount: Int64(project.stats.context_bytes), countStyle: .file)) Daten vor weiterer Kontextauswahl")
                    if project.is_git { Text("Eigene Git-Momentaufnahme der aktuellen Dateien; die ursprüngliche Git-Historie wird nicht übernommen.") }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
            }

        }.font(.caption).foregroundStyle(.secondary).padding(14)
            .frame(maxWidth: .infinity, alignment: .leading).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}

private struct ProjectFilePreview: View {
    let value: ProjectText?
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let value {
                Text(value.path).font(.headline).textSelection(.enabled)
                if let start = value.start_line, let end = value.end_line { Text("Geladene Zeilen \(start)–\(end) von \(value.total_lines ?? 0) · \(value.shown_bytes) Bytes").font(.caption).foregroundStyle(.secondary) }
                else if value.truncated { Label("Ausschnitt · höchstens 64 KiB. Die vollständige Datei wird nicht automatisch ans Modell gesendet.", systemImage: "info.circle").font(.caption).foregroundStyle(.secondary) }
                ScrollView([.horizontal, .vertical]) {
                    Text(value.text).font(.system(size: 12, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                Spacer()
                Label("Datei für eine lokale Vorschau auswählen", systemImage: "doc.text.magnifyingglass")
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity)
                Spacer()
            }
        }.padding(16).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 10))
    }
}

private struct ProjectApprovalSheet: View {
    @ObservedObject var client: ProjectClient
    let preview: ProjectPreview
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Projektkopie prüfen").font(.title2).fontWeight(.semibold)
            Text(preview.source).font(.callout).textSelection(.enabled)
            Text("\(preview.stats.included) für Kontext erlaubt · \(preview.stats.excluded) ausgeschlossen · Kopierumfang \(ByteCountFormatter.string(fromByteCount: Int64(preview.stats.copy_bytes), countStyle: .file))")
                .font(.callout).foregroundStyle(.secondary)
            if preview.is_git {
                Text("Git: eigene Momentaufnahme mit separater Arbeitskopie. Auch \(preview.stats.tracked_excluded) versionierte Ausschlüsse bleiben in der Kopie, aber nicht im Modellkontext. Die ursprüngliche Git-Verwaltung wird nicht geändert.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(preview.items) { file in
                        HStack(alignment: .top) {
                            Image(systemName: file.excluded ? "minus.circle" : "checkmark.circle").foregroundStyle(file.excluded ? Color.secondary : AgentTheme.accent)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(file.path).font(.system(size: 12, design: .monospaced))
                                if file.excluded { Text(file.reason).font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                    }
                    if preview.has_more { Text("Vorschau der ersten 100 Einträge. Nach dem Import sind alle Einträge durchsuchbar.").font(.caption).foregroundStyle(.secondary) }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.frame(maxHeight: 220)
            Text("Du erlaubst nur das Lesen dieses Projektordners zur Erstellung einer privaten Kopie. Originale bleiben unverändert. Keine Befehle, Tests, Netzwerkzugriffe oder Modellaufrufe werden gestartet.")
                .font(.callout)
            HStack {
                if client.working { ProgressView().controlSize(.small); Text(client.status).font(.caption) }
                Spacer()
                Button("Abbrechen") { dismiss() }.disabled(client.working).keyboardShortcut(.cancelAction)
                Button("Kopie erstellen") { Task { await client.create(preview) } }
                    .buttonStyle(.borderedProminent).disabled(client.working)
            }
        }.padding(28).frame(width: 620).interactiveDismissDisabled(client.working)
    }
}
