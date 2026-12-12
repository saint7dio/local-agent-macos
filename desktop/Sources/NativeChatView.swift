import SwiftUI
import UniformTypeIdentifiers

struct NativeChatView: View {
    @ObservedObject var client: ChatClient
    @ObservedObject var documents: DocumentsClient
    let servicesReady: Bool
    let connected: Bool
    let openProject: (UUID) -> Void
    @State private var showImporter = false
    @State private var showPath = false
    @State private var path = ""
    @State private var dropping = false
    @State private var showLibrary = false
    @State private var showInputInfo = false
    @State private var previewAttachment: ChatAttachment?
    @State private var resultDraft: ChatResultDraft?
    @FocusState private var focused: Bool
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    private var canAttach: Bool {
        !client.respondingHere && !client.working && client.document != nil && connected
    }

    var body: some View {
        VStack(spacing: 0) {
            if let name = client.document?.conversation.workspace_name, let id = client.document?.conversation.workspace_id {
                HStack { Button("Zum Projekt: " + name) { openProject(id) }; Text("Nur ausdrücklich hinzugefügte Dateien im Kontext").foregroundStyle(.secondary) }.font(.caption).padding(.top, 8)
            }
            HStack {
                Text(client.document?.conversation.title ?? "Dein lokaler Chat")
                    .font(.system(size: 13)).foregroundStyle(AgentTheme.secondaryText).lineLimit(1)
                    .help(client.document?.conversation.title ?? "Dein lokaler Chat")
                Spacer()
                Button { Task { await client.newConversation() } } label: { Label("Neuer Chat", systemImage: "square.and.pencil") }
                    .buttonStyle(.bordered).buttonBorderShape(.capsule).tint(AgentTheme.accent)
                    .disabled(client.working || !connected)
            }.padding(.horizontal, 32).padding(.bottom, 16)
            if client.document?.conversation.messages.isEmpty == true {
                VStack(alignment: .leading, spacing: 18) {
                    Spacer()
                    AgentMark(size: 48)
                    Text("Frag nach. Denk weiter.").font(.system(size: 29, weight: .semibold))
                    Text("Dieser Chat merkt sich den Gesprächsverlauf. Füge Text, Code, PDF, Word oder Excel hinzu und stelle Rückfragen. Alles bleibt lokal.")
                        .font(.system(size: 16)).foregroundStyle(.secondary).lineSpacing(5)
                    Text("Hier werden Fragen beantwortet. Dateien bearbeiten und Tests ausführen kannst du weiterhin über einen Auftrag.")
                        .font(.system(size: 13)).foregroundStyle(.secondary)
                    Spacer()
                }.frame(maxWidth: 600, alignment: .leading).padding(.horizontal, 36).frame(maxWidth: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 24) {
                            ChatMessagesView(messages: client.document?.conversation.messages ?? [], stream: client.stream) { message, text in resultDraft = ChatResultDraft(key: "chat." + message.id, text: text) }
                            Color.clear.frame(height: 1).id("latest-chat-message")
                        }.padding(.horizontal, 32).padding(.vertical, 24).frame(maxWidth: AgentTheme.readingWidth).frame(maxWidth: .infinity)
                    }
                    .onChange(of: client.document?.conversation.messages.count) { _, _ in proxy.scrollTo("latest-chat-message", anchor: .bottom) }
                    // Streaming never forces scroll position away from text the user is reading.
                }
            }
            if let context = client.document?.conversation.last_context {
                ChatContextView(context: context).padding(.horizontal, 32).padding(.top, 8)
            }
            if let document = client.document, !document.attachments.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                        ForEach(document.attachments) { attachment in
                            Toggle(isOn: Binding(get: { attachment.enabled }, set: { value in Task { await client.enable(attachment, enabled: value) } })) {
                                Label(attachment.name, systemImage: "doc.text").lineLimit(1)
                            }.toggleStyle(.checkbox).font(.system(size: 12))
                                .disabled(client.respondingHere || client.archived || client.working)
                                .padding(10).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 9))
                            if let id = attachment.document_id {
                                Button("Quellen") {
                                    Task {
                                        await documents.open(id)
                                        if documents.preview?.document.id == id { documents.selectedSections = Set(attachment.section_ids ?? []); previewAttachment = attachment }
                                    }
                                }.font(.caption).disabled(client.respondingHere || client.working).accessibilityLabel("Quellen von " + attachment.name)
                            }
                        }
                    }
                }.padding(.horizontal, 32).padding(.top, 10)
            }
            if client.archived {
                Label("Archivierte Ansicht · schreibgeschützt. Im Verlauf kannst du den Eintrag wiederherstellen.", systemImage: "archivebox")
                    .font(.system(size: 13)).foregroundStyle(.secondary).padding(24)
            } else { composer }
        }
        .overlay {
            if dropping {
                RoundedRectangle(cornerRadius: 12).stroke(AgentTheme.accent, lineWidth: 3).padding(8).allowsHitTesting(false)
            }
        }
        .onDrop(of: [UTType.fileURL.identifier], isTargeted: $dropping) { providers in
            guard let target = client.document?.conversation.id, !client.archived, !client.respondingHere else { return false }
            guard !client.working else { return false }
            Task { let urls = await localDropURLs(providers); for url in urls { await client.attach(url, to: target) } }
            return true
        }
        .task { if connected { await client.ensureConversation() } }
        .onChange(of: connected) { _, value in if value { Task { await client.ensureConversation() } } }
        .fileImporter(isPresented: $showImporter, allowedContentTypes: DocumentsClient.types, allowsMultipleSelection: true) { result in
            guard let target = client.document?.conversation.id else { return }
            switch result {
            case .success(let urls):
                Task { for url in urls.prefix(8) { await client.attach(url, to: target) } }
            case .failure: client.error = "Die Datei konnte nicht ausgewählt werden."
            }
        }
        .sheet(isPresented: $showPath) {
            VStack(alignment: .leading, spacing: 18) {
                Text("Datei als Kopie hinzufügen").font(.title2)
                Text("Nur diese Datei wird als private Kopie gelesen. Text/Code bis 512 KiB, PDF/DOCX/XLSX bis 8 MiB. Der Modellkontext enthält begrenzte Auszüge mit Quellenbezug.").foregroundStyle(.secondary)
                TextField("/absoluter/Pfad/datei.txt", text: $path).textFieldStyle(.roundedBorder)
                    .accessibilityLabel("Dateipfad")
                HStack {
                    Spacer()
                    Button("Abbrechen") { showPath = false }.keyboardShortcut(.cancelAction)
                    Button("Datei hinzufügen") {
                        guard let id = client.document?.conversation.id else { return }
                        let url = URL(fileURLWithPath: NSString(string: path).expandingTildeInPath)
                        showPath = false
                        Task { await client.attach(url, to: id) }
                    }.buttonStyle(.borderedProminent).disabled(path.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }.padding(28).frame(width: 520)
        }
        .sheet(isPresented: $showLibrary) {
            VStack(alignment: .leading, spacing: 16) {
                HStack { Text("Aus Dateibibliothek auswählen").font(.title2); Spacer(); Button("Schließen") { showLibrary = false } }
                HSplitView {
                    List(documents.items) { file in Button(file.name) { Task { await documents.open(file.id) } } }.frame(width: 210)
                    DocumentPreviewView(client: documents, useInChat: nil)
                }
                if let file = documents.preview?.document {
                    Button("Diese Datei zum Chat hinzufügen") {
                        guard let id = client.document?.conversation.id else { return }
                        let sections = documents.selectedSections.sorted(); showLibrary = false
                        Task { await client.linkDocument(file.id, sections: sections, to: id) }
                    }.buttonStyle(.borderedProminent).tint(AgentTheme.action)
                }
            }.padding(24).frame(minWidth: 740, minHeight: 560).task { await documents.refresh() }
        }
        .sheet(item: $previewAttachment) { attachment in
            VStack(alignment: .leading, spacing: 16) {
                HStack { Text("Quellen für diesen Chat").font(.title2); Spacer(); Button("Schließen") { previewAttachment = nil } }
                DocumentPreviewView(client: documents, useInChat: nil)
                Button("Auswahl für diesen Chat übernehmen") {
                    let ids = documents.selectedSections.sorted(); previewAttachment = nil
                    Task { await client.selectSections(attachment, ids: ids) }
                }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(client.archived || client.respondingHere)
            }.padding(24).frame(minWidth: 700, minHeight: 560)
        }
        .sheet(item: $resultDraft) { draft in ResultDraftView(client: documents, text: draft.text, draftID: draft.key) }
        .alert("Lokaler Chat", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
            Button("OK") { client.error = nil }
        } message: { Text(client.error ?? "") }
    }
    private var composer: some View {
        VStack(alignment: .leading, spacing: 10) {
            inputSurface
            HStack(spacing: 12) {
                modelStatus
                Spacer(minLength: 8)
                Button { showInputInfo = true } label: {
                    Label("Info & Zugriffe", systemImage: "info.circle")
                }
                .buttonStyle(.plain)
                .help("Dateiverarbeitung, Anhanggrenzen und Tastenkürzel")
                .popover(isPresented: $showInputInfo, arrowEdge: .top) {
                    inputInformation
                }
            }
            .font(.system(size: 12)).foregroundStyle(AgentTheme.secondaryText)
            if client.working {
                Label("Datei wird lokal verarbeitet …", systemImage: "clock")
                    .font(.caption).foregroundStyle(AgentTheme.secondaryText)
            }
            if client.running && !client.respondingHere, let id = client.activeConversationID {
                Button("Laufenden Chat öffnen") { Task { await client.open(id, readOnly: false) } }
                    .buttonStyle(.link).font(.caption)
            }
            if client.draft.utf8.count > 1600 {
                Text("Für das kleine lokale Modell bitte die Nachricht kürzen und längere Inhalte als Datei hinzufügen.")
                    .font(.caption).foregroundStyle(.orange)
            }
        }
        .padding(.horizontal, 32).padding(.top, 12).padding(.bottom, 20)
    }

    private var inputSurface: some View {
        HStack(alignment: .bottom, spacing: 12) {
            Menu {
                Button("Datei auswählen …") { showImporter = true }
                    .keyboardShortcut("a", modifiers: [.command, .shift])
                Button("Dateipfad eingeben …") { path = ""; showPath = true }
                Button("Aus Dateibibliothek …") { showLibrary = true }
            } label: {
                Image(systemName: "plus").font(.system(size: 17, weight: .medium))
                    .frame(width: 38, height: 38)
                    .contentShape(RoundedRectangle(cornerRadius: 10))
            }
            .menuStyle(.borderlessButton).menuIndicator(.hidden)
            .fixedSize().frame(width: 38, height: 38)
            .help("Datei hinzufügen (⌘⇧A)")
            .accessibilityLabel("Datei hinzufügen")
            .disabled(!canAttach)
            TextField("Nachricht schreiben oder Dateien hier ablegen …", text: $client.draft, axis: .vertical)
                .textFieldStyle(.plain).font(.system(size: 15)).lineLimit(1...5).padding(.vertical, 10)
                .focused($focused).disabled(client.working).accessibilityLabel("Chatnachricht")
                .onSubmit { if client.canSend && servicesReady && connected { Task { await client.send() } } }
            if client.respondingHere {
                Button { Task { await client.cancel() } } label: {
                    Image(systemName: "stop.fill").frame(width: 38, height: 38)
                        .background(Color.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
                }
                .buttonStyle(.plain).help("Antwort stoppen").accessibilityLabel("Antwort stoppen")
            } else {
                Button { Task { await client.send() } } label: {
                    Image(systemName: "arrow.up").font(.system(size: 17, weight: .semibold))
                        .foregroundStyle(client.canSend && servicesReady && connected ? .white : Color.secondary)
                        .frame(width: 38, height: 38)
                        .background(client.canSend && servicesReady && connected ? AgentTheme.action : Color.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
                }
                .buttonStyle(.plain).disabled(!client.canSend || !servicesReady || !connected)
                .help("Nachricht senden (⌘↩)")
                .keyboardShortcut(.return, modifiers: .command).accessibilityLabel("Chatnachricht senden")
            }
        }
        .padding(12)
        .agentGlass(in: RoundedRectangle(cornerRadius: 18))
        .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 18))
        .overlay {
            RoundedRectangle(cornerRadius: 18)
                .strokeBorder(focused ? AgentTheme.accent : Color.white.opacity(contrast == .increased ? 0.55 : 0.18), lineWidth: focused ? 2 : 1)
                .shadow(color: focused && !reduceTransparency && contrast != .increased ? AgentTheme.accent.opacity(0.30) : .clear, radius: 5)
                .allowsHitTesting(false)
        }
    }

    private var inputInformation: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Info & Zugriffe").font(.headline)
                Spacer()
                Button("Schließen") { showInputInfo = false }
                    .keyboardShortcut(.cancelAction)
            }
            VStack(alignment: .leading, spacing: 5) {
                Text("Dateizugriff").fontWeight(.semibold)
                Text("Hinzugefügte Dateien werden als lokale Kopien verarbeitet. Originaldateien bleiben unverändert.")
            }
            VStack(alignment: .leading, spacing: 5) {
                Text("Anhänge").fontWeight(.semibold)
                Text("Text, PDF, Word und Excel · bis zu 8 Dateien.")
                Text("Text und Code bis 512 KiB, PDF und Office bis 8 MiB je Datei.")
                    .foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 5) {
                Text("Tastatur").fontWeight(.semibold)
                Text("⌘⇧A · Datei auswählen\n⌘↩ · Nachricht senden")
            }
        }
        .font(.system(size: 13))
        .fixedSize(horizontal: false, vertical: true)
        .padding(20).frame(width: 360)
    }

    private var modelStatus: some View {
        Label(client.document?.conversation.model_title ?? localModelTitle(client.document?.conversation.model), systemImage: "cpu")
            .lineLimit(1)
            .help(client.running ? "Eine lokale Antwort läuft." : "Das für diesen Chat gewählte lokale Modell")
    }

}
private struct ChatResultDraft: Identifiable { let id = UUID(); let key: String; let text: String }

struct ChatMessagesView: View {
    let messages: [ChatMessage]
    let stream: ChatStream
    let export: (ChatMessage, String) -> Void
    var body: some View {
        ForEach(messages) { message in
            ChatMessageView(message: message, stream: stream) { export(message, $0) }.id(message.id)
        }
    }
}

private struct ChatMessageView: View {
    let message: ChatMessage
    let stream: ChatStream
    let export: (String) -> Void
    var body: some View {
        if message.role == "user" {
            HStack {
                Spacer(minLength: 50)
                Text(message.text).font(.system(size: 16)).textSelection(.enabled).lineSpacing(5)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(18).background(Color(white: 0.13), in: RoundedRectangle(cornerRadius: 13))
            }
        } else {
            HStack(alignment: .top, spacing: 16) {
                AgentMark(size: 36)
                VStack(alignment: .leading, spacing: 10) {
                    if message.state == "running" { LiveChatReply(message: message, stream: stream) }
                    else { AgentReply(text: message.text).equatable() }
                    if let warning = message.citation_warning { Label(warning, systemImage: "exclamationmark.circle").font(.caption).foregroundStyle(.orange) }
                    if let sources = message.sources, !sources.isEmpty { SourceChips(sources: sources) }
                    if message.state == "completed" {
                        Button { export(resultText(message.text, sources: message.sources, warning: message.citation_warning)) } label: {
                            Label("Als Datei exportieren …", systemImage: "square.and.arrow.up")
                        }.buttonStyle(.borderless).font(.system(size: 12))
                            .help("Vorschau öffnen und Ausgabeformat wählen; speichert noch keine Datei")
                    }
                    if !["completed","running"].contains(message.state) {
                        Label(message.state == "cancelled" ? "Antwort gestoppt · Teilantwort gespeichert" : "Antwort nicht vollständig · Teilantwort gespeichert", systemImage: "info.circle")
                            .font(.caption).foregroundStyle(.secondary)
                        if let error = message.error { Text(error).font(.caption).foregroundStyle(.secondary) }
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}

private struct LiveChatReply: View {
    let message: ChatMessage
    @ObservedObject var stream: ChatStream
    private var text: String { message.run_id == stream.runID ? stream.text : message.text }
    var body: some View {
        if text.isEmpty { ProgressView("Antwort wird vorbereitet …").controlSize(.small) }
        else {
            VStack(alignment: .leading, spacing: 8) {
                LiveReplyText(text: text)
                Text("Live-Antwort · Formatierung nach Abschluss").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

private struct ChatContextView: View {
    let context: ChatContext
    @State private var expanded = false
    var body: some View {
        DisclosureGroup(isExpanded: $expanded) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("\(context.history_message_ids.count) frühere Nachrichten verwendet. Der vollständige Verlauf bleibt gespeichert.")
                    if context.history_omitted > 0 { Text("\(context.history_omitted) ältere Nachrichten passen nicht vollständig in den Modellkontext.") }
                    if !context.summary.isEmpty { Text(context.summary).textSelection(.enabled) }
                    ForEach(context.files) { file in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(file.name).fontWeight(.medium)
                            Text(file.used_bytes == 0 ? "Nicht im aktuellen Kontext enthalten" : file.sources != nil ? "Extrahierte Dokumentauszüge · siehe Quellen; Layout und Bilder sind nicht enthalten" : file.truncated ? "Nur dieser Ausschnitt wurde verwendet" : "Vollständiger Textdateiinhalt verwendet")
                                .foregroundStyle(.secondary)
                            if !file.excerpt.isEmpty { Text(file.excerpt).font(.system(size: 11, design: .monospaced)).textSelection(.enabled) }
                            if let sources = file.sources {
                                ForEach(sources) { source in Text("[" + source.marker + "] " + source.label + (source.method == "ocr" ? " · OCR, am Original prüfen" : "")).font(.caption).foregroundStyle(AgentTheme.accent) }
                            }
                        }
                    }
                }.font(.system(size: 12)).padding(12).frame(maxWidth: .infinity, alignment: .leading)
            }.frame(maxHeight: 150)
        } label: {
            Label("Verwendeter Kontext · \(context.files.count) Dateien", systemImage: "text.magnifyingglass")
                .font(.system(size: 12)).foregroundStyle(.secondary)
        }
    }
}
