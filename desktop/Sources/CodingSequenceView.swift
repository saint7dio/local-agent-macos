import SwiftUI

private struct CodingSlot: Identifiable {
    let number: Int
    var id: Int { number }
    static let all = (1...4).map { CodingSlot(number: $0) }
}

struct CodingStepTestsView: View {
    let steps: [String]
    let available: Set<String>
    @Binding var selections: [Set<String>]
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Prüfungen pro Coding-Schritt").font(.headline)
            Text("Zwei bis vier Schritte. Bereits geprüfte Testdateien bleiben in allen späteren Schritten enthalten. Der letzte Schritt prüft alle gewählten Tests. Gleiche Schreibziele für die ganze Folge.").font(.caption).foregroundStyle(.secondary)
            ForEach(CodingSlot.all.prefix(min(steps.count, 4))) { slot in
                let index = slot.number - 1
                VStack(alignment: .leading, spacing: 6) {
                    Text("\(slot.number). " + steps[index]).font(.callout)
                    ForEach(available.sorted(), id: \.self) { path in
                        let inherited = selections.prefix(index).contains { $0.contains(path) }
                        let final = slot.number == steps.count
                        Toggle(path, isOn: Binding(get: { selections[index].contains(path) }, set: { checked in
                            if checked {
                                for following in index..<4 { selections[following].insert(path) }
                            } else { selections[index].remove(path) }
                        })).toggleStyle(.checkbox).font(.system(.caption, design: .monospaced))
                            .disabled(final || inherited || (selections[index].count == 1 && selections[index].contains(path)))
                    }
                }
            }
            Text("Änderungen an Schrittanzahl oder Testauswahl setzen die Zuordnung zurück. Bei Fehlern stoppt die Folge. Pause gilt nach einem vollständigen Coding-Schritt einschließlich seiner Tests.").font(.caption2).foregroundStyle(.secondary)
        }
    }
}

struct CodingReportSelection: Identifiable {
    let id: UUID
    let runID: UUID
}

struct CodingReportView: View {
    @ObservedObject var client: TaskClient
    let selection: CodingReportSelection
    @Environment(\.dismiss) private var dismiss
    @State private var report: CodingTestReport?
    @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Gespeicherter Testbericht").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if let report {
                Text(codingTestLabel(report.status) + " · \(report.tests_run) Tests · Exit \(report.exit_code)")
                TypeCheckResultLabel(report: report)
                BuildResultView(client: client, report: report, runID: selection.runID)
                ScrollView { Text(report.log.isEmpty ? "Keine zusätzliche Testausgabe." : report.log).font(.system(.body, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
            } else if let error { Text(error).foregroundStyle(.orange) }
            else { ProgressView("Bericht laden …") }
        }.padding(24).frame(minWidth: 650, minHeight: 420)
            .task(id: selection.id) {
                do { report = try await client.testReport(runID: selection.runID, artifactID: selection.id) }
                catch { self.error = error.localizedDescription }
            }
    }
}

struct TypeCheckResultLabel: View {
    let report: CodingTestReport
    var body: some View {
        if let status = report.type_check {
            if status == "not_run" {
                Text("Keine statische TypeScript-Typprüfung").font(.caption).foregroundStyle(.orange)
            } else {
                Text("Typprüfung " + (report.compiler ?? "") + ": " + (status == "passed" ? "bestanden" : "fehlgeschlagen") + " · Laufzeittests: " + (report.runtime_tests == "not_run" ? "nicht gestartet" : codingTestLabel(report.runtime_tests ?? report.status)))
                    .font(.caption).foregroundStyle(status == "passed" ? Color.secondary : Color.orange)
            }
        }
    }
}
