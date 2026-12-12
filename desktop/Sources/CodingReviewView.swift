import SwiftUI

func codingTestLabel(_ state: String) -> String {
    switch state {
    case "passed": return "Bestanden laut Testlauf"
    case "failed": return "Fehlgeschlagen"
    case "partial": return "Zwischentests bestanden · Folge noch offen"
    case "error": return "Ausführungsfehler"
    case "not_run": return "Nicht ausgeführt"
    default: return "Teststatus unbekannt"
    }
}

struct CodingFileSelection: View {
    let files: [ProjectFile]
    @Binding var writePaths: Set<String>
    @Binding var testPaths: Set<String>
    var language = "python"
    private var suffix: String { language == "typescript" ? ".mts" : language == "javascript" ? ".mjs" : ".py" }
    private var supported: [ProjectFile] { files.filter { !$0.excluded && !$0.directory && $0.path.hasSuffix(suffix) } }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Freigabe pro Auftrag").font(.headline)
            Text(language != "python" ? "Bis zu zwei vorhandene \(suffix)-Module bearbeiten und bis zu zwei *.test\(suffix)-Dateien unverändert ausführen. Keine Pakete oder neuen Dateien. " + (language == "typescript" ? "Statische Typprüfung optional aktivieren; Zusatzmodule beim Build separat freigeben." : "") : "Bis zu zwei Module bearbeiten und bis zu zwei test_*.py-Dateien unverändert ausführen. Unterordner sind möglich; insgesamt höchstens zwei Schreibziele einschließlich neuer Dateien. Keine Zusatzpakete oder Dateischreibzugriffe durch Tests.")
                .font(.caption).foregroundStyle(.secondary)
            ForEach(supported) { file in
                let isTest = language != "python" ? file.path.hasSuffix(".test" + suffix) : file.path.split(separator: "/").last?.hasPrefix("test_") == true
                Toggle((isTest ? "Testen · " : "Bearbeiten · ") + file.path, isOn: Binding(get: {
                    isTest ? testPaths.contains(file.path) : writePaths.contains(file.path)
                }, set: { checked in
                    if isTest { if checked { if testPaths.count < 2 { testPaths.insert(file.path) } } else { testPaths.remove(file.path) } }
                    else { if checked { if writePaths.count < 2 { writePaths.insert(file.path) } } else { writePaths.remove(file.path) } }
                })).toggleStyle(.checkbox).font(.system(size: 12, design: .monospaced))
                    .disabled(isTest ? testPaths.count >= 2 && !testPaths.contains(file.path) : writePaths.count >= 2 && !writePaths.contains(file.path))
            }
            if supported.isEmpty { Text("Keine passenden \(suffix)-Dateien in dieser Auswahl. Zuerst ein kleines eigenes Beispiel importieren.").font(.caption).foregroundStyle(.secondary) }
        }
    }
}

struct CodingReviewView: View {
    @ObservedObject var client: TaskClient
    @Environment(\.dismiss) private var dismiss
    @State private var selection: CodingReviewFile?
    @State private var resetCopy = false
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                Label("Änderungen prüfen", systemImage: "doc.text.magnifyingglass").font(.title2).fontWeight(.semibold)
                Spacer()
                Button("Schließen") { dismiss() }.keyboardShortcut(.cancelAction).disabled(client.working)
            }
            Text("Datei für Datei prüfen. Erst die Übernahme verändert das Original.")
                .font(.callout).foregroundStyle(.secondary)
            if client.working { ProgressView("Review wird verarbeitet …") }
            if !client.adoptionMessage.isEmpty { Label(client.adoptionMessage, systemImage: "checkmark.circle").foregroundStyle(AgentTheme.accent) }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 20) {
                    if let run = client.document?.run {
                        Text(run.title).font(.headline).textSelection(.enabled)
                        RunOutcomeSummary(state: run.state, tests: run.tests, coding: true, hasTestHistory: run.hasTestHistory)
                    }
                    DisclosureGroup("Original und Kopie · so funktioniert die Übernahme") {
                        Text("Der Diff vergleicht die aktuelle Originaldatei mit der bearbeiteten Projektkopie. Jede Datei wird einzeln übernommen. Spätere Nutzeränderungen blockieren die Übernahme; die vorherige Originalfassung wird im lokalen Übernahmeprotokoll gesichert. Verwerfen setzt nur die gewählte Datei in der Kopie zurück. Frühere Testergebnisse bleiben erhalten und sind keine erneute Prüfung nach der Übernahme.")
                            .font(.callout).foregroundStyle(.secondary).padding(.top, 8)
                    }.font(.callout)
                    if client.reviewLoaded {
                        HStack {
                            Text(client.reviewFiles.count == 1 ? "1 Datei offen" : "\(client.reviewFiles.count) Dateien offen").font(.headline)
                            Spacer()
                            Text("− entfernt   + hinzugefügt").font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                        }
                    }
                    ForEach(client.reviewFiles) { file in
                        VStack(alignment: .leading, spacing: 10) {
                            Label(file.path, systemImage: file.change_type == "created" ? "doc.badge.plus" : "doc.text")
                                .font(.system(size: 14, weight: .semibold, design: .monospaced)).textSelection(.enabled)
                            Text((file.change_type == "created" ? "Neue Datei" : "Geänderte Datei") + " · " + codingTestLabel(file.tests))
                                .font(.caption).foregroundStyle(.secondary)
                            DisclosureGroup("Originalordner anzeigen") {
                                Text(file.source).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled).padding(.top, 6)
                            }.font(.caption)
                            ReviewChangesDisclosure(diff: file.diff)
                            Divider()
                            ViewThatFits(in: .horizontal) {
                                HStack { fileActions(file) }
                                VStack(alignment: .leading, spacing: 10) { fileActions(file) }
                            }.disabled(client.working || client.archived)
                        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(AgentTheme.line, lineWidth: 1))
                    }
                    if client.reviewLoaded && client.reviewFiles.isEmpty {
                        VStack(spacing: 10) {
                            Image(systemName: "doc.text.magnifyingglass").font(.title).accessibilityHidden(true)
                            Text("Keine offenen Dateiänderungen").font(.headline)
                            Text("Es gibt aktuell nichts ins Original zu übernehmen. Testberichte bleiben im Auftragsverlauf erhalten.")
                                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
                        }.frame(maxWidth: .infinity).padding(.vertical, 24)
                    }
                    if !client.reviewLoaded && !client.working { Text("Review konnte nicht geladen werden. Schließe diese Ansicht und prüfe die Fehlermeldung.").foregroundStyle(.secondary) }
                }
            }
            Divider()
            Label("Übernehmen und Verwerfen benötigen jeweils eine Bestätigung.", systemImage: "lock.shield")
                .font(.caption).foregroundStyle(.secondary)
        }.padding(24).frame(minWidth: 680, idealWidth: 820, minHeight: 480, idealHeight: 650)
            .background(AgentTheme.background)
            .interactiveDismissDisabled(client.working)
            .confirmationDialog(resetCopy ? "Änderung in der Projektkopie verwerfen?" : "Originaldatei ändern?", isPresented: Binding(get: { selection != nil }, set: { if !$0 { selection = nil } })) {
                if let file = selection {
                    Button(file.path + (resetCopy ? " in Kopie zurücksetzen" : " übernehmen"), role: .destructive) {
                        selection = nil
                        let reset = resetCopy
                        Task { await client.adopt(file, resetCopy: reset) }
                    }
                }
                Button("Abbrechen", role: .cancel) { selection = nil }
            } message: {
                if let file = selection {
                    if resetCopy { Text("Nur " + file.path + " in der Projektkopie wird auf den Stand vor diesem Auftrag zurückgesetzt. Originale bleiben durch diesen Vorgang unverändert. Frühere Testberichte bleiben im Verlauf erhalten.") }
                    else { Text(file.source + "/" + file.path + "\n" + codingTestLabel(file.tests) + ". Nur diese Datei wird angelegt beziehungsweise ersetzt; neue Dateien überschreiben kein bestehendes Ziel. Ein bestandener Test beweist nicht das gesamte Auftragsziel.") }
                }
            }
            .alert("Review", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
                Button("OK") { client.error = nil }
            } message: { Text(client.error ?? "") }
    }
    @ViewBuilder private func fileActions(_ file: CodingReviewFile) -> some View {
        Button("Ins Original übernehmen …", systemImage: "arrow.up.doc") { resetCopy = false; selection = file }
            .buttonStyle(.borderedProminent).tint(AgentTheme.action)
            .accessibilityLabel(file.path + " ins Original übernehmen")
        Button("In Kopie verwerfen …", systemImage: "arrow.uturn.backward") { resetCopy = true; selection = file }
            .accessibilityLabel(file.path + " in der Kopie verwerfen")
    }
}

private struct ReviewChangesDisclosure: View {
    let diff: String
    @State private var expanded = true
    var body: some View {
        DisclosureGroup("Änderungen im Detail", isExpanded: $expanded) {
            ReviewDiffView(text: diff).equatable().padding(.top, 8)
        }.font(.callout)
    }
}
