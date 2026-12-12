import SwiftUI

struct BuildOutputSummary: Decodable, Sendable {
    let path: String; let source: String; let sha256: String; let bytes: Int
}
struct BuildOutputFile: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let source: String; let sha256: String; let code: String
}
struct BuildArtifact: Decodable, Sendable {
    let version: Int; let id: UUID; let run_id: UUID; let step_id: UUID
    let compiler: String; let build_profile: String
    let read_only_modules: [String]?
    let files: [BuildOutputFile]; let file_hashes: [String: String]
}

struct BuildResultView: View {
    let client: TaskClient
    let report: CodingTestReport
    let runID: UUID
    @State private var selection: CodingReportSelection?
    var body: some View {
        if let status = report.build_status {
            VStack(alignment: .leading, spacing: 6) {
                Text("Build: " + (status == "passed" ? "bestanden" : "fehlgeschlagen") + (status == "passed" ? " · \(report.build_outputs?.count ?? 0) erzeugte Dateien" : ""))
                    .font(.caption).foregroundStyle(status == "passed" ? Color.secondary : Color.orange)
                if let artifactID = report.build_artifact_id {
                    Button("Build-Dateien ansehen …") { selection = CodingReportSelection(id: artifactID, runID: runID) }
                        .font(.caption)
                }
            }
            .sheet(item: $selection) { item in BuildArtifactView(client: client, selection: item) }
        }
    }
}

private struct BuildArtifactView: View {
    let client: TaskClient
    let selection: CodingReportSelection
    @Environment(\.dismiss) private var dismiss
    @State private var artifact: BuildArtifact?
    @State private var selectedPath = ""
    @State private var error: String?
    private var file: BuildOutputFile? { artifact?.files.first(where: { $0.path == selectedPath }) }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Erzeugte Build-Dateien").font(.title2)
                Spacer()
                Button("Schließen") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Text("Gespeicherter Build dieses Prüflaufs. Diese Ansicht zeigt Dateien an und startet keinen Code.")
                .font(.callout).foregroundStyle(.secondary)
            if let artifact {
                Text("TypeScript " + artifact.compiler + " · \(artifact.files.count) JavaScript-Dateien").font(.caption)
                Picker("Build-Datei", selection: $selectedPath) {
                    ForEach(artifact.files) { item in Text(item.path).tag(item.path) }
                }
                if let file {
                    if artifact.read_only_modules?.contains(file.source) == true { Label("Unverändertes Zusatzmodul", systemImage: "lock").font(.caption).foregroundStyle(.secondary) }
                    Text("Quelle: " + file.source).font(.caption).foregroundStyle(.secondary)
                    DisclosureGroup("Dateiversionen") {
                        Text("Quellhash: " + (artifact.file_hashes[file.source] ?? "Fehlt"))
                        Text("Buildhash: " + file.sha256)
                    }.font(.system(.caption2, design: .monospaced)).textSelection(.enabled)
                    ScrollView([.horizontal, .vertical]) {
                        Text(file.code).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            } else if let error { Text(error).foregroundStyle(.orange) }
            else { ProgressView("Build laden …") }
        }.padding(24).frame(minWidth: 700, minHeight: 460)
            .task(id: selection.id) {
                do {
                    let value = try await client.buildArtifact(runID: selection.runID, artifactID: selection.id)
                    guard value.version == 1, value.id == selection.id, value.run_id == selection.runID else {
                        error = "Buildausgabe passt nicht zu diesem Auftrag."; return
                    }
                    artifact = value; selectedPath = value.files.first?.path ?? ""
                } catch { self.error = error.localizedDescription }
            }
    }
}
