import SwiftUI

enum AgentTheme {
    static let accent = Color(red: 167.0 / 255, green: 139.0 / 255, blue: 250.0 / 255)
    static let action = Color(red: 124.0 / 255, green: 58.0 / 255, blue: 237.0 / 255)
    static let background = Color(red: 9.0 / 255, green: 9.0 / 255, blue: 11.0 / 255)
    static let panel = Color(red: 0.085, green: 0.085, blue: 0.10)
    static let violetSurface = Color(red: 0.16, green: 0.12, blue: 0.25)
    static let secondaryText = Color(white: 0.72)
    static let line = Color.white.opacity(0.12)
    static let readingWidth: CGFloat = 850
    static let controlRadius: CGFloat = 12
}

@MainActor
private enum AgentImages {
    static let mark = Bundle.main.url(forResource: "AppIcon", withExtension: "icns").flatMap { NSImage(contentsOf: $0) }
}

struct AgentMark: View {
    var size: CGFloat = 36
    var body: some View {
        if let image = AgentImages.mark {
            Image(nsImage: image).resizable().frame(width: size, height: size).accessibilityHidden(true)
        }
    }
}

struct MainView: View {
    @ObservedObject var model: AppModel
    @AppStorage("introductionVersion") private var introductionVersion = 0
    @State private var introduction = false
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    var body: some View {
        HStack(spacing: 0) {
            Sidebar(model: model).focusSection().frame(width: 238).padding(.leading, 12)
                .padding(.top, 8).padding(.bottom, 12)
            VStack(spacing: 0) {
                WorkspaceHeader(model: model)
                if model.page == .chat { NativeChatView(client: model.chat, documents: model.documents, servicesReady: model.ready && !model.tasks.running, connected: model.archive.connected, openProject: { id in Task { await model.openProject(id) } }) }
                else if model.page == .tasks { TasksView(client: model.tasks, projects: model.projects, documents: model.documents, connected: model.archive.connected, openProject: { id in Task { await model.openProject(id) } }) }
                else if model.page == .files { FilesView(client: model.documents, connected: model.archive.connected) { id,sections in
                    Task {
                        await model.chat.newConversation()
                        if let chat = model.chat.document?.conversation.id { await model.chat.linkDocument(id, sections: sections, to: chat) }
                        model.page = .chat
                    }
                } }
                else if model.page == .codex { CodexHandoffView(client: model.codex, projects: model.projects, connected: model.archive.connected) }
                else if model.page == .models { ModelsView(archive: model.archive, openCodex: { model.page = .codex }) }
                else if model.page == .projects { ProjectsView(client: model.projects, connected: model.archive.connected, startChat: { id,path in
                    Task { await model.chat.newConversation(workspaceID: id, path: path); model.page = .chat }
                }, startRangeChat: { id,excerpt in
                    Task { await model.chat.newConversation(workspaceID: id, path: excerpt.path, excerpt: excerpt); model.page = .chat }
                }, startMapChat: { id,mapID in
                    Task { await model.chat.newConversation(workspaceID: id, mapID: mapID); model.page = .chat }
                }, startPlan: { id,coding in
                    model.tasks.newPlan(coding: coding, workspaceID: id); model.page = .tasks
                }, openChat: { id in
                    Task { await model.chat.open(id); model.page = .chat }
                }, openRun: { id in
                    Task { await model.tasks.open(id); model.page = .tasks }
                }) }
                else if model.page == .expert { ExpertView(model: model) }
                else if model.page == .history { HistoryView(model: model) }
                else {
                    if let run = model.selectedRun {
                        ConversationView(run: run, active: model.busy || model.starting)
                    } else if model.busy && model.selectedRunID != nil {
                        Spacer(); ProgressView("Auftrag wird vorbereitet …"); Spacer()
                    } else { WelcomeView(model: model) }
                    if model.selectedArchived {
                        HStack(spacing: 12) {
                            Label("Archivierter Eintrag · schreibgeschützt", systemImage: "archivebox")
                            Spacer()
                            Button("Zum Archiv") { model.archive.archived = true; model.page = .history }
                        }.font(.system(size: 13)).foregroundStyle(.secondary).padding(24)
                    } else { Composer(model: model) }
                }
            }
        }
        .background(AgentTheme.background.ignoresSafeArea())
        // The native frame minimum includes the title bar; adding a SwiftUI
        // content minimum would count its reserved area a second time.
        .frame(minWidth: WindowLayout.minimum.width)
        .onAppear { if introductionVersion < 1 { introduction = true } }
        .sheet(isPresented: $introduction) {
            IntroductionView { destination in
                introductionVersion = 1
                introduction = false
                if destination == "files" { model.page = .files }
                if destination == "chat" { model.page = .chat }
                if destination == "coding" { model.tasks.newPlan(coding: true); model.page = .tasks }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .showAgentIntroduction)) { _ in introduction = true }
        .alert("Local Agent", isPresented: Binding(get: { model.error != nil }, set: { if !$0 { model.error = nil } })) {
            Button("OK") { model.error = nil }
        } message: { Text(model.error ?? "") }
        .confirmationDialog("Zugehörigen Chat ebenfalls wiederherstellen?", isPresented: Binding(get: { model.pendingRestore != nil }, set: { if !$0 { model.pendingRestore = nil } })) {
            Button("Chat und Aufgabe wiederherstellen") {
                if let row = model.pendingRestore {
                    model.pendingRestore = nil
                    Task { await model.performArchive(row, restore: true) }
                }
            }
            Button("Abbrechen", role: .cancel) { model.pendingRestore = nil }
        } message: { Text("Der zugehörige Chat liegt im Archiv. Es wird kein Auftrag gestartet.") }
        .onChange(of: reduceTransparency) { _, _ in model.coding.accessibilityChanged(); model.review.accessibilityChanged() }
        .onChange(of: contrast) { _, _ in model.coding.accessibilityChanged(); model.review.accessibilityChanged() }
    }
}

struct Sidebar: View {
    @ObservedObject var model: AppModel
    @State private var hoveredDestination: String?
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                AgentMark(size: 42)
                VStack(alignment: .leading, spacing: 5) {
                    Text("Local Agent").font(.system(size: 17, weight: .semibold))
                    Text("Lokal · privat").font(.system(size: 12)).foregroundStyle(AgentTheme.secondaryText)
                }
            }.padding(.horizontal, 18).padding(.top, 16).padding(.bottom, 16)
            // Keep the app identity stationary while destinations and history scroll.
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    nav("Chat", symbol: "bubble.left.and.bubble.right", selected: model.page == .chat) { model.page = .chat }
                    nav("Aufgaben", symbol: "checklist", selected: model.page == .tasks && !model.tasks.codingMode) {
                        model.showTasks(coding: false)
                    }
                    nav("Code", symbol: "square.and.pencil", selected: model.page == .tasks && model.tasks.codingMode) {
                        model.showTasks(coding: true)
                    }
                    nav("Dateien", symbol: "doc.on.doc", selected: model.page == .files) { model.page = .files }
                    nav("Verlauf", symbol: "clock", selected: model.page == .history) { model.page = .history }
                    sectionTitle("Arbeitsumgebung")
                    nav("Projekte", symbol: "folder", selected: model.page == .projects) { model.page = .projects }
                    nav("Modelle", symbol: "cpu", selected: model.page == .models || model.page == .codex) { model.page = .models }
                    HStack {
                        Menu {
                            Button("Bedienung & Zugriffe", systemImage: "questionmark.circle") {
                                NotificationCenter.default.post(name: .showAgentIntroduction, object: nil)
                            }
                            Button("Demo-Code öffnen", systemImage: "testtube.2") { model.newTask() }
                        } label: { Label("Hilfe & Beispiele", systemImage: "questionmark.circle") }
                            .menuStyle(.borderlessButton).fixedSize().font(.system(size: 12))
                        Spacer(minLength: 0)
                    }.padding(.horizontal, 26).padding(.top, 10)
                    Divider().padding(.horizontal, 22).padding(.vertical, 16)
                    Text("Zuletzt verwendet").font(.system(size: 11, weight: .semibold)).foregroundStyle(AgentTheme.secondaryText).padding(.horizontal, 24)
                        LazyVStack(spacing: 6) {
                            ForEach(model.archive.active.prefix(20)) { run in
                                Button { model.selectRow(run) } label: {
                                    VStack(alignment: .leading, spacing: 6) {
                                        HStack {
                                            Text(run.title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                                            Spacer(minLength: 4)
                                            Text(run.date, style: .time).font(.system(size: 11)).foregroundStyle(.secondary)
                                        }
                                        Text(run.outcome)
                                            .font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1)
                                    }.padding(.horizontal, 12).padding(.vertical, 11)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(model.selectedRunID == run.run_id && model.page == .newTask ? AgentTheme.accent.opacity(0.10) : .clear, in: RoundedRectangle(cornerRadius: 9))
                                        .contentShape(Rectangle())
                                }.buttonStyle(.plain).accessibilityLabel("\(run.title), \(run.outcome)").help(run.title)
                                .contextMenu {
                                    Button("Archivieren", systemImage: "archivebox") { model.archiveAction(run, restore: false) }
                                        .disabled(!run.can_archive || model.archive.working || !model.archive.connected)
                                }
                            }
                            if model.archive.active.isEmpty {
                                Text("Deine Aufträge erscheinen hier.").font(.system(size: 12)).foregroundStyle(.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading).padding(12)
                            }
                        }.padding(.horizontal, 12).padding(.top, 12)
                }
            }
            Divider().padding(.horizontal, 22).padding(.bottom, 12)
            nav("Expertenansicht", symbol: "gearshape", selected: model.page == .expert) { model.showExpert() }
                .padding(.bottom, 10)
        }
        .agentGlass(in: RoundedRectangle(cornerRadius: 22))
        .background {
            if !reduceTransparency && contrast != .increased {
                RoundedRectangle(cornerRadius: 22).fill(
                    LinearGradient(colors: [AgentTheme.violetSurface, AgentTheme.panel, AgentTheme.panel],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
                )
            }
        }
        .overlay {
                RoundedRectangle(cornerRadius: 22)
                .strokeBorder(contrast == .increased ? Color.white.opacity(0.55) : Color.white.opacity(0.13))
                .allowsHitTesting(false)
        }
    }
    private func sectionTitle(_ title: String) -> some View {
        Text(title).font(.system(size: 11, weight: .semibold)).foregroundStyle(AgentTheme.secondaryText)
            .padding(.horizontal, 28).padding(.top, 16).padding(.bottom, 8)
            .accessibilityAddTraits(.isHeader)
    }
    private func nav(_ title: String, symbol: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            let label = HStack(spacing: 11) {
                Image(systemName: symbol).font(.system(size: 15))
                    .foregroundStyle(selected ? AgentTheme.accent : AgentTheme.secondaryText)
                    .frame(width: 20)
                Text(title).font(.system(size: 14, weight: selected ? .semibold : .regular))
            }
                .frame(maxWidth: .infinity, minHeight: 38, alignment: .leading).padding(.horizontal, 16)
                .foregroundStyle(selected ? Color.white : AgentTheme.secondaryText)
                .contentShape(Rectangle())
            if selected {
                label
                    .background(AgentTheme.violetSurface, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(AgentTheme.accent.opacity(contrast == .increased ? 0.92 : 0.24)).allowsHitTesting(false))
            } else {
                label.background(Color.white.opacity(hoveredDestination == title ? 0.06 : 0), in: RoundedRectangle(cornerRadius: 10))
            }
        }.buttonStyle(.plain).padding(.horizontal, 12).padding(.bottom, 3)
            .onHover { hoveredDestination = $0 ? title : nil }
            .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct WorkspaceHeader: View {
    @ObservedObject var model: AppModel
    var title: String {
        if model.page == .codex { return "Codex-Vorbereitung" }
        if model.page == .models { return "Modelle" }
        if model.page == .chat { return "Chat" }
        if model.page == .projects { return "Projekte" }
        if model.page == .files { return "Dateien" }
        if model.page == .tasks { return model.tasks.codingMode ? "Code" : "Aufgaben" }
        if model.page == .expert { return "Expertenansicht" }
        if model.page == .history { return "Verlauf" }
        return model.selectedRun?.title ?? "Neuer Auftrag"
    }
    var body: some View {
        HStack(spacing: 12) {
            Text(title).font(.system(size: 23, weight: .semibold)).tracking(-0.4).lineLimit(1)
            if model.busy || model.starting {
                HStack(spacing: 7) {
                    ProgressView().controlSize(.mini)
                    Text(model.busy ? "In Bearbeitung" : "Wird vorbereitet")
                }.font(.system(size: 11, weight: .medium)).foregroundStyle(AgentTheme.accent)
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(AgentTheme.accent.opacity(0.13), in: RoundedRectangle(cornerRadius: 8))
            }
            Spacer(minLength: 8)
            if model.page == .newTask {
                Button("Demo-Tests", systemImage: "checkmark.circle") { Task { await model.run() } }
                    .help("Tests im Demo-Workspace ausführen")
                    .disabled(model.isBusy || model.starting || !model.ready)
            }
        }
        .frame(height: 50)
        .padding(.horizontal, 32).padding(.top, 8).padding(.bottom, 8)
    }
}

struct WelcomeView: View {
    @ObservedObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            Spacer()
            AgentMark(size: 54)
            VStack(alignment: .leading, spacing: 12) {
                Text("Was soll ich für dich erledigen?").font(.system(size: 29, weight: .semibold)).tracking(-0.6)
                Text("Code verstehen, Änderungen umsetzen und Tests prüfen.\nAlles läuft lokal auf deinem Mac.")
                    .font(.system(size: 16)).foregroundStyle(.secondary).lineSpacing(5)
            }
            HStack(spacing: 10) {
                suggestion("Code erklären", task: "Erkläre kurz auf Deutsch, was clean_names macht. Keine Dateien ändern.")
                suggestion("Code aufräumen", task: "Prüfe clean_names auf kleine sinnvolle Vereinfachungen. Bewahre das Verhalten und die bestehenden Tests.")
            }.padding(.top, 4)
            Label("Aktuell freigegeben: Demo-Workspace", systemImage: "lock.shield")
                .font(.system(size: 12)).foregroundStyle(.secondary).padding(.top, 8)
            if let recent = model.archive.active.first {
                Button { model.selectRow(recent) } label: {
                    HStack {
                        Image(systemName: "clock").foregroundStyle(AgentTheme.accent)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(recent.title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                            Text(recent.outcome).font(.system(size: 12)).foregroundStyle(.secondary)
                        }
                        Spacer(); Image(systemName: "arrow.up.right").foregroundStyle(.secondary)
                    }.padding(16).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                }.buttonStyle(.plain).padding(.top, 12)
            }
            Spacer()
            if !model.ready && !model.starting {
                Button("Lokale Umgebung starten") { Task { await model.start() } }
            }
        }.frame(maxWidth: 650, alignment: .leading).padding(.horizontal, 48).frame(maxWidth: .infinity)
    }
    private func suggestion(_ label: String, task: String) -> some View {
        Button(label) { model.draft = task }.buttonStyle(.bordered).controlSize(.large)
    }
}

struct Composer: View {
    @ObservedObject var model: AppModel
    @FocusState private var focused: Bool
    private var disabled: Bool { model.isBusy || model.starting || !model.ready }
    private var canSubmit: Bool { !disabled && !model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && model.draft.utf8.count <= 16384 }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .bottom, spacing: 12) {
                TextField("Beschreibe deinen nächsten Auftrag …", text: $model.draft, axis: .vertical)
                    .font(.system(size: 15)).textFieldStyle(.plain).lineLimit(1...5)
                    .focused($focused).disabled(disabled).accessibilityLabel("Auftrag beschreiben")
                    .onSubmit { if canSubmit { Task { await model.submitDraft() } } }
                    .padding(.vertical, 12)
                Button { Task { await model.submitDraft() } } label: {
                    Image(systemName: "arrow.up").font(.system(size: 18, weight: .semibold))
                        .frame(width: 38, height: 38).foregroundStyle(Color.black.opacity(0.9))
                        .background(AgentTheme.accent.opacity(canSubmit ? 1 : 0.45), in: RoundedRectangle(cornerRadius: 10))
                }.buttonStyle(.plain).disabled(!canSubmit).help("Auftrag starten (⌘↩)")
                    .accessibilityLabel("Auftrag starten").keyboardShortcut(.return, modifiers: .command)
            }.padding(.horizontal, 16).padding(.vertical, 9)
                .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 13))
                .overlay(RoundedRectangle(cornerRadius: 13).stroke(focused ? AgentTheme.accent : AgentTheme.line, lineWidth: 1))
            HStack(spacing: 6) {
                Image(systemName: model.busy ? "info.circle" : "lock")
                Text(model.busy ? "Während des Auftrags pausiert" : model.starting ? "Lokale Dienste werden geprüft …" : "Nur lokal · Qwen2.5-Coder 7B · demo/")
                Spacer(minLength: 0)
                Button { Task { await model.authorizeNotifications() } } label: { Image(systemName: "bell") }
                    .buttonStyle(.plain).help(model.notifications).accessibilityLabel(model.notifications)
            }.font(.system(size: 11)).foregroundStyle(.secondary)
            if model.draft.utf8.count > 16384 { Text("Bitte kürze deinen Auftrag auf höchstens 16 KB.").font(.caption).foregroundStyle(.orange) }
        }.padding(.horizontal, 32).padding(.bottom, 24).padding(.top, 12)
    }
}

struct ConversationView: View {
    let run: RunRecord
    let active: Bool
    @State private var expanded = false
    private var heading: String { run.result != nil ? run.outcome : active ? "Ich bearbeite deinen Auftrag" : "Ergebnis noch offen" }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 28) {
                HStack {
                    Spacer(minLength: 70)
                    Text(run.task).font(.system(size: 16)).lineSpacing(5).textSelection(.enabled)
                        .padding(.horizontal, 22).padding(.vertical, 18)
                        .background(Color(white: 0.13), in: RoundedRectangle(cornerRadius: 15))
                }.padding(.top, 26)
                HStack(alignment: .top, spacing: 20) {
                    AgentMark(size: 44)
                    VStack(alignment: .leading, spacing: 16) {
                        Text(heading).font(.system(size: 20, weight: .semibold))
                        if !run.response.isEmpty { AgentReply(text: run.response).equatable() }
                        else {
                            Text(run.result == nil ? (active ? "Der lokale Agent arbeitet im Demo-Workspace. Anschließend werden die bestehenden Tests unabhängig geprüft." : "Dieser Lauf ist nicht mehr aktiv. Prüfe das lokale Protokoll, bevor du ihn erneut startest.") : run.kind == "tests" ? "Der Testlauf wurde mit dem tatsächlichen Rückgabestatus erfasst." : "Keine Modellantwort erfasst. Ergebnisse und Protokoll geben den verfügbaren Stand wieder.")
                                .font(.system(size: 16)).foregroundStyle(.secondary).lineSpacing(5)
                        }
                        ProgressTrail(run: run, active: active).padding(.vertical, 10)
                        Divider()
                        if !run.diff.isEmpty {
                            DisclosureGroup(isExpanded: $expanded) {
                                ScrollView(.horizontal) {
                                    Text(run.diff).font(.system(size: 12, design: .monospaced)).textSelection(.enabled)
                                        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
                                }.background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 10)).padding(.top, 12)
                            } label: {
                                Label("1 Datei geändert · names.py", systemImage: "doc.text").font(.system(size: 14)).foregroundStyle(.secondary)
                            }
                        } else {
                            Label(run.result == nil ? "Änderungen nach Abschluss verfügbar" : "Keine Änderung an names.py", systemImage: "doc.text")
                                .font(.system(size: 13)).foregroundStyle(.secondary)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
            }.padding(.horizontal, 48).padding(.bottom, 28).frame(maxWidth: 850)
                .frame(maxWidth: .infinity)
        }.id(run.id)
    }
}

struct ProgressTrail: View {
    let run: RunRecord
    let active: Bool
    private var phase: Int { ["preparing": 0, "coding": 1, "testing": 2, "restoring": 3, "finished": 4][run.stage] ?? 0 }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            step("Auftrag angenommen", detail: "Für den Demo-Workspace reserviert.", done: phase > 0, current: phase == 0)
            if run.kind == "job" {
                step("Lokaler Agent", detail: run.agent_finished == true ? "Modellaufruf beendet." : run.result != nil ? "Nicht abgeschlossen." : "Code bearbeiten oder Fragen beantworten.", done: run.agent_finished == true, current: phase == 1)
            }
            step("Tests prüfen", detail: run.test_result == "passed" ? "Bestehende Tests bestanden." : run.test_result == "failed" ? "Testprüfung fehlgeschlagen. Bitte Ergebnis prüfen." : "Unabhängige Prüfung der bestehenden Tests.", done: run.test_result == "passed", current: phase == 2, failed: run.test_result == "failed", last: true)
        }
    }
    private func step(_ title: String, detail: String, done: Bool, current: Bool, failed: Bool = false, last: Bool = false) -> some View {
        HStack(alignment: .top, spacing: 16) {
            VStack(spacing: 5) {
                ZStack {
                    Circle().stroke(failed ? Color.orange : AgentTheme.accent.opacity(done || current ? 0.9 : 0.25), lineWidth: 2).frame(width: 24, height: 24)
                    if done { Circle().fill(AgentTheme.accent).frame(width: 24, height: 24); Image(systemName: "checkmark").font(.system(size: 11, weight: .bold)).foregroundStyle(.black) }
                    else if failed { Image(systemName: "exclamationmark").font(.system(size: 12, weight: .bold)).foregroundStyle(.orange) }
                    else if current && active { ProgressView().controlSize(.mini) }
                }
                if !last { Rectangle().fill(AgentTheme.line).frame(width: 1, height: 25) }
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(.system(size: 16, weight: .medium))
                Text(detail).font(.system(size: 14)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }.padding(.top, 2).padding(.bottom, last ? 0 : 20)
        }.accessibilityElement(children: .combine)
    }
}

struct AgentReply: View, Equatable {
    let text: String
    var body: some View {
        // Render fenced code as selectable monospace. Never interpret output as HTML or actions.
        VStack(alignment: .leading, spacing: 14) {
            ForEach(ReplyRenderCache.shared.document(for: text).sections) { section in
                switch section.content {
                case .prose(let formatted):
                    Text(formatted)
                        .font(.system(size: 16)).foregroundStyle(Color(white: 0.83)).lineSpacing(5).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                        .environment(\.openURL, OpenURLAction { url in
                            guard url.scheme == "https" else { return .discarded }
                            return .systemAction
                        })
                case .code(let code):
                    ReplyCodeView(code: code)
                }
            }
        }
    }
}

struct ExpertView: View {
    @ObservedObject var model: AppModel
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Picker("Expertenansicht", selection: $model.selection) {
                    Text("Aider").tag(SurfaceKind.coding)
                    Text("Protokolle & Review").tag(SurfaceKind.review)
                }.pickerStyle(.segmented).frame(width: 280)
                Spacer()
                Button { model.reload() } label: { Image(systemName: "arrow.clockwise") }.disabled(model.busy)
            }.padding(.horizontal, 32).padding(.bottom, 16)
            if model.busy && model.selection == .coding {
                Spacer(); ProgressView(); Text("Aider pausiert während des Auftrags").padding(); Spacer()
            } else if model.ready {
                ZStack {
                    SurfaceView(surface: model.coding).opacity(model.selection == .coding ? 1 : 0).allowsHitTesting(model.selection == .coding).accessibilityHidden(model.selection != .coding)
                    SurfaceView(surface: model.review).opacity(model.selection == .review ? 1 : 0).allowsHitTesting(model.selection == .review).accessibilityHidden(model.selection != .review)
                }
            } else { Spacer(); Text(model.status); Spacer() }
        }
    }
}
