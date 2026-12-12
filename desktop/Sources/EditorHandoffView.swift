import SwiftUI

struct EditorRequest: Identifiable {
    let id = UUID()
    let project: ProjectRecord
    let path: String?
}
struct EditorPreview: Decodable, Sendable {
    let version: Int; let workspace_id: UUID; let workspace_name: String; let copy_path: String; let path: String?
    let app_path: String
    let signature_verified: Bool; let extensions_disabled: Bool; let workspace_trust_disabled: Bool
    let editor_version: String
}
struct EditorLaunch: Decodable, Sendable { let id: UUID; let workspace_id: UUID; let state: String }

struct EditorHandoffView: View {
    @ObservedObject var client: ProjectClient
    let request: EditorRequest
    let connected: Bool
    @Environment(\.dismiss) private var dismiss
    @State private var preview: EditorPreview?
    @State private var loading = false
    @State private var confirmed = false
    @State private var requested = false
    @State private var error: String?
    private var valid: Bool {
        guard let preview else { return false }
        return preview.version == 1 && preview.workspace_id == request.project.id && preview.path == request.path
            && preview.signature_verified && preview.extensions_disabled && !preview.workspace_trust_disabled
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("In VS Code öffnen", systemImage: "arrow.up.forward.app").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.disabled(client.working)
            }
            Text(request.project.name).font(.headline)
            Text("VS Code ist ein eigenständiger Editor mit eigenen Dateirechten. Die Agenten-Schutzumgebung begrenzt ihn nicht. Bearbeite die Projektkopie und lasse währenddessen keine Agentenaufträge auf ihr laufen.").font(.callout).foregroundStyle(.secondary)
            if let preview {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Ziel: " + preview.copy_path).textSelection(.enabled)
                    if let path = preview.path { Text("Datei: " + path).textSelection(.enabled) }
                    Text("VS Code " + preview.editor_version + " · Microsoft-Signatur geprüft")
                    Text("Frisches separates Editorprofil; installierte Erweiterungen deaktiviert. Workspace Trust bleibt aktiv. Im Editor keine Vertrauensfreigabe erteilen, um nur Dateien anzusehen oder zu bearbeiten.")
                    Text("Im neuen Profil sind Telemetrie, automatische Updates, automatische Aufgaben und KI-Funktionen ausgeschaltet. Diese Einstellungen sind keine Netzwerksperre für das externe Programm.")
                }.font(.caption).padding(14).frame(maxWidth: .infinity, alignment: .leading)
                    .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            }
            if loading { ProgressView("Projektkopie und vorhandenen Editor prüfen …") }
            if let error { Text(error).font(.callout).foregroundStyle(.orange).textSelection(.enabled) }
            if requested {
                Label("Öffnung angefordert", systemImage: "checkmark.circle").foregroundStyle(AgentTheme.accent)
                Text("Das Editorfenster selbst wurde nicht automatisch geprüft. Vor dem nächsten Agentenlauf Änderungen speichern und das Projekt im Editor schließen. Originalübernahmen weiterhin im Local-Agent-Review prüfen.").font(.callout).foregroundStyle(.secondary)
            } else {
                Toggle("Diese Kopie bewusst im externen Editor öffnen", isOn: $confirmed).disabled(!valid || loading || client.working)
                HStack {
                    Button("Erneut prüfen") { Task { await load() } }.disabled(loading || client.working || !connected)
                    Spacer()
                    Button("Projektkopie öffnen") { Task { await launch() } }.buttonStyle(.borderedProminent)
                        .disabled(!valid || !confirmed || !connected || loading || client.working)
                }
            }
        }.padding(24).frame(width: 650).interactiveDismissDisabled(client.working)
            .task(id: request.id) { await load() }
    }
    private func load() async {
        loading = true; preview = nil; confirmed = false; error = nil
        defer { loading = false }
        do { preview = try await client.editorPreview(request) }
        catch { self.error = error.localizedDescription }
    }
    private func launch() async {
        guard valid && confirmed else { return }
        error = nil
        do { let result = try await client.openEditor(request); requested = result.state == "launch_requested" }
        catch { self.error = error.localizedDescription; confirmed = false }
    }
}
