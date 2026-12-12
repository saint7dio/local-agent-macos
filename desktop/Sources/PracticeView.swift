import SwiftUI

struct PracticeProvenance: Decodable, Sendable { let lesson_id: String; let fingerprint: String }
struct PracticeDraft: Decodable, Sendable {
    let title: String; let steps: [String]; let coding: Bool; let coding_language: String
    let static_typecheck: Bool; let build_check: Bool; let focused_context: Bool
    let write_paths: [String]; let test_paths: [String]; let dependency_paths: [String]
    let coding_step_tests: [[String]]; let budget_seconds: Int
    var supported: Bool {
        coding && coding_language == "typescript" && static_typecheck && build_check && focused_context
        && steps.count == 2 && budget_seconds == 600
        && Set(write_paths) == Set(["scale.mts", "score.mts"]) && write_paths.count == 2
        && Set(test_paths) == Set(["scale.test.mts", "score.test.mts"]) && test_paths.count == 2
        && Set(dependency_paths) == Set(["bonus.mts", "math.mts"]) && dependency_paths.count == 2
        && coding_step_tests == [["scale.test.mts"], ["scale.test.mts", "score.test.mts"]]
    }
}
struct PracticeReadiness: Decodable, Sendable { let node: String; let compiler: String; let local_model_checked: Bool }
struct PracticePreview: Decodable, Sendable {
    let version: Int; let ticket: UUID; let lesson_id: String; let title: String; let fingerprint: String
    let files: [CodingContextFile]; let draft: PracticeDraft; let readiness: PracticeReadiness
    let source_parent: String; let expires_in_seconds: Int
}
struct PreparedPractice: Decodable, Sendable {
    let version: Int; let lesson_id: String; let workspace: ProjectRecord; let draft: PracticeDraft
    let execution_started: Bool; let approval_created: Bool
    var supported: Bool {
        version == 1 && lesson_id == "typescript-modules-v1" && draft.supported
        && workspace.practice?.lesson_id == lesson_id && !execution_started && !approval_created
    }
}

struct PracticeView: View {
    let projects: ProjectClient
    let prepared: (PreparedPractice) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var preview: PracticePreview?
    @State private var loading = false
    @State private var working = false
    @State private var consent = false
    @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Coding sicher ausprobieren").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.disabled(working).keyboardShortcut(.cancelAction)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Eine kleine Übung mit absichtlichen Rechenfehlern. Du lernst Projektkopie, Freigabe, Tests und Review kennen.").font(.callout)
                    if let preview {
                        PracticeRolesView(draft: preview.draft)
                        Text("Lokale Build-Werkzeuge geprüft. Für die spätere Ausführung muss dein lokales Coding-Modell bereitstehen.").font(.caption).foregroundStyle(.secondary)
                        DisclosureGroup("Werkzeugversionen") { Text("Node " + preview.readiness.node + " · TypeScript " + preview.readiness.compiler) }.font(.caption).foregroundStyle(.secondary)
                        Text("Neue Übungsdateien werden in einem eigenen Unterordner angelegt:").font(.caption)
                        Text(preview.source_parent).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        Text("Die App importiert anschließend eine separate Projektkopie und füllt einen Entwurf aus. Aufgaben werden erst nach deiner weiteren Planfreigabe ausgeführt. Deine normale Texteingabe bleibt gespeichert.").font(.callout)
                        Toggle("Eigene Übungsdateien anlegen und als Projektkopie importieren", isOn: $consent).toggleStyle(.checkbox)
                        Text("Jede neue Übungsrunde erhält einen eigenen Ordner. Bestehende Projektdateien werden nicht überschrieben. Ein fertiger Auftragslauf ist noch kein unabhängig geprüftes Projektziel.").font(.caption).foregroundStyle(.secondary)
                    } else if loading { ProgressView("Übung und lokale Werkzeuge prüfen …") }
                    if let error {
                        Text(error).foregroundStyle(.orange)
                        Button("Erneut prüfen") { Task { await load() } }.disabled(working || loading)
                    }
                }.padding(.trailing, 8)
            }
            HStack {
                Text("Anfangs fehlgeschlagene Tests sind bei dieser Übung beabsichtigt.").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button(working ? "Wird vorbereitet …" : "Übungsentwurf vorbereiten") {
                    guard let preview else { return }
                    working = true; error = nil
                    Task {
                        defer { working = false }
                        do {
                            let value = try await projects.preparePractice(preview)
                            guard value.supported else { throw ArchiveFailure.invalid }
                            prepared(value); dismiss()
                        } catch { self.error = error.localizedDescription }
                    }
                }.buttonStyle(.borderedProminent).tint(AgentTheme.action)
                    .disabled(!consent || working || loading || preview?.draft.supported != true)
            }
        }.padding(26).frame(width: 720, height: 590).interactiveDismissDisabled(working)
            .task { await load() }
    }
    @MainActor private func load() async {
        loading = true; consent = false; preview = nil; error = nil
        defer { loading = false }
        do {
            let value = try await projects.practicePreview()
            guard value.version == 1, value.lesson_id == "typescript-modules-v1", value.draft.supported else { throw ArchiveFailure.invalid }
            preview = value
        } catch { self.error = error.localizedDescription }
    }
}

struct PracticeRolesView: View {
    let draft: PracticeDraft
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Zwei Schritte · zehn Minuten · lokales Coding-Modell", systemImage: "graduationcap").font(.headline)
            Text("Bearbeiten: " + draft.write_paths.joined(separator: ", "))
            Text("Unveränderte Tests: " + draft.test_paths.joined(separator: ", "))
            Text("Unveränderte Zusatzmodule: " + draft.dependency_paths.joined(separator: ", "))
            Text("Zusatzmodule können beim Import im geschützten Testlauf ausgeführt werden. Sie sind keine Schreibziele.").foregroundStyle(.orange)
        }.font(.caption).padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}

struct PracticeNextStepView: View {
    let state: String
    let tests: String
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Label("Dein Übungsablauf", systemImage: "graduationcap").font(.headline)
            if state == "awaiting_approval" {
                Text("Als Nächstes: Freigabe öffnen und Dateien, Modellauszüge und Zugriffe prüfen. Erst die Bestätigung reiht den Auftrag ein.")
            } else if state == "completed" {
                Text(tests == "passed" ? "Prüfungen bestanden. Öffne jetzt die Testberichte und Build-Dateien und prüfe anschließend den Diff." : "Schritte beendet. Prüfergebnisse und Änderungen zuerst selbst prüfen.")
                Text("Originalübernahme ist optional und betrifft hier die eigens angelegten Übungsdateien. Danach kannst du den Auftrag archivieren. Dein Urteil über das Ergebnis bleibt eine eigene Entscheidung.")
            } else if ["failed", "cancelled", "interrupted", "budget_exceeded"].contains(state) {
                Text("Lies zuerst Fehler und erhaltene Zwischenstände. Eine neue Übungsrunde erstellt frische Dateien; vorhandene Ergebnisse werden nicht zurückgesetzt.")
            } else {
                Text("Verfolge die Werkzeugaktionen und Tests. Pause gilt nach einem vollständigen Schritt; Abbrechen erhält den Zwischenstand.")
            }
        }.font(.callout).padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
    }
}
