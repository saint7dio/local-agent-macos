import SwiftUI

struct ProjectSearchHit: Decodable, Identifiable, Sendable {
    var id: String { path + ":" + String(line) }
    let path: String; let line: Int; let snippet: String
}
struct ProjectContentSearch: Decodable, Sendable {
    let items: [ProjectSearchHit]; let query: String
    let scanned_files: Int; let total_files: Int; let scanned_bytes: Int
    let skipped_large: Int; let skipped_binary: Int; let unreadable_files: Int
    let not_scanned_files: Int; let limited: Bool
}

struct ProjectContentSearchView: View {
    @ObservedObject var client: ProjectClient
    @State private var expanded = false
    @State private var query = ""
    var body: some View {
        DisclosureGroup("In freigegebenen Dateiinhalten suchen", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    TextField("Wort, Funktion oder Fehlermeldung", text: $query).textFieldStyle(.roundedBorder)
                        .onSubmit { runSearch() }
                    Button(client.searchingContent ? "Sucht …" : "Inhalte suchen") { runSearch() }
                        .disabled(client.searchingContent || query.utf8.count < 2)
                }
                Text("Nur die private Kopie, ohne Modellaufruf. Wörtliche Suche, keine regulären Ausdrücke. Ein Treffer öffnet die umgebenden Zeilen.").font(.caption).foregroundStyle(.secondary)
                if let result = client.contentSearch {
                    Text("Suchergebnis für: " + result.query).font(.caption).foregroundStyle(.secondary)
                    Text("\(result.items.count) Treffer · \(result.scanned_files) Dateien geprüft · \(result.scanned_bytes) Bytes").font(.caption)
                    if result.limited || result.not_scanned_files > 0 {
                        Text("Begrenztes Suchergebnis: höchstens 200 Dateien, 8 MiB und 80 Treffer. Suche ist möglicherweise unvollständig.").font(.caption).foregroundStyle(.orange)
                    }
                    if result.skipped_large + result.skipped_binary + result.unreadable_files > 0 {
                        Text("Übersprungen: \(result.skipped_large) große, \(result.skipped_binary) binäre und \(result.unreadable_files) nicht sicher lesbare Dateien.").font(.caption).foregroundStyle(.secondary)
                    }
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 7) {
                            ForEach(result.items) { hit in
                                Button {
                                    Task { await client.readRange(path: hit.path, start: max(1, hit.line - 5), end: hit.line + 5) }
                                } label: {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(hit.path + ":" + String(hit.line)).foregroundStyle(AgentTheme.accent)
                                        Text(hit.snippet).lineLimit(2).foregroundStyle(.secondary)
                                    }.font(.system(.caption, design: .monospaced)).frame(maxWidth: .infinity, alignment: .leading)
                                }.buttonStyle(.plain)
                            }
                        }
                    }.frame(maxHeight: 150)
                }
            }.padding(.top, 8)
        }
        .onChange(of: client.selected?.id) { query = ""; expanded = false }
    }
    private func runSearch() {
        guard !client.searchingContent, query.utf8.count >= 2 else { return }
        Task { await client.searchContents(query) }
    }
}

struct ProjectRangeControls: View {
    @ObservedObject var client: ProjectClient
    let text: ProjectText
    @State private var start = 1
    @State private var end = 20
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Zeilen")
                TextField("Von", value: $start, format: .number.grouping(.never)).frame(width: 65)
                    .accessibilityLabel("Erste Zeile")
                Text("bis")
                TextField("Bis", value: $end, format: .number.grouping(.never)).frame(width: 65)
                    .accessibilityLabel("Letzte Zeile")
                Button("Auszug laden") { Task { await client.readRange(path: text.path, start: start, end: end) } }
                    .disabled(start < 1 || end < start || end - start >= 80)
            }.textFieldStyle(.roundedBorder).font(.caption)
            Text("Bis 80 Zeilen / 8 KiB aus einer Textdatei bis 2 MiB. Nur der geladene Auszug wird beim anschließenden Chatstart angehängt; der tatsächlich verwendete Modellkontext bleibt separat begrenzt.").font(.caption2).foregroundStyle(.secondary)
        }
        .onChange(of: text.path, initial: true) { start = text.start_line ?? 1; end = text.end_line ?? 20 }
        .onChange(of: text.start_line) { start = text.start_line ?? 1; end = text.end_line ?? 20 }
        .onChange(of: text.end_line) { end = text.end_line ?? 20 }
    }
}
