import SwiftUI

let defaultLocalModel = "qwen2.5-coder:7b-instruct-q4_K_M"
func localModelTitle(_ id: String?) -> String {
    let value = id ?? defaultLocalModel
    if value == defaultLocalModel { return "Qwen2.5-Coder 7B" }
    if value == "qwen2.5-coder:14b-instruct-q4_K_M" { return "Qwen2.5-Coder 14B" }
    if value == UserDefaults.standard.string(forKey: "preferredLocalModel"),
       let title = UserDefaults.standard.string(forKey: "preferredLocalModelTitle") { return title }
    return value
}
struct LocalModelProfile: Decodable, Identifiable, Sendable {
    let id: String; let title: String; let installed: Bool; let warning: String
    let capabilities: [String]; let context_tokens: Int; let input_bytes: Int; let output_tokens: Int
    let provider: String
    let is_archived: Bool
    let experimental: Bool
    let model_name: String?
}
private struct LocalProviderStatus: Decodable, Identifiable, Sendable {
    let id: String; let title: String; let endpoint: String; let available: Bool
}
private struct LocalModelCatalog: Decodable, Sendable {
    let items: [LocalModelProfile]; let other_installed: [String]
    let lmstudio_models: [String]; let providers: [LocalProviderStatus]
}
struct ModelsView: View {
    let archive: ArchiveClient
    let openCodex: () -> Void
    @AppStorage("preferredLocalModel") private var selected = defaultLocalModel
    @State private var items: [LocalModelProfile] = []
    @State private var others: [String] = []
    @State private var pending: LocalModelProfile?
    @State private var error: String?
    @State private var loading = false
    @State private var providers: [LocalProviderStatus] = []
    @State private var studioModels: [String] = []
    @State private var showAdd = false
    @State private var showArchive = false
    @State private var studioMetadata: StudioMetadata?
    @State private var metadataError: String?
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Dein Modell. Deine Entscheidung.").font(.title2).fontWeight(.semibold)
                Text("Die Auswahl gilt für neue Chats und neue Analysepläne. Bestehende Gespräche und bestätigte Aufgaben behalten ihr Anbieterprofil. Python-/JavaScript-/TypeScript-Coding und Demo-Code verwenden weiterhin 7B.").foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 10) {
                    Label("Aktive Auswahl", systemImage: "cpu").font(.headline)
                    Text("Chat & Analyse: " + localModelTitle(selected)).font(.callout)
                    Text("Coding: Qwen2.5-Coder 7B · festes Prüfprofil").font(.callout).foregroundStyle(.secondary)
                }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                    .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(AgentTheme.accent.opacity(0.3), lineWidth: 1))
                if items.contains(where: { $0.id == selected && $0.is_archived }) {
                    Text("Das ausgewählte Profil ist archiviert. Bitte ein aktives Profil wählen, bevor du einen neuen Chat oder Plan anlegst. Bestehende Chats behalten ihr Profil.").foregroundStyle(.orange)
                }
                Button("Vorhandene Modelle aktualisieren") { Task { await refresh() } }.disabled(loading)
                HStack {
                    Button("LM-Studio-Profil hinzufügen …") { showAdd = true }.disabled(loading || studioModels.isEmpty)
                    Spacer(minLength: 8)
                    Picker("Modellprofile", selection: $showArchive) {
                        Text("Aktive Profile").tag(false)
                        Text("Archiv").tag(true)
                    }.pickerStyle(.segmented).labelsHidden().frame(width: 200)
                }
                if loading { ProgressView("Lokale Modellliste wird gelesen …") }
                if let error { Text(error).foregroundStyle(.orange) }
                ForEach(items.filter { $0.is_archived == showArchive }) { profile in
                    VStack(alignment: .leading, spacing: 10) {
                        HStack {
                            Text(profile.title).font(.headline)
                            Spacer()
                            Text(profile.is_archived ? "Archiviert" : (profile.installed ? "Verfügbar" : "Nicht verfügbar")).font(.caption).foregroundStyle(.secondary)
                        }
                        Text(profile.provider + (profile.experimental ? " · Experimentell" : " · Festes Profil")).font(.caption).foregroundStyle(.secondary)
                        Text(profile.warning).font(.callout)
                        Label(profile.capabilities.contains("coding") ? "Chat · Analyse · Coding in geprüften Profilen" : "Chat · Analyse", systemImage: "checklist")
                            .font(.caption).foregroundStyle(.secondary)
                        DisclosureGroup("Kontext & technische Details") {
                            VStack(alignment: .leading, spacing: 8) {
                                if let model = profile.model_name { Text(model).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }
                                Text("\(profile.experimental ? "Kontextziel" : "Kontext"): \(profile.context_tokens) Tokens · Eingabegrenze: \(profile.input_bytes) UTF-8-Bytes · Ausgabe: \(profile.output_tokens) Tokens")
                                if profile.experimental { Text("Den tatsächlichen Modellkontext und Speicher legt LM Studio fest. Keine automatische Änderung dieser Servereinstellungen.") }
                            }.font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
                        }.font(.callout)
                        if profile.is_archived {
                            Button("Profil wiederherstellen") { Task { await setArchive(profile, restore: true) } }.disabled(loading)
                        } else {
                            HStack {
                                Button(selected == profile.id ? "Ausgewählt" : "Für neue Chats und Analysen wählen") {
                                    if profile.id != defaultLocalModel { pending = profile } else { choose(profile) }
                                }.disabled(loading || !profile.installed || selected == profile.id)
                                if profile.experimental { Button("Archivieren") { Task { await setArchive(profile, restore: false) } }.disabled(loading) }
                            }
                        }
                    }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
                        .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(selected == profile.id ? AgentTheme.accent.opacity(0.55) : AgentTheme.line, lineWidth: 1))
                }
                if !loading && error == nil && items.filter({ $0.is_archived == showArchive }).isEmpty {
                    ContentUnavailableView(showArchive ? "Keine archivierten Modelle" : "Keine Modellprofile", systemImage: showArchive ? "archivebox" : "cpu",
                                           description: Text(showArchive ? "Archivierte Profile kannst du hier wiederherstellen." : "Aktualisiere die Liste oder prüfe die lokalen Anbieter."))
                }
                DisclosureGroup("Lokale Anbieter & Ladestand") {
                    VStack(alignment: .leading, spacing: 14) {
                        ForEach(providers) { provider in
                            HStack {
                                Label(provider.title, systemImage: provider.available ? "checkmark.circle" : "circle.dashed")
                                Text(provider.endpoint).font(.system(.caption, design: .monospaced))
                                Spacer()
                                Text(provider.available ? "Erreichbar" : "Nicht erreichbar").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        LMStudioMetadataPanel(value: studioMetadata, error: metadataError)
                    }.padding(.top, 10)
                }.font(.callout)
                if !others.isEmpty {
                    DisclosureGroup("Weitere Ollama-Modelle · noch nicht freigegeben") {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(others, id: \.self) { Text($0).font(.system(.caption, design: .monospaced)) }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
                    }.font(.callout)
                }
                Text("Nur lokale Abfragen. Keine Downloads, Cloud-Nutzung oder automatische Ersatzmodelle. Ein lokaler Auftrag gleichzeitig. Größeres Modell bedeutet nicht automatisch bessere Ergebnisse.").font(.caption).foregroundStyle(.secondary)
                Text("LM Studio separat starten und den lokalen Server auf Port 1234 aktivieren. Es werden nur Textnachrichten und bewusst ausgewählte Auszüge übertragen. Bereits laufende andere Modellprogramme können zusätzlich Speicher belegen. Ob dein Server selbst entfernte Modelle oder Weiterleitungen nutzt, kann die App nicht prüfen.").font(.caption).foregroundStyle(.secondary)
                Text("Codex-Ausführung und Cloud-Anbieter sind noch nicht freigeschaltet. Die lokale Codex-Vorschau zeigt vorab die ausgewählten Inhalte; es werden keine vorhandenen Anmeldungen übernommen.").font(.caption).foregroundStyle(.secondary)
                Button("Codex-Übergabe vorbereiten …", action: openCodex)
            }.padding(28)
        }
        .task { await refresh() }
        .sheet(isPresented: $showAdd) {
            AddLocalProfileSheet(archive: archive, models: studioModels) { Task { await refresh() } }
        }
        .confirmationDialog("Modell bewusst auswählen?", isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } }), titleVisibility: .visible) {
            Button("Für neue Chats und Analysen verwenden") { if let pending { choose(pending) }; pending = nil }
            Button("Abbrechen", role: .cancel) { pending = nil }
        } message: { Text(pending?.warning ?? "") }
    }
    private func refresh() async {
        guard !loading else { return }
        loading = true; error = nil
        studioMetadata = nil; metadataError = nil
        defer { loading = false }
        do {
            let catalog = try await archive.rpc("model_catalog", as: LocalModelCatalog.self)
            items = catalog.items; others = catalog.other_installed
            providers = catalog.providers; studioModels = catalog.lmstudio_models
        } catch { self.error = error.localizedDescription }
        do {
            studioMetadata = try await archive.rpc("model_lmstudio_metadata", as: StudioMetadata.self)
        } catch { metadataError = error.localizedDescription }
    }
    private func choose(_ profile: LocalModelProfile) {
        UserDefaults.standard.set(profile.title, forKey: "preferredLocalModelTitle")
        selected = profile.id
    }
    private func setArchive(_ profile: LocalModelProfile, restore: Bool) async {
        guard !loading else { return }
        loading = true; error = nil
        do {
            let _: LocalModelProfile = try await archive.rpc(restore ? "model_profile_restore" : "model_profile_archive", params: ["model": .text(profile.id)], as: LocalModelProfile.self)
            loading = false
            await refresh()
        } catch { loading = false; self.error = error.localizedDescription }
    }
}

private struct AddLocalProfileSheet: View {
    let archive: ArchiveClient
    let models: [String]
    let saved: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var model = ""
    @State private var title = ""
    @State private var confirmed = false
    @State private var saving = false
    @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Lokales Textprofil hinzufügen").font(.title2)
            Text("Anbieter: LM Studio · 127.0.0.1:1234").font(.callout)
            Picker("Angebotenes Modell", selection: $model) {
                Text("Modell wählen").tag("")
                ForEach(models, id: \.self) { Text($0).tag($0) }
            }
            TextField("Anzeigename", text: $title).textFieldStyle(.roundedBorder)
            Text("Experimentell: keine Qualitäts- oder Speicherzusage, keine Coding-Werkzeuge. Profil und Anbieter bleiben nach dem Speichern unverändert. LM Studio kann das gewählte Modell bei der ersten Anfrage laden. Bitte ein zur Hardware passendes Modell und einen kleinen Serverkontext wählen. Nur lokale Modelle im Server verwenden; mögliche Weiterleitungen durch den Server kann die App nicht erkennen.").font(.callout).foregroundStyle(.secondary)
            Toggle("Textantworten über diesen lokalen Anbieter ausdrücklich erlauben", isOn: $confirmed)
            if let error { Text(error).foregroundStyle(.orange) }
            HStack {
                Button("Abbrechen") { dismiss() }.disabled(saving)
                Spacer()
                Button(saving ? "Wird geprüft …" : "Profil speichern") { Task { await save() } }
                    .buttonStyle(.borderedProminent)
                    .disabled(saving || !confirmed || model.isEmpty || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }.padding(28).frame(width: 570).interactiveDismissDisabled(saving)
    }
    private func save() async {
        saving = true; error = nil
        defer { saving = false }
        do {
            let _: LocalModelProfile = try await archive.rpc("model_profile_register", params: ["provider": .text("lmstudio"), "model_name": .text(model), "title": .text(title.trimmingCharacters(in: .whitespacesAndNewlines)), "confirmed": .flag(confirmed)], as: LocalModelProfile.self)
            saved(); dismiss()
        } catch { self.error = error.localizedDescription }
    }
}
