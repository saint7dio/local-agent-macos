import SwiftUI
import UniformTypeIdentifiers

struct FilesView: View {
    @ObservedObject var client: DocumentsClient
    let connected: Bool
    let useInChat: (UUID,[String]) -> Void
    @State private var importer = false
    @State private var pathSheet = false
    @State private var newResult = false
    @State private var webSources = false
    @State private var path = ""
    @State private var dropping = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ViewThatFits(in: .horizontal) {
                HStack { libraryPicker; Spacer(minLength: 12); libraryActions }
                VStack(alignment: .leading, spacing: 12) { libraryPicker; libraryActions }
            }.disabled(!connected || client.working)
            Label(client.showResults ? "Vorbereitete Ergebnisse · erst prüfen, dann als neue Datei speichern" : "Private Importkopien · Originaldateien bleiben unverändert", systemImage: "lock.shield")
                .font(.callout).foregroundStyle(.secondary)
            DisclosureGroup("Dateitypen & Grenzen") {
                Text("Text/Code bis 512 KiB · PDF, DOCX und XLSX bis 8 MiB. Die Auswahl einer Datei startet keine Modellantwort. Nur ausgewählte oder zur Frage gefundene Auszüge werden später in den begrenzten Modellkontext übernommen. Bibliothekseinträge werden in Gruppen von 50 nachgeladen. Die Ergebnisliste zeigt bis zu 100 Einträge.")
                    .font(.caption).foregroundStyle(.secondary).padding(.top, 6)
            }.font(.caption)
            if !client.status.isEmpty { HStack { if client.working { ProgressView().controlSize(.small) }; Text(client.status).font(.callout) } }
            HSplitView {
                if client.showResults ? !client.results.isEmpty : !client.items.isEmpty {
                List {
                    if client.showResults {
                        ForEach(client.results) { result in
                            Button { Task { await client.openResult(result.id) } } label: {
                                LibraryItemLabel(title: result.title, detail: result.format.uppercased() + " · " + ByteCountFormatter.string(fromByteCount: Int64(result.size), countStyle: .file), symbol: "doc.badge.plus", selected: client.activeResult?.result.id == result.id)
                            }.buttonStyle(.plain).help(result.title)
                                .accessibilityAddTraits(client.activeResult?.result.id == result.id ? .isSelected : [])
                        }
                        if client.results.isEmpty { Text("Hier erscheinen deine vorbereiteten Ergebnisdateien.").foregroundStyle(.secondary) }
                    } else {
                        ForEach(client.items) { document in
                            Button { Task { await client.open(document.id) } } label: {
                                LibraryItemLabel(title: document.name, detail: document.format.uppercased() + " · \(document.section_count) Quellenabschnitte · " + ByteCountFormatter.string(fromByteCount: Int64(document.size), countStyle: .file), symbol: document.source_url == nil ? "doc.text" : "globe", selected: client.preview?.document.id == document.id)
                            }.buttonStyle(.plain).help(document.name)
                                .accessibilityAddTraits(client.preview?.document.id == document.id ? .isSelected : [])
                        }
                        if client.items.isEmpty { Text("Dateien hier ablegen oder über Hinzufügen auswählen.").foregroundStyle(.secondary) }
                        if client.hasMore { Button("Weitere Dateien") { Task { await client.more() } } }
                    }
                }.listStyle(.plain).scrollContentBackground(.hidden).frame(minWidth: 170, idealWidth: 210, maxWidth: 240)
                }
                Group {
                    if client.showResults {
                        if let result = client.activeResult { ResultDetailView(client: client, value: result) }
                        else { ContentUnavailableView("Ergebnis auswählen", systemImage: "doc.badge.plus", description: Text("Erst prüfen, dann unter einem neuen Namen speichern.")) }
                    } else if client.preview != nil { DocumentPreviewView(client: client, useInChat: useInChat) }
                    else { ContentUnavailableView("Deine Dateibibliothek", systemImage: "doc.on.doc", description: Text("Importiere eine Datei. Danach kannst du Quellen ansehen und gezielt in Chats oder Analyseaufgaben verwenden.")) }
                }.frame(minWidth: 330).padding(.leading, (client.showResults ? client.results.isEmpty : client.items.isEmpty) ? 0 : 16)
            }
        }.padding(.horizontal, 28).padding(.bottom, 24)
            .overlay { if dropping { RoundedRectangle(cornerRadius: 12).stroke(AgentTheme.accent, lineWidth: 3).padding(8).allowsHitTesting(false) } }
            .onDrop(of: [UTType.fileURL.identifier], isTargeted: $dropping) { providers in
                guard connected && !client.working else { return false }
                Task { let urls = await localDropURLs(providers); await client.importURLs(urls) }
                return true
            }
            .task { if connected { await client.refresh() } }
            .onChange(of: connected) { _, ready in if ready { Task { await client.refresh() } } }
            .fileImporter(isPresented: $importer, allowedContentTypes: DocumentsClient.types, allowsMultipleSelection: true) { result in
                switch result {
                case .success(let urls): Task { await client.importURLs(urls) }
                case .failure(let error):
                    let failure = error as NSError
                    if failure.domain != NSCocoaErrorDomain || failure.code != NSUserCancelledError {
                        client.error = "Die Dateiauswahl konnte nicht abgeschlossen werden. Bitte erneut versuchen."
                    }
                }
            }
            .sheet(isPresented: $pathSheet) {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Datei als private Kopie importieren").font(.title2)
                    Text("Nur die ausgewählte Datei wird gelesen. Makroformate und geschützte Zugangsdatenpfade sind gesperrt.").foregroundStyle(.secondary)
                    TextField("/absoluter/Pfad/datei.pdf", text: $path).textFieldStyle(.roundedBorder).accessibilityLabel("Dokumentpfad")
                    HStack {
                        Spacer()
                        Button("Abbrechen") { pathSheet = false }
                        Button("Importieren") {
                            let url = URL(fileURLWithPath: NSString(string: path).expandingTildeInPath)
                            pathSheet = false; Task { await client.importURLs([url]) }
                        }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }.padding(28).frame(width: 540)
            }
            .sheet(isPresented: $newResult) { ResultDraftView(client: client) }
            .sheet(isPresented: $webSources) {
                WebSourcesView(client: client.webSources, connected: connected) { id in
                    Task { client.showResults = false; await client.refresh(); await client.open(id) }
                }
            }
            .alert("Dateien", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
                Button("OK") { client.error = nil }
            } message: { Text(client.error ?? "") }
    }
    private var libraryPicker: some View {
        Picker("Dateibereich", selection: $client.showResults) {
            Text("Importkopien").tag(false); Text("Ergebnisse").tag(true)
        }.pickerStyle(.segmented).labelsHidden().frame(width: 240)
    }
    private var libraryActions: some View {
        HStack(spacing: 10) {
            Button("Ergebnis erstellen", systemImage: "doc.badge.plus") { newResult = true }
            Menu {
                Button("Dateien auswählen …") { importer = true }
                Button("Dateipfad eingeben …") { path = ""; pathSheet = true }
                Button("Öffentliche Webquelle lesen …") { webSources = true }
            } label: { Label("Hinzufügen", systemImage: "plus") }
        }.fixedSize(horizontal: true, vertical: false)
    }
}

struct DocumentPreviewView: View {
    @ObservedObject var client: DocumentsClient
    let useInChat: ((UUID,[String]) -> Void)?
    @State private var query = ""
    var body: some View {
        if let value = client.preview {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(value.document.name).font(.title2).fontWeight(.semibold).textSelection(.enabled)
                    if let url = value.document.source_url {
                        Text("Öffentliche Webquelle · lokale Momentaufnahme").font(.caption).foregroundStyle(AgentTheme.accent)
                        Text(url).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        if let time = value.document.fetched_at { Text("Abruf: " + time).font(.caption).foregroundStyle(.secondary) }
                    }
                    Text("Importkopie · \(value.document.section_count) Quellenabschnitte · \(ByteCountFormatter.string(fromByteCount: Int64(value.document.size), countStyle: .file))")
                        .font(.caption).foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 10) {
                        Label("Für den nächsten Chat", systemImage: "text.badge.checkmark").font(.headline)
                        Text(client.selectedSections.isEmpty ? "Automatisch · passende Auszüge werden erst zu deiner Frage gesucht. Wähle alternativ bis zu vier Abschnitte aus." : "\(client.selectedSections.count) von 4 Abschnitten ausgewählt · die Auswahl bleibt beim Suchen erhalten, auch wenn einzelne Abschnitte ausgeblendet werden.")
                            .font(.callout).foregroundStyle(.secondary)
                        Text("Erst deine Nachricht startet die KI. Die Vorschau erteilt keine Schreibrechte; auch ausgewählte Abschnitte werden nur als begrenzte Auszüge übergeben.")
                            .font(.caption).foregroundStyle(.secondary)
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 12) { contextActions(value, useInChat: useInChat) }
                            VStack(alignment: .leading, spacing: 10) { contextActions(value, useInChat: useInChat) }
                        }
                    }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                        .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: AgentTheme.controlRadius))
                    if !value.document.warnings.isEmpty {
                        DisclosureGroup("Hinweise zur Auswertung · \(value.document.warnings.count)") {
                            ForEach(Array(value.document.warnings.enumerated()), id: \.offset) { _,warning in Text(warning).font(.caption).foregroundStyle(.secondary).padding(.vertical, 3) }
                        }
                    }
                    HStack {
                        TextField("In Quellenabschnitten suchen", text: Binding(get: { query }, set: { query = String($0.prefix(200)) })).textFieldStyle(.roundedBorder).accessibilityLabel("Dokument durchsuchen")
                        if !query.isEmpty { Button("Suche löschen", systemImage: "xmark.circle") { query = "" }.labelStyle(.iconOnly).help("Dokumentsuche löschen") }
                    }
                    HStack {
                        Text("Quellenabschnitte").font(.headline)
                        Spacer()
                        Text("\(value.total) Treffer").font(.caption).foregroundStyle(.secondary).monospacedDigit()
                    }
                    if value.sections.isEmpty {
                        ContentUnavailableView("Keine passenden Abschnitte", systemImage: "doc.text.magnifyingglass", description: Text("Passe die Suche an. Eine bestehende Kontextauswahl bleibt erhalten."))
                    }
                    ForEach(value.sections) { source in
                        let selected = client.selectedSections.contains(source.id)
                        let reason = source.selectionUnavailableReason(selectedCount: client.selectedSections.count, selected: selected)
                        VStack(alignment: .leading, spacing: 9) {
                            Toggle(isOn: Binding(get: { selected }, set: { chosen in
                                client.selectedSections = source.applyingSelection(chosen, to: client.selectedSections)
                            })) {
                                Text(source.label + (source.method == "ocr" ? " · lokal erkannt" : ""))
                            }.toggleStyle(.checkbox).font(.headline)
                                .disabled(reason != nil).help(reason ?? "Diesen Abschnitt ausdrücklich als Kontext auswählen")
                            if let reason { Label(reason, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary) }
                            Text(source.text).font(.system(size: 13)).lineSpacing(4).textSelection(.enabled)
                            if source.truncated { Text("Vorschau auf 16 KiB gekürzt. Der Modellkontext ist separat begrenzt.").font(.caption).foregroundStyle(.secondary) }
                        }.padding(15).frame(maxWidth: .infinity, alignment: .leading).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(selected ? AgentTheme.accent : .clear))
                    }
                    if value.has_more { Button("Weitere Quellenabschnitte") { Task { await client.open(value.document.id, query: query, more: true) } } }
                }.padding(.trailing, 8)
            }
            .task(id: value.document.id.uuidString + "|" + query) {
                do { try await Task.sleep(for: .milliseconds(180)) } catch { return }
                await client.open(value.document.id, query: query)
            }
            .onChange(of: value.document.id) { _, _ in query = "" }
        }
    }
    @ViewBuilder private func contextActions(_ value: DocumentPage, useInChat: ((UUID, [String]) -> Void)?) -> some View {
        if let useInChat {
            Button(client.selectedSections.isEmpty ? "Neuen Chat öffnen" : "Chat mit Auswahl öffnen", systemImage: "bubble.left.and.bubble.right") {
                useInChat(value.document.id, client.selectedSections.sorted())
            }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(client.working)
                .help("Öffnet einen neuen Chat mit dieser Importkopie. Erst deine Nachricht startet die Modellantwort.")
        }
        if !client.selectedSections.isEmpty {
            Button("Auswahl zurücksetzen") { client.selectedSections = [] }.help("Zur automatischen Auswahl passender Auszüge zurückkehren")
        }
    }
}

struct ResultDetailView: View {
    @ObservedObject var client: DocumentsClient
    let value: ResultPage
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(value.result.title).font(.title2).fontWeight(.semibold)
                Label(value.result.format.uppercased() + " · " + ByteCountFormatter.string(fromByteCount: Int64(value.result.size), countStyle: .file) + " · vorbereitet", systemImage: "doc.badge.plus").foregroundStyle(.secondary)
                ForEach(Array(value.result.warnings.enumerated()), id: \.offset) { _,warning in Text(warning).font(.caption).foregroundStyle(.orange) }
                Button("Sichern unter …") { client.save(value.result) }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(client.working)
                Text("Inhaltsvorschau. Word-/PDF-Layout und Excel-Zellen können in ihrer Dateiansicht anders umbrechen. Export erstellt eine neue Datei; vorhandene Dateien werden nicht ersetzt.").font(.caption).foregroundStyle(.secondary)
                Text(value.preview).font(.system(size: 13)).lineSpacing(4).textSelection(.enabled).padding(16).frame(maxWidth: .infinity, alignment: .leading).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            }.padding(.trailing, 8)
        }
    }
}

struct ResultDraftView: View {
    @ObservedObject var client: DocumentsClient
    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var content: String
    @State private var format: String
    @State private var prepared = false
    private let draftKey: String
    init(client: DocumentsClient, text: String = "", draftID: String = "manual") {
        self.client = client
        draftKey = "documentDraft." + draftID
        _content = State(initialValue: UserDefaults.standard.string(forKey: draftKey + ".body") ?? text)
        _title = State(initialValue: UserDefaults.standard.string(forKey: draftKey + ".title") ?? "Lokales Ergebnis")
        _format = State(initialValue: UserDefaults.standard.string(forKey: draftKey + ".format") ?? "md")
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack { Text("Ergebnis vorbereiten").font(.title2).fontWeight(.semibold); Spacer(); Button("Schließen") { dismiss() }.keyboardShortcut(.cancelAction) }
            if prepared, let value = client.activeResult { ResultDetailView(client: client, value: value) }
            else {
                TextField("Titel", text: $title).textFieldStyle(.roundedBorder).accessibilityLabel("Ergebnistitel")
                Picker("Dateiformat", selection: $format) {
                    Text("Markdown").tag("md"); Text("CSV").tag("csv"); Text("Word").tag("docx"); Text("Excel").tag("xlsx"); Text("PDF").tag("pdf")
                }.pickerStyle(.segmented)
                Text(["csv","xlsx"].contains(format) ? "Kommagetrennte Tabelle mit einer Zeile pro Datensatz. Formeln werden als Text geschützt; nichts wird berechnet." : "Textausgabe mit eigenem Titel. Markdown bleibt im Markdown-Export erhalten; Word/PDF übernehmen Text ohne ursprüngliches Dokumentlayout.").font(.caption).foregroundStyle(.secondary)
                TextEditor(text: $content).font(.system(size: 13, design: .monospaced)).scrollContentBackground(.hidden).padding(10).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 10)).accessibilityLabel("Ergebnisinhalt")
                Text("\(content.utf8.count) von 65.536 UTF-8-Bytes · Entwurf wird auf diesem Mac zwischengespeichert").font(.caption).foregroundStyle(.secondary)
                Button("Datei vorbereiten") { Task { prepared = await client.prepare(title: title, content: content, format: format) } }
                    .buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(client.working || content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || content.utf8.count > 65536 || title.isEmpty)
            }
            if client.working { ProgressView(client.status).controlSize(.small) }
            else if !client.status.isEmpty { Text(client.status).font(.caption).foregroundStyle(.secondary) }
        }.padding(24).frame(minWidth: 680, idealWidth: 820, minHeight: 520, idealHeight: 680).background(AgentTheme.background)
            .onChange(of: content) { _, value in UserDefaults.standard.set(value, forKey: draftKey + ".body") }
            .onChange(of: title) { _, value in UserDefaults.standard.set(value, forKey: draftKey + ".title") }
            .onChange(of: format) { _, value in UserDefaults.standard.set(value, forKey: draftKey + ".format") }
            .alert("Ergebnis", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
                Button("OK") { client.error = nil }
            } message: { Text(client.error ?? "") }
    }
}

struct SourceChips: View {
    let sources: [SourceReference]
    @State private var quoted: SourceReference?
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack {
                ForEach(sources) { source in
                    Button { quoted = source } label: {
                        Label(source.name + " · " + source.label, systemImage: "text.magnifyingglass").lineLimit(1)
                    }.buttonStyle(.bordered).controlSize(.small).font(.caption)
                        .accessibilityLabel("Verwendeten Auszug öffnen: " + source.name + ", " + source.label)
                }
            }
        }
        .popover(item: $quoted) { source in
            VStack(alignment: .leading, spacing: 14) {
                Text(source.name).font(.headline)
                Text(source.label + " · [" + source.marker + "]").font(.caption).foregroundStyle(AgentTheme.accent)
                if let url = source.url { Text(url).font(.caption).textSelection(.enabled) }
                if let time = source.fetched_at { Text("Abruf: " + time).font(.caption2).foregroundStyle(.secondary) }
                Text("Dieser Auszug wurde für genau diese Antwort bereitgestellt. Der vollständige Text ist unter Dateien verfügbar.").font(.caption).foregroundStyle(.secondary)
                ScrollView { Text(source.excerpt ?? "Bei diesem älteren Eintrag ist kein separater Auszug gespeichert.").font(.system(size: 13)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.frame(maxHeight: 250)
                Button("Schließen") { quoted = nil }.keyboardShortcut(.cancelAction)
            }.padding(20).frame(width: 440)
        }
    }
}
