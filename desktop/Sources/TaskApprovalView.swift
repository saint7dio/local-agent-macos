import SwiftUI

struct ApprovalWorkspace: Decodable, Sendable {
    let id: UUID; let name: String; let path: String; let source: String
}
struct TaskApprovalPreview: Decodable, Sendable {
    let version: Int; let run_id: UUID; let plan_id: UUID; let plan_hash: String; let title: String
    let workspace: ApprovalWorkspace?; let instructions: [String]
    let read_paths: [String]; let write_paths: [String]; let new_paths: [String]; let test_paths: [String]
    let document_ids: [UUID]; let provider: String; let endpoint: String; let model_name: String; let model_title: String
    let budget_seconds: Int; let remaining_seconds: Double; let tool_budget: Int; let remaining_tools: Int
    let max_attempts: Int; let execution_profile: String; let capabilities: [String: Bool]
    let input_bytes: Int; let output_tokens: Int
    let context_files: [CodingContextFile]?
    let test_dependencies: [CodingContextFile]?
    let build_modules: [CodingContextFile]?
    let test_layout: [String]?
    let focused_context: Bool?
    let coding_step_tests: [[String]]?
    let checker: TypeCheckerSnapshot?
    let build_profile: String?
    let type_check: String?
}

struct TaskApprovalView: View {
    @ObservedObject var client: TaskClient
    let runID: UUID
    let connected: Bool
    @Environment(\.dismiss) private var dismiss
    @State private var preview: TaskApprovalPreview?
    @State private var loading = false
    @State private var error: String?
    @State private var contextPreview: CodingContextPreview?
    private var current: Bool {
        guard let preview, preview.version == 1, let value = client.document else { return false }
        return preview.run_id == runID && value.run.id == runID && value.run.state == "awaiting_approval"
            && value.run.plan_hash == preview.plan_hash && !client.archived
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("Freigabe prüfen", systemImage: "lock.shield").font(.title2.weight(.semibold))
                Spacer()
                Button("Schließen") { dismiss() }.disabled(client.working)
            }
            Text("Diese Freigabe gilt nur für den unten gezeigten Plan. Änderungen benötigen einen neuen Plan; es gibt keine dauerhafte Vollfreigabe.").font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let value = preview {
                        Text(value.title).font(.title3.weight(.semibold)).textSelection(.enabled)
                        section("Auftrag und Schritte") {
                            ForEach(Array(value.instructions.enumerated()), id: \.offset) { index, step in Text("\(index + 1). " + step).textSelection(.enabled) }
                            if let groups = value.coding_step_tests, !groups.isEmpty {
                                Text("Gleiche freigegebene Schreibziele für alle Schritte. Jeder Schritt benötigt bestandene Tests; frühere Prüfungen bleiben enthalten. Bei Fehlern stoppt die Folge.").font(.caption).foregroundStyle(.secondary)
                                ForEach(Array(groups.enumerated()), id: \.offset) { index, paths in Text("Tests nach Schritt \(index + 1): " + paths.joined(separator: ", ")).font(.system(.caption, design: .monospaced)) }
                            }
                        }
                        section("Modell und Datenziel") {
                            Text(value.model_title + " · " + value.provider)
                            Text(value.model_name + " → " + value.endpoint).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                            Text("Ausgewählte Dateiausschnitte und Auftragstext gehen an diesen lokalen Modellserver. Kein Webzugriff und keine durch die App eingerichtete Cloud-Übertragung.")
                            if value.provider == "lmstudio" { Text("Mögliche Weiterleitungen innerhalb deines Modellservers kann die App nicht kontrollieren. Serverkonfiguration prüfen.") }
                            Text("Kontextgrenze: \(value.input_bytes) UTF-8-Bytes · angeforderte Ausgabe: höchstens \(value.output_tokens) Tokens je Antwort")
                        }
                        if value.type_check == "required", let checker = value.checker {
                            section("Statische TypeScript-Typprüfung") {
                                Text("Compiler " + checker.compiler + (value.build_profile == nil ? " · strict/noEmit · Node-Typen " : " · strict/ESM-Build · Node-Typen ") + checker.node_types)
                                Text("Prüft vollständige ausgewählte Code- und Schritttestdateien vor ihrer Ausführung. Feste Standardbibliotheken; keine Projektkonfiguration, Plugins, Installationen oder Prüfunterdrückung. Bei Typfehlern werden Laufzeittests nicht gestartet. Kein Nachweis für das gesamte Projekt.")
                            }
                        }
                        if value.build_profile != nil {
                            section("Freigegebener Build") {
                                Text("Die ausgewählten Code- und Schritttestdateien werden mit festen Einstellungen zu JavaScript kompiliert. Getestet werden diese erzeugten Dateien. Build und Laufzeitergebnis bleiben getrennt sichtbar.")
                                Text("Erzeugte Dateien bleiben als prüfbares Ergebnis im Verlauf. Projekt-Buildskripte und Paketinstallationen werden nicht gestartet; Originale erhalten keine Buildausgabe.")
                            }
                        }
                        if value.type_check == "not_run" {
                            section("TypeScript: Grenze der Prüfung") {
                                Text("Typangaben werden vor der Ausführung entfernt. Die App prüft Syntax und Laufzeittests, führt aber keine statische TypeScript-Typprüfung durch. Bestandene Tests bedeuten keine bestätigte Typsicherheit.").foregroundStyle(.orange)
                            }
                        }
                        section("Dateien und Schreibziele") {
                            if let workspace = value.workspace {
                                Text("Projektkopie: " + workspace.name).fontWeight(.medium)
                                Text(workspace.path).font(.system(.caption2, design: .monospaced)).textSelection(.enabled)
                            }
                            paths("Lesen in der Kopie", value.read_paths)
                            paths("Bearbeiten in der Kopie", value.write_paths.filter { !value.new_paths.contains($0) })
                            paths("Neu anlegen in der Kopie", value.new_paths)
                            paths("Unverändert testen", value.test_paths)
                            if value.focused_context == true {
                                Text("Gezielte Dateiausschnitte · vollständige Tests").fontWeight(.medium)
                                Text("Code- und Testdateien dürfen je bis 16 KiB umfassen. Nur passende Ausschnitte gehen in den begrenzten Modellinput. Vorschläge müssen exakt innerhalb tatsächlich gezeigter Stellen liegen. Tests verwenden vollständige Code-/Testdateien. Alle ausgewählten Dateiversionen werden geprüft.")
                            }
                            if let files = value.context_files, !files.isEmpty {
                                Text("Zusätzlich nur lesen · nicht in der Testansicht ausführen").fontWeight(.medium)
                                ForEach(files) { file in Text(file.path + " · \(file.bytes) Bytes").font(.system(.caption, design: .monospaced)) }
                            }
                            if let modules = value.build_modules, !modules.isEmpty {
                                Text("Unveränderte TypeScript-Module · Ausführung ausdrücklich erlauben").fontWeight(.medium).foregroundStyle(.orange)
                                Text("Diese vollständigen Dateien werden mitkompiliert und können beim Import im geschützten Testlauf ausgeführt werden. Sie bleiben unverändert. Das Modell erhält höchstens zwei passende Auszüge; vor der Originalübernahme werden die Modulversionen im Original erneut geprüft.")
                                ForEach(modules) { file in Text(file.path + " · \(file.bytes) Bytes").font(.system(.caption, design: .monospaced)) }
                            }
                            if let modules = value.test_dependencies, !modules.isEmpty {
                                Text("Testabhängigkeiten · Ausführung ausdrücklich erlauben").fontWeight(.medium).foregroundStyle(.orange)
                                Text("Startcode und Paketinitialisierungen können beim Import ausgeführt werden. Diese Dateien bleiben unverändert und sind keine Schreibziele. Relevante Auszüge können an das lokale Modell gehen.")
                                ForEach(modules) { file in Text(file.path + " · \(file.bytes) Bytes").font(.system(.caption, design: .monospaced)) }
                                if let layout = value.test_layout, !layout.isEmpty {
                                    DisclosureGroup("Ausgeschlossene, bisher nicht vorhandene Paketinitialisierungen") {
                                        ForEach(layout, id: \.self) { Text($0).font(.system(.caption2, design: .monospaced)) }
                                    }
                                }
                            }
                            if !value.document_ids.isEmpty {
                                Text("\(value.document_ids.count) ausgewählte Bibliotheksdokumente · nur lesen")
                                ForEach(value.document_ids, id: \.self) { Text($0.uuidString).font(.system(.caption2, design: .monospaced)) }
                            }
                            Text("Originale werden erst nach gesonderter Dateiübernahme im Review geändert.")
                        }
                        if let contextPreview {
                            section(value.focused_context == true ? "Voraussichtlicher Code- und Testkontext" : "Voraussichtlicher Zusatzkontext") {
                                Text("Dies ist die Vorschau zum Auftrag. Testbefunde können bei späteren Versuchen andere Stellen derselben freigegebenen Dateiversionen auswählen. " + (value.focused_context == true ? "Je Code-/Testdatei wird ein begrenztes Fenster vorbereitet; zusätzliche Referenzen bleiben auf höchstens zwei Auszüge begrenzt." : "Pro Versuch werden höchstens zwei Auszüge geladen."))
                                if let index = contextPreview.step_index { Text("Vorschau für den nächsten offenen Schritt \(index + 1). Spätere Schritte verwenden den dann gespeicherten und geprüften Dateistand.").font(.caption).foregroundStyle(.secondary) }
                                CodingContextLookupView(value: contextPreview.lookup)
                            }
                        }
                        section("Ausführung und Grenzen") {
                            Text("Profil: " + value.execution_profile)
                            Text("Gesamtbudget: \(value.budget_seconds / 60) Minuten · noch \(Int(value.remaining_seconds)) Sekunden")
                            Text("Noch \(value.remaining_tools) von \(value.tool_budget) Werkzeugaktionen")
                            if value.max_attempts > 0 {
                                Text("Höchstens \(value.max_attempts) Änderungsvorschläge je Coding-Schritt. " + (value.execution_profile.hasPrefix("javascript-node-") || value.execution_profile.hasPrefix("typescript-node-") ? "Fester Node-24.15.0-Testlauf und Syntaxprüfung vor dem Schreiben." : "Fester Python-unittest-Lauf.") + " Kein freier Shellzugriff, keine Zusatzpakete, keine Netzverbindung und keine Dateischreibrechte im Testprozess.")
                            } else { Text("Textanalyse: keine Befehle und keine Dateibearbeitung.") }
                            Text("Ein Auftrag gleichzeitig. Nach Freigabe wird dieser Auftrag eingereiht; das Fenster darf geschlossen werden. Abbruch erhält gespeicherte Ergebnisse.")
                        }
                        DisclosureGroup("Plan-Prüfsumme") { Text(value.plan_hash).font(.system(.caption2, design: .monospaced)).textSelection(.enabled) }
                        if !current { Text("Diese Ansicht ist veraltet oder der Auftrag wartet nicht mehr auf Freigabe. Bitte schließen und den aktuellen Auftrag prüfen.").foregroundStyle(.orange) }
                    }
                    if let error { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
                    if let error = client.error { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            if loading { ProgressView("Geprüfte Plandaten werden geladen …") }
            Divider().overlay(AgentTheme.accent.opacity(0.12))
            Label("Du gibst nur diesen Plan frei. Originaldateien werden hier nicht geändert.", systemImage: "checkmark.shield")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Erneut laden") { Task { await load() } }.disabled(loading || client.working || !connected)
                Spacer()
                Button(client.working ? "Wird eingereiht …" : "Diesen Plan freigeben & einreihen") {
                    guard let preview else { return }
                    Task { if await client.approve(preview) { dismiss() } }
                }.buttonStyle(.borderedProminent).tint(AgentTheme.action)
                    .disabled(loading || client.working || !connected || !current)
            }
        }.padding(24).frame(minWidth: 660, idealWidth: 760, minHeight: 560, idealHeight: 760)
            .interactiveDismissDisabled(client.working)
            .task(id: runID) { await load() }
    }
    private func load() async {
        guard !loading else { return }
        loading = true; error = nil; preview = nil; contextPreview = nil
        defer { loading = false }
        do {
            let value = try await client.approvalPreview(runID)
            if value.focused_context == true || value.context_files?.isEmpty == false || value.test_dependencies?.isEmpty == false || value.build_modules?.isEmpty == false {
                let context = try await client.codingContextPreview(runID)
                guard context.run_id == runID && context.plan_hash == value.plan_hash else { throw ArchiveFailure.invalid }
                contextPreview = context
            }
            preview = value
        }
        catch { self.error = error.localizedDescription }
    }
    private func section<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: sectionIcon(title)).font(.headline).foregroundStyle(.primary)
            content().font(.callout).foregroundStyle(.secondary)
        }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.primary.opacity(0.08), lineWidth: 1))
    }
    private func sectionIcon(_ title: String) -> String {
        switch title {
        case "Auftrag und Schritte": "list.bullet.rectangle"
        case "Modell und Datenziel": "cpu"
        case "Dateien und Schreibziele": "folder"
        case "Ausführung und Grenzen": "timer"
        default: "checkmark.shield"
        }
    }
    @ViewBuilder private func paths(_ label: String, _ values: [String]) -> some View {
        if !values.isEmpty {
            Text(label).fontWeight(.medium)
            ForEach(values, id: \.self) { Text($0).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }
        }
    }
}
