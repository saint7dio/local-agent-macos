import SwiftUI
import AppKit

struct CodingContextFile: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let sha256: String; let bytes: Int
}
struct CodingContextLookup: Decodable, Identifiable, Sendable {
    let id: UUID; let attempt: Int; let files: [TaskSource]
    let considered_files: Int; let source_bytes: Int; let used_bytes: Int; let budget_bytes: Int
    let mode: String?
}
struct CodingContextPreview: Decodable, Sendable {
    let run_id: UUID; let plan_hash: String; let lookup: CodingContextLookup
    let step_index: Int?
}

struct CodingContextSelection: View {
    let copyPath: String?
    let forbidden: Set<String>
    @Binding var paths: Set<String>
    var testDependencies = false
    var typescriptModules = false
    private var executable: Bool { testDependencies || typescriptModules }
    var otherCount = 0
    @State private var path = ""
    @State private var notice: String?
    var body: some View {
        DisclosureGroup((typescriptModules ? "Unveränderte TypeScript-Module · " : testDependencies ? "Testabhängigkeiten · " : "Zusätzlicher Lesekontext · ") + "\(paths.count) Dateien") {
            VStack(alignment: .leading, spacing: 10) {
                if typescriptModules {
                    Text("Zusatzmodule werden unverändert mitkompiliert. Beim Import kann ihr Startcode im geschützten Testlauf ausgeführt werden. Diese Dateien sind keine Schreibziele; nur benötigte vertrauenswürdige Module auswählen.").font(.caption).foregroundStyle(.orange)
                } else if testDependencies {
                    Text("Diese Python-Module dürfen unverändert in der geschützten Testumgebung importiert werden. Startcode und __init__.py können dabei ausgeführt werden. Nur vertrauenswürdige benötigte Module auswählen.").font(.caption).foregroundStyle(.orange)
                }
                Text(typescriptModules ? "Nur vorhandene .mts-Module, keine weiteren Tests oder Projektpakete. Relevante Auszüge gehen an das lokale Modell. Vor der Originalübernahme werden auch die gewählten Module im Original auf Änderungen geprüft." : testDependencies ? "Benötigte Paketinitialisierungen (__init__.py) ebenfalls ausdrücklich auswählen. Keine Paketinstallation, kein Netzwerk, keine Shell und keine Schreibrechte im Testprozess." : "Wähle Referenzdateien aus dieser Projektkopie. Vor jedem Vorschlag werden passende Stellen zum Auftrag und letzten Testfehler gesucht. Diese Dateien werden nicht bearbeitet und nicht in die ausführbare Testansicht kopiert.").font(.caption).foregroundStyle(.secondary)
                Text(typescriptModules ? "Bis zu 8 Module · je 16 KiB, zusammen 64 KiB · bis 600 Bytes Auszüge innerhalb des Modellbudgets" : executable ? "Je 16 KiB, zusammen 64 KiB · gemeinsam mit Lesekontext höchstens 8 Zusatzdateien · begrenzte Auszüge für das lokale Modell" : "Je 256 KiB, zusammen 1 MiB · gemeinsam höchstens 8 Zusatzdateien · bis 600 Bytes Auszüge innerhalb des Modellbudgets").font(.caption2).foregroundStyle(.secondary)
                Button("Dateien aus der Projektkopie auswählen …", action: choose).disabled(copyPath == nil || paths.count + otherCount >= 8)
                HStack {
                    TextField(typescriptModules ? "Relativen TypeScript-Modulpfad eingeben …" : testDependencies ? "Relativen Python-Modulpfad eingeben …" : "Oder relativen Kontextpfad eingeben …", text: $path).textFieldStyle(.roundedBorder).accessibilityLabel(executable ? "Relativer Pfad einer ausführbaren Testabhängigkeit" : "Zusätzlicher relativer Lesekontextpfad")
                    Button("Hinzufügen") { add([path.trimmingCharacters(in: .whitespacesAndNewlines)]); path = "" }.disabled(path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || paths.count + otherCount >= 8)
                }
                ForEach(paths.sorted(), id: \.self) { selected in
                    HStack {
                        Label(selected, systemImage: "doc.text").font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        Spacer()
                        Button("Entfernen") { paths.remove(selected) }.font(.caption)
                    }
                }
                Text(typescriptModules ? "Pfade, Ausschlüsse, Dateiversionen und Größen werden beim Planprüfen kontrolliert. Erst die folgende Freigabe erlaubt Lesen, Kompilieren und geschützte Ausführung dieser Module." : testDependencies ? "Pfade, Ausschlüsse, UTF-8, Paketstruktur und Dateiversionen werden beim Planprüfen kontrolliert. Erst die nachfolgende Planfreigabe erlaubt die Ausführung dieser Module." : "Pfade, Ausschlüsse, UTF-8 und Dateiversionen werden beim Planprüfen kontrolliert. Suche und Vorschau verändern keine Rechte. Ausführbare Module im separaten Bereich Testabhängigkeiten auswählen.").font(.caption2).foregroundStyle(.secondary)
                if let notice { Text(notice).font(.caption).foregroundStyle(.orange) }
            }.padding(.vertical, 8)
        }
    }
    private func add(_ values: [String]) {
        guard !values.isEmpty, values.allSatisfy({ !$0.isEmpty && !$0.hasPrefix("/") && !forbidden.contains($0) }), paths.union(values).count + otherCount <= 8 else {
            notice = "Gemeinsam bis zu acht Zusatzdateien wählen; Lesekontext, Testabhängigkeiten und Code-/Testziele müssen getrennt sein."; return
        }
        paths.formUnion(values); notice = nil
    }
    @MainActor private func choose() {
        guard let copyPath else { return }
        let panel = NSOpenPanel()
        panel.title = typescriptModules ? "Unverändert kompilierbare TypeScript-Module" : testDependencies ? "Unverändert ausführbare Python-Testmodule" : "Zusätzliche Referenzdateien der Projektkopie"
        panel.directoryURL = URL(fileURLWithPath: copyPath, isDirectory: true)
        panel.canChooseFiles = true; panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true; panel.resolvesAliases = false
        panel.begin { response in
            guard response == .OK else { return }
            let prefix = URL(fileURLWithPath: copyPath, isDirectory: true).standardizedFileURL.path + "/"
            let selected = panel.urls.map { $0.standardizedFileURL.path }
            guard selected.allSatisfy({ $0.hasPrefix(prefix) }) else { notice = "Nur Dateien aus der angezeigten Projektkopie wählen."; return }
            add(selected.map { String($0.dropFirst(prefix.count)) })
        }
    }
}

struct CodingContextLookupView: View {
    let value: CodingContextLookup
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("\(value.considered_files) erlaubte Dateien / \(value.source_bytes) Quellbytes geprüft · \(value.used_bytes) von \(value.budget_bytes) " + (value.mode == "focused-v1" ? "Bytes Modellinput vorbereitet" : "Zusatzbytes vorbereitet")).font(.caption).foregroundStyle(.secondary)
            if value.mode == "focused-v1" { Text("Das Modell erhält die gezeigten Ausschnitte. Tests verwenden vollständige Code-/Testdateien; nicht gezeigter Code bleibt bei exakten Ersetzungen erhalten.").font(.caption).foregroundStyle(.secondary) }
            ForEach(value.files) { file in
                VStack(alignment: .leading, spacing: 5) {
                    Text(file.path).font(.system(.caption, design: .monospaced)).fontWeight(.medium)
                    if file.test_dependency == true { Text("Testmodul · unveränderte Ausführung freigegeben").font(.caption2).foregroundStyle(.orange) }
                    if let start = file.start_line, let end = file.end_line { Text("Zeilen \(start)–\(end)").font(.caption2).foregroundStyle(AgentTheme.accent) }
                    Text(file.reason ?? (file.used_bytes == 0 ? "Nicht im Modellkontext enthalten" : "Bereitgestellter Auszug")).font(.caption2).foregroundStyle(.secondary)
                    if file.used_bytes > 0 { Text(file.excerpt).font(.system(size: 11, design: .monospaced)).textSelection(.enabled) }
                    if let hash = file.sha256 {
                        DisclosureGroup("Dateiversion") { Text(hash).font(.system(.caption2, design: .monospaced)).textSelection(.enabled) }.font(.caption2)
                    }
                }.padding(.vertical, 4)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
