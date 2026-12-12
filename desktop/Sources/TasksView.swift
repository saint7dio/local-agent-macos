import SwiftUI

struct TasksView: View {
    @ObservedObject var client: TaskClient
    @ObservedObject var projects: ProjectClient
    @ObservedObject var documents: DocumentsClient
    let connected: Bool
    let openProject: (UUID) -> Void
    @State private var taskFilter = "open"
    @State private var showPractice = false
    private var visibleItems: [TaskSummary] { client.items.filter { item in
        let terminal = ["completed","failed","cancelled","budget_exceeded","interrupted"].contains(item.state)
        return taskFilter == "all" || (taskFilter == "open" ? !terminal : terminal)
    } }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ViewThatFits(in: .horizontal) {
                HStack { introduction; Spacer(minLength: 12); creationActions }
                VStack(alignment: .leading, spacing: 12) { introduction; creationActions }
            }
            Picker("Auftragsfilter", selection: $taskFilter) { Text("Offen").tag("open"); Text("Beendet").tag("finished"); Text("Alle").tag("all") }.pickerStyle(.segmented).frame(maxWidth: 360)
            HSplitView {
                if !visibleItems.isEmpty || client.document != nil {
                    List {
                        ForEach(visibleItems) { item in
                            Button { Task { await client.open(item.id) } } label: {
                                VStack(alignment: .leading, spacing: 7) {
                                    Text(item.title).font(.system(size: 13, weight: .medium)).lineLimit(2)
                                    RunStatusLabel(state: item.state).font(.caption)
                                    Text(item.queue_position.map { "Warteschlange · Platz \($0)" } ?? "\(item.completed_steps) von \(item.total_steps) Schritten")
                                        .font(.caption2).foregroundStyle(.secondary)
                                }.padding(10).frame(maxWidth: .infinity, alignment: .leading)
                                    .background(client.document?.run.id == item.id ? AgentTheme.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: 10))
                                    .contentShape(Rectangle())
                            }.buttonStyle(.plain).accessibilityLabel(item.title + ", " + taskStateLabel(item.state))
                                .accessibilityAddTraits(client.document?.run.id == item.id ? .isSelected : [])
                                .help(item.title)
                        }
                        if visibleItems.isEmpty { Text("Keine Aufgaben für diesen Filter.").font(.callout).foregroundStyle(.secondary) }
                    }.listStyle(.plain).scrollContentBackground(.hidden).frame(minWidth: 175, idealWidth: 210, maxWidth: 240)
                }
                Group {
                    if let value = client.document { TaskDetailView(client: client, documents: documents, value: value, connected: connected, openProject: openProject) }
                    else { TaskDraftView(client: client, projects: projects, documents: documents, connected: connected).id(client.draftRevision) }
                }.frame(minWidth: 330)
                    .padding(.leading, visibleItems.isEmpty && client.document == nil ? 0 : 16)
            }
        }.padding(.horizontal, 28).padding(.bottom, 24)
        .task { if connected { await client.refresh(); await projects.refresh(); await documents.refresh() } }
        .task {
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                if connected { await client.refreshProgress() }
            }
        }
        .onChange(of: connected) { _, value in if value { Task { await client.refresh(); await projects.refresh() } } }
        .onChange(of: client.document?.run.id, initial: true) { _, id in
            // An item opened from history must not sit beside a misleading empty list.
            if let id, !visibleItems.contains(where: { $0.id == id }) { taskFilter = "all" }
        }
        .sheet(isPresented: $showPractice) { PracticeView(projects: projects) { value in client.usePractice(value) } }
        .alert("Aufgaben", isPresented: Binding(get: { client.error != nil }, set: { if !$0 { client.error = nil } })) {
            Button("OK") { client.error = nil }
        } message: { Text(client.error ?? "") }
    }
    private var introduction: some View {
        Text(client.codingMode ? "Änderungen in der Kopie. Originale erst nach Review." : "Plan prüfen. Freigeben. Fortschritt verfolgen.")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }
    private var creationActions: some View {
        HStack(spacing: 10) {
            if client.codingMode { Button("Beispiel …") { showPractice = true }.disabled(!connected || client.working || client.running || projects.working) }
            Button { client.newPlan(coding: client.codingMode) } label: {
                Label(client.codingMode ? "Neuer Codeauftrag" : "Neue Aufgabe", systemImage: "plus")
            }.disabled(client.working)
        }.fixedSize(horizontal: true, vertical: false)
    }
}

private struct TaskDraftView: View {
    @ObservedObject var client: TaskClient
    @ObservedObject var projects: ProjectClient
    @ObservedObject var documents: DocumentsClient
    let connected: Bool
    @AppStorage("preferredLocalModel") private var selectedModel = defaultLocalModel
    @AppStorage("planDraftTitle") private var storedTitle = ""
    @AppStorage("planDraftSteps") private var storedSteps = ""
    @Bindable private var draft: TaskDraftState
    @State private var showRecipes = false
    @State private var saveRecipe = false

    @MainActor init(client: TaskClient, projects: ProjectClient, documents: DocumentsClient, connected: Bool) {
        self.client = client; self.projects = projects; self.documents = documents; self.connected = connected
        self.draft = client.draft
    }
    private var practiceTitle: String? {
        get { draft.practiceTitle }
        nonmutating set { draft.practiceTitle = newValue }
    }
    private var practiceSteps: String? {
        get { draft.practiceSteps }
        nonmutating set { draft.practiceSteps = newValue }
    }
    private var workspace: String {
        get { draft.workspace }
        nonmutating set { draft.workspace = newValue }
    }
    private var paths: Set<String> {
        get { draft.paths }
        nonmutating set { draft.paths = newValue }
    }
    private var longRun: Bool {
        get { draft.longRun }
        nonmutating set { draft.longRun = newValue }
    }
    private var writePaths: Set<String> {
        get { draft.writePaths }
        nonmutating set { draft.writePaths = newValue }
    }
    private var testPaths: Set<String> {
        get { draft.testPaths }
        nonmutating set { draft.testPaths = newValue }
    }
    private var newPaths: String {
        get { draft.newPaths }
        nonmutating set { draft.newPaths = newValue }
    }
    private var contextPaths: Set<String> {
        get { draft.contextPaths }
        nonmutating set { draft.contextPaths = newValue }
    }
    private var dependencyPaths: Set<String> {
        get { draft.dependencyPaths }
        nonmutating set { draft.dependencyPaths = newValue }
    }
    private var codingLanguage: String {
        get { draft.codingLanguage }
        nonmutating set { draft.codingLanguage = newValue }
    }
    private var focusedContext: Bool {
        get { draft.focusedContext }
        nonmutating set { draft.focusedContext = newValue }
    }
    private var staticTypecheck: Bool {
        get { draft.staticTypecheck }
        nonmutating set { draft.staticTypecheck = newValue }
    }
    private var buildCheck: Bool {
        get { draft.buildCheck }
        nonmutating set { draft.buildCheck = newValue }
    }
    private var sequenceEnabled: Bool {
        get { draft.sequenceEnabled }
        nonmutating set { draft.sequenceEnabled = newValue }
    }
    private var stepTests: [Set<String>] {
        get { draft.stepTests }
        nonmutating set { draft.stepTests = newValue }
    }
    private var documentIDs: Set<String> {
        get { draft.documentIDs }
        nonmutating set { draft.documentIDs = newValue }
    }
    private var loadedRecipe: TaskRecipe? {
        get { draft.loadedRecipe }
        nonmutating set { draft.loadedRecipe = newValue }
    }
    private var title: String {
        get { practiceTitle ?? storedTitle }
        nonmutating set { if practiceTitle != nil { practiceTitle = newValue } else { storedTitle = newValue } }
    }
    private var steps: String {
        get { practiceSteps ?? storedSteps }
        nonmutating set { if practiceSteps != nil { practiceSteps = newValue } else { storedSteps = newValue } }
    }
    private var enteredSteps: [String] { steps.split(separator: "\n").map { String($0).trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } }
    private var invalidSequence: Bool { client.draftCoding && sequenceEnabled && !(2...4).contains(enteredSteps.count) }
    private var codingDescription: String {
        switch codingLanguage {
        case "typescript": return "Vorhandene TypeScript-ES-Module (.mts) mit löschbaren Typangaben und unveränderten Laufzeittests prüfen. Optional mit statischer Typprüfung der ausgewählten Dateien. Kein Projekt-tsconfig, TSX, npm oder vollständiger Web-Build. Originale erst nach separatem Review."
        case "javascript": return "Kleine vorhandene JavaScript-ES-Module (.mjs) mit unveränderten node:test-Dateien prüfen. Node 24.15.0 erforderlich. Kein npm, Browser oder vollständiger Web-Build. Originale erst nach separatem Review."
        default: return "Kleine Python-Module und ausdrücklich benannte neue Dateien in der Projektkopie bearbeiten und mit unveränderten unittest-Dateien prüfen. Je Coding-Schritt höchstens drei Vorschläge. Originale erst nach separatem Review."
        }
    }
    private var missingRecipeContext: Bool {
        if loadedRecipe?.context == "documents" { return documentIDs.isEmpty }
        if loadedRecipe?.context == "project" { return workspace.isEmpty || (!client.draftCoding && paths.isEmpty) }
        return false
    }
    private func applyRecipe(_ recipe: TaskRecipe) {
        codingLanguage = "python"
        focusedContext = false
        staticTypecheck = false
        buildCheck = false
        sequenceEnabled = false
        title = recipe.title; steps = recipe.steps.joined(separator: "\n")
        client.draftCoding = recipe.coding; loadedRecipe = recipe
        paths = []; writePaths = []; testPaths = []; contextPaths = []; dependencyPaths = []; newPaths = ""; documentIDs = []; longRun = false
        client.draftNotice = "Rezept geladen. Kontextdateien und Tests neu auswählen. Budget wieder 10 Minuten; erst Plan prüfen und freigeben."
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text(client.draftCoding ? "Code sicher bearbeiten." : "Eine Aufgabe, klare Schritte.").font(.title2).fontWeight(.semibold)
                if let seed = client.preparedPractice { PracticeRolesView(draft: seed.draft) }
                if !client.draftNotice.isEmpty { Label(client.draftNotice, systemImage: "info.circle").font(.callout).foregroundStyle(.secondary) }
                Text(client.draftCoding ? "Änderungsziel" : "Ziel der Aufgabe").font(.headline)
                TextField("Kurz beschreiben, was erreicht werden soll", text: Binding(get: { title }, set: { title = $0 })).textFieldStyle(.roundedBorder).accessibilityLabel("Aufgabentitel")
                VStack(alignment: .leading, spacing: 8) {
                    Text("Planschritte").font(.headline)
                    TextEditor(text: Binding(get: { steps }, set: { steps = $0 })).font(.system(size: 13)).frame(minHeight: 110, maxHeight: 160)
                        .scrollContentBackground(.hidden).padding(8).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 9))
                        .accessibilityLabel("Planschritte")
                    Text(client.draftCoding ? (sequenceEnabled ? "Ein Coding-Schritt pro Zeile · zwei bis vier Schritte · Tests unten pro Schritt zuordnen" : "Genau ein Reparaturauftrag · Modellkontext bis 2.400 UTF-8-Bytes") : "Ein Schritt pro Zeile · maximal acht Schritte").font(.caption).foregroundStyle(.secondary)
                }
                if client.draftCoding {
                    Picker("Ausführungsprofil", selection: $draft.codingLanguage) {
                        Text("Python · unittest").tag("python")
                        Text("JavaScript · node:test").tag("javascript")
                        Text("TypeScript · node:test").tag("typescript")
                    }.pickerStyle(.menu).frame(maxWidth: .infinity, alignment: .leading)
                    DisclosureGroup("Erweiterte Code-Einstellungen") {
                        VStack(alignment: .leading, spacing: 10) {
                            if codingLanguage == "typescript" {
                                Toggle("Statische Typprüfung", isOn: $draft.staticTypecheck).toggleStyle(.checkbox)
                                Toggle("Kompilierten Build testen", isOn: $draft.buildCheck).toggleStyle(.checkbox).disabled(!staticTypecheck)
                                if buildCheck { Text("Fester ESM-Build der ausgewählten Dateien. Tests laufen gegen erzeugtes JavaScript; Build-Dateien bleiben im Verlauf einsehbar. Keine Projekt-Skripte oder Paketinstallation.").font(.caption).foregroundStyle(.secondary) }
                                Text(staticTypecheck ? "TypeScript 6.0.3 · strict · feste Node-24-Typen. Ausgewählter Code und Schritttests müssen vor Laufzeittests bestehen. Der Compiler muss separat eingerichtet sein." : "Typangaben werden entfernt; nur Syntax und Laufzeittests. Keine bestätigte Typsicherheit.").font(.caption).foregroundStyle(.secondary)
                            }
                            Toggle("Mehrere Coding-Schritte", isOn: $draft.sequenceEnabled).toggleStyle(.checkbox)
                            Toggle("Gezielte Dateiausschnitte für größere Dateien", isOn: $draft.focusedContext).toggleStyle(.checkbox).disabled(sequenceEnabled)
                            if focusedContext {
                                Text("Bis 16 KiB je Code-/Testdatei. Modellinput bis 2.400 Bytes; vollständige Tests. " + (sequenceEnabled ? "28 Werkzeugaktionen und bis drei Vorschläge pro Schritt. Ein gemeinsames Zeitbudget für die ganze Folge." : "Höchstens 28 Werkzeugaktionen.") + " Ausschnitte vor Freigabe prüfen.").font(.caption).foregroundStyle(.secondary)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
                    }.padding(.vertical, 4)
                }
                DisclosureGroup("Umfang & Grenzen") {
                    Text(client.draftCoding ? codingDescription : "Lokale Analysen und Erklärungen. Keine Dateiänderungen oder Projektbefehle. Vorschläge füllen nur die Eingabe.")
                        .font(.callout).foregroundStyle(.secondary).padding(.top, 6)
                }
                DisclosureGroup("Rezepte") {
                    HStack {
                        Button("Rezept laden …") { showRecipes = true }.disabled(!connected || (client.draftCoding && (codingLanguage != "python" || sequenceEnabled)))
                        Button("Als Rezept speichern …") { client.error = nil; saveRecipe = true }
                            .disabled(!connected || (client.draftCoding && (codingLanguage != "python" || sequenceEnabled)) || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || steps.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if let recipe = loadedRecipe {
                        VStack(alignment: .leading, spacing: 7) {
                            Text("Rezept: " + recipe.name + " · Revision \(recipe.revision)").font(.caption)
                            Text("Benötigter Kontext: " + recipeContextLabel(recipe.context)).font(.caption).foregroundStyle(.secondary)
                            Button("Als freien Entwurf nutzen") { loadedRecipe = nil }.buttonStyle(.link).font(.caption)
                        }
                    }
                }
                Text("Modell: " + localModelTitle(client.draftCoding ? defaultLocalModel : selectedModel) + (client.draftCoding ? " · festes Coding-Prüfprofil" : " · Auswahl unter Modelle")).font(.caption).foregroundStyle(.secondary)
                Picker("Projektkontext", selection: $draft.workspace) {
                    Text("Ohne Projektdateien").tag("")
                    ForEach(projects.projects) { project in Text(project.name).tag(project.id.uuidString) }
                }
                if !workspace.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        if client.draftCoding {
                            CodingFileSelection(files: client.contextFiles, writePaths: $draft.writePaths, testPaths: $draft.testPaths, language: codingLanguage)
                            if sequenceEnabled { CodingStepTestsView(steps: enteredSteps, available: testPaths, selections: $draft.stepTests) }
                            if codingLanguage == "typescript" && buildCheck {
                                CodingContextSelection(copyPath: projects.projects.first(where: { $0.id.uuidString == workspace })?.path, forbidden: writePaths.union(testPaths), paths: $draft.dependencyPaths, typescriptModules: true)
                            }
                            if codingLanguage == "python" {
                            CodingContextSelection(copyPath: projects.projects.first(where: { $0.id.uuidString == workspace })?.path, forbidden: writePaths.union(testPaths).union(dependencyPaths), paths: $draft.contextPaths, otherCount: dependencyPaths.count)
                            CodingContextSelection(copyPath: projects.projects.first(where: { $0.id.uuidString == workspace })?.path, forbidden: writePaths.union(testPaths).union(contextPaths), paths: $draft.dependencyPaths, testDependencies: true, otherCount: contextPaths.count)
                            TextField("Neue Python-Zielpfade · ein Pfad pro Zeile", text: $draft.newPaths, axis: .vertical)
                                .textFieldStyle(.roundedBorder).lineLimit(2...4).accessibilityLabel("Neue Python-Dateien")
                            Text("Insgesamt bis zu zwei bestehende oder neue Codedateien. Beispiel: paket/rechner.py. Nur vorab benannte Ziele; Tests bleiben vorhanden und unverändert. Neue Ordner werden bei der Dateianlage erstellt.").font(.caption).foregroundStyle(.secondary)
                            }
                        } else {
                        Text("Dateien ausdrücklich auswählen · maximal vier").font(.caption).foregroundStyle(.secondary)
                        ForEach(client.contextFiles) { file in
                            Toggle(file.path, isOn: Binding(get: { paths.contains(file.path) }, set: { value in
                                if value { if paths.count < 4 { paths.insert(file.path) } } else { paths.remove(file.path) }
                            })).toggleStyle(.checkbox).font(.system(size: 12, design: .monospaced))
                                .disabled(paths.count >= 4 && !paths.contains(file.path))
                        }
                        }
                        if client.moreContextFiles { Text("Hier werden die ersten 200 Projekteingänge angeboten. Weitere Dateiauswahl folgt.").font(.caption).foregroundStyle(.secondary) }
                    }
                }
                DisclosureGroup("Zeitbudget") {
                    Toggle("Langlauf ausdrücklich wählen · bis zu 2 Stunden", isOn: $draft.longRun)
                        .toggleStyle(.checkbox).font(.callout).padding(.top, 6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                if !client.draftCoding {
                    DisclosureGroup("Dateibibliothek · \(documentIDs.count) von 4 Dateien ausgewählt") {
                        ForEach(documents.items) { document in
                            Toggle(document.name, isOn: Binding(get: { documentIDs.contains(document.id.uuidString) }, set: { selected in
                                if selected { if documentIDs.count < 4 { documentIDs.insert(document.id.uuidString) } }
                                else { documentIDs.remove(document.id.uuidString) }
                            })).toggleStyle(.checkbox).font(.callout)
                                .disabled(documentIDs.count >= 4 && !documentIDs.contains(document.id.uuidString))
                        }
                        Text("Dateien zuerst unter Dateien importieren. Aufgaben verwenden zur jeweiligen Frage ausgewählte Auszüge mit Quellenbezug.").font(.caption).foregroundStyle(.secondary)
                    }
                }
                Text(longRun ? "Gesamtbudget: 2 Stunden. Modell- und Ausgabelimits gelten weiterhin." : "Standard: insgesamt 10 Minuten. Immer nur eine lokale Ausführung gleichzeitig.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Plan prüfen") {
                    Task { if await client.create(title: title, steps: steps, workspace: workspace, paths: paths, longRun: longRun, coding: client.draftCoding, writePaths: writePaths, testPaths: testPaths, documentIDs: client.draftCoding ? [] : documentIDs.sorted(), newPaths: client.draftCoding && codingLanguage == "python" ? newPaths.split(separator: "\n").map { String($0).trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } : [], contextPaths: client.draftCoding && codingLanguage == "python" ? contextPaths : [], dependencyPaths: client.draftCoding && (codingLanguage == "python" || (codingLanguage == "typescript" && buildCheck)) ? dependencyPaths : [], codingLanguage: codingLanguage, focusedContext: focusedContext, staticTypecheck: staticTypecheck, buildCheck: buildCheck, codingStepTests: client.draftCoding && sequenceEnabled ? Array(stepTests.prefix(enteredSteps.count)).map { $0.sorted() } : nil, recipe: loadedRecipe) { title = ""; steps = ""; newPaths = "" } }
                }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(!connected || client.working || invalidSequence || missingRecipeContext || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || steps.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || (client.draftCoding && (workspace.isEmpty || (writePaths.isEmpty && newPaths.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) || testPaths.isEmpty)))
                Text("Dieser Knopf speichert den Plan. Erst die anschließende Freigabe reiht ihn zur Ausführung ein.").font(.caption).foregroundStyle(.secondary)
            }
            .frame(maxWidth: 760, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.trailing, 8).disabled(client.working)
        }
        .sheet(isPresented: $showRecipes) { RecipeLibraryView(client: client) { applyRecipe($0) } }
        .sheet(isPresented: $saveRecipe) {
            RecipeSaveView(client: client, title: title, steps: steps, coding: client.draftCoding, initialContext: loadedRecipe?.context ?? (!workspace.isEmpty ? "project" : !documentIDs.isEmpty ? "documents" : "none"), loaded: loadedRecipe) { loadedRecipe = $0 }
        }
        .task(id: workspace) { await client.loadFiles(workspace) }
        .onChange(of: writePaths.union(testPaths)) { _, value in contextPaths.subtract(value); dependencyPaths.subtract(value) }
        .onChange(of: workspace) { _, value in staticTypecheck = false; buildCheck = false; paths = []; writePaths = []; testPaths = []; contextPaths = []; dependencyPaths = []; newPaths = "" }
        .onChange(of: codingLanguage) { _, _ in staticTypecheck = false; buildCheck = false; writePaths = []; testPaths = []; contextPaths = []; dependencyPaths = []; newPaths = ""; loadedRecipe = nil }
        .onChange(of: buildCheck) { _, enabled in if !enabled && codingLanguage == "typescript" { dependencyPaths = [] } }
        .onChange(of: staticTypecheck) { _, enabled in if !enabled { buildCheck = false } }
        .onChange(of: sequenceEnabled) { _, enabled in if enabled { focusedContext = true; loadedRecipe = nil }; stepTests = Array(repeating: testPaths, count: 4) }
        .onChange(of: testPaths) { _, selected in stepTests = Array(repeating: selected, count: 4) }
        .onChange(of: enteredSteps.count) { _, _ in stepTests = Array(repeating: testPaths, count: 4) }
    }
}

private struct TaskDetailView: View {
    @ObservedObject var client: TaskClient
    @ObservedObject var documents: DocumentsClient
    let value: TaskSnapshot
    let connected: Bool
    let openProject: (UUID) -> Void
    @State private var confirmCancel = false
    @State private var showReview = false
    @State private var showApproval = false
    @State private var confirmReplan = false
    @State private var resultDraft: TaskResultDraft?
    @State private var reportSelection: CodingReportSelection?
    private var terminal: Bool { ["completed","failed","cancelled","interrupted","budget_exceeded"].contains(value.run.state) }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let id = value.plan.workspace_id { Button("Zum zugehörigen Projekt") { openProject(id) } }
                if value.plan.practice != nil { PracticeNextStepView(state: value.run.state, tests: value.run.tests) }
                Text(value.run.title).font(.title2).fontWeight(.semibold).textSelection(.enabled)
                RunOutcomeSummary(state: value.run.state, tests: value.run.tests, coding: value.plan.coding != nil,
                                  hasTestHistory: value.run.hasTestHistory)
                Label(value.plan.model_title ?? localModelTitle(value.plan.model), systemImage: "cpu")
                    .font(.caption).foregroundStyle(.secondary)
                taskActions
                if let error = value.run.error {
                    Label(error, systemImage: "exclamationmark.circle")
                        .font(.callout).foregroundStyle(.orange).textSelection(.enabled)
                }
                if let progress = value.progress {
                    TaskProgressPanel(progress: progress)
                }
                RunBudgetSummary(usedSeconds: value.run.used_seconds, totalSeconds: value.run.budget_seconds,
                                 usedActions: value.run.tool_count, totalActions: value.run.tool_budget)
                DisclosureGroup {
                    VStack(alignment: .leading, spacing: 7) {
                        Label(value.plan.coding == nil ? "Nur lesen und lokal antworten" : "Ausdrückliche Freigabe für diese Aufgabe", systemImage: "lock.shield")
                        if let grant = value.plan.coding {
                            Text("Schreiben: " + grant.write_paths.joined(separator: ", "))
                            if let paths = grant.new_paths, !paths.isEmpty { Text("Neu anlegen: " + paths.joined(separator: ", ")) }
                            Text("Unveränderte Tests: " + grant.test_paths.joined(separator: ", "))
                            if let groups = grant.step_tests { Text("Coding-Folge · \(groups.count) Schritte mit kumulativen Tests und gespeicherten Dateiversionen") }
                            if let files = grant.test_dependencies, !files.isEmpty { Text("Unverändert importierbare Testmodule: " + files.map(\.path).joined(separator: ", ")) }
                            if let files = grant.build_modules, !files.isEmpty { Text("Unveränderte TypeScript-Module · Kompilieren und geschützte Ausführung: " + files.map(\.path).joined(separator: ", ")) }
                            if let files = grant.context_files, !files.isEmpty { Text("Zusätzlich nur lesen: " + files.map(\.path).joined(separator: ", ")) }
                            Text((grant.profile.hasPrefix("typescript-node-") ? (grant.checker == nil ? "TypeScript-Laufzeittests · keine statische Typprüfung" : "TypeScript · statische Typprüfung und Laufzeittests") : grant.profile.hasPrefix("javascript-node-") ? "JavaScript node:test" : "Python unittest") + " · keine Pakete, Unterprozesse, Dateiänderungen durch Tests oder Netzwerk · maximal 3 Vorschläge je Schritt")
                            if grant.build_profile != nil { Text("Fester ESM-Build · Laufzeittests verwenden kompiliertes JavaScript · erzeugte Dateien im Verlauf") }
                            if grant.context_mode == "focused-v1" { Text("Modellkontext: gezielte Ausschnitte · vollständige Dateien getestet · Änderungen nur an gezeigten Stellen") }
                            Text("Originale bleiben unverändert bis zur gesonderten Übernahme im Review.")
                        } else { Text("Kein Schreiben · keine Befehle · kein Web · keine Cloud") }
                        Text("\(value.plan.paths.count + (value.plan.coding?.build_modules?.count ?? 0)) ausgewählte Dateien · \(value.run.budget_seconds / 60) Minuten Gesamtbudget")
                        ForEach(value.plan.paths, id: \.self) { Text($0).font(.system(size: 11, design: .monospaced)) }
                        if let ids = value.plan.document_ids, !ids.isEmpty { Text("\(ids.count) ausdrücklich freigegebene Dateien aus der Bibliothek · nur lesen") }
                    }.font(.caption).foregroundStyle(.secondary).padding(.top, 10)
                } label: {
                    Label(value.plan.coding == nil ? "Zugriffe · nur ausgewählte Inhalte lesen" : "Zugriffe · Schreiben nur in der Projektkopie", systemImage: "lock.shield")
                        .font(.callout)
                }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                    .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: AgentTheme.controlRadius))
                if let recipe = value.plan.workflow { Text("Rezept: " + recipe.name + " · Revision \(recipe.revision)" + (recipe.modified ? " · Auftragstext angepasst" : "")).font(.caption).foregroundStyle(.secondary) }
                if let position = value.queue_position { Text("Platz \(position) in der Warteschlange. Wartet gegebenenfalls auf Chat oder Coding.").font(.callout).foregroundStyle(.secondary) }
                if value.run.state == "completed" {
                    Text(value.plan.coding == nil ? "Alle Planschritte wurden beantwortet. Das Auftragsziel wurde nicht unabhängig geprüft; Tests wurden nicht ausgeführt." : "Der Coding-Lauf ist beendet. Das Review zeigt den aktuellen Stand. Frühere Testberichte bleiben auch nach Übernahme oder Verwerfen erhalten; sie garantieren nicht das gesamte Auftragsziel.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if value.run.state == "interrupted" {
                    Text("Nach einer Dienstunterbrechung wird nichts automatisch wiederholt. Der Zwischenstand bleibt hier erhalten; erstelle für einen neuen Versuch einen neuen Plan.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Text("Planschritte & Ergebnisse").font(.headline).accessibilityAddTraits(.isHeader)
                ForEach(Array(value.run.steps.enumerated()), id: \.element.id) { index,step in
                    VStack(alignment: .leading, spacing: 10) {
                        Text("\(index + 1). \(step.instruction)").font(.headline).textSelection(.enabled)
                        RunStatusLabel(state: step.state).font(.caption)
                        TaskStepOutput(step: step, stream: client.stream)
                        if let warning = step.citation_warning { Label(warning, systemImage: "exclamationmark.circle").font(.caption).foregroundStyle(.orange) }
                        if let sources = step.sources, !sources.isEmpty { SourceChips(sources: sources) }
                        if step.state == "completed" && !step.output.isEmpty {
                            Button { resultDraft = TaskResultDraft(key: "step." + step.id.uuidString, text: resultText(step.output, sources: step.sources, warning: step.citation_warning)) } label: {
                                Label("Als Datei exportieren …", systemImage: "square.and.arrow.up")
                            }.buttonStyle(.borderless).font(.caption)
                        }
                        if let attempts = step.attempts { Text("\(attempts) von 3 Änderungsvorschlägen").font(.caption).foregroundStyle(.secondary) }
                        if step.coding_checkpoint_id != nil { Label("Zwischenstand mit Dateiversionen gespeichert", systemImage: "checkmark.shield").font(.caption).foregroundStyle(.secondary) }
                        if let reports = step.test_reports {
                            ForEach(Array(reports.enumerated()), id: \.offset) { index,report in
                                DisclosureGroup {
                                    Text(report.log).font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                                    TypeCheckResultLabel(report: report)
                                    BuildResultView(client: client, report: report, runID: value.run.id)
                                    if let artifact = report.report_artifact_id {
                                        Button(report.log_truncated == true ? "Vollständigen Bericht öffnen …" : "Gespeicherten Bericht öffnen …") { reportSelection = CodingReportSelection(id: artifact, runID: value.run.id) }.font(.caption)
                                    }
                                    if let runtime = report.runtime { Text("Node-Laufzeit: " + runtime).font(.caption2).foregroundStyle(.secondary) }
                                    if let hashes = report.dependency_hashes { ForEach(hashes.keys.sorted(), id: \.self) { name in Text(name + " · " + (hashes[name] ?? "")).font(.system(.caption2, design: .monospaced)).textSelection(.enabled) } }
                                } label: {
                                    VStack(alignment: .leading, spacing: 5) {
                                        Label((index == 0 ? "Ausgangstests" : "Prüfung nach Änderung \(index)") + " · " + codingTestLabel(report.status),
                                              systemImage: report.status == "passed" ? "checkmark.seal" : "exclamationmark.circle")
                                        Text("\(report.tests_run) ausgeführt · \(report.failures) fehlgeschlagen · \(report.errors) Fehler · \(report.skipped) übersprungen · Exit \(report.exit_code)")
                                            .foregroundStyle(.secondary).monospacedDigit()
                                    }
                                }.font(.caption)
                            }
                        }
                        if let previous = step.previous_excerpt, !previous.isEmpty {
                            DisclosureGroup("Übernommener Zwischenstand · Ausschnitt") {
                                Text(previous).font(.caption).textSelection(.enabled)
                            }.font(.caption)
                        }
                        if !step.context.isEmpty {
                            DisclosureGroup("Verwendete Dateiausschnitte") {
                                ForEach(step.context) { source in
                                    VStack(alignment: .leading, spacing: 6) {
                                        Text(source.path).fontWeight(.medium)
                                        Text(source.used_bytes == 0 ? "Nicht im Kontext enthalten" : source.truncated ? "Ausschnitt" : "Vollständig verwendet").foregroundStyle(.secondary)
                                        Text(source.excerpt).font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                                    }.font(.caption).padding(.vertical, 6)
                                }
                            }.font(.caption)
                        }
                        if let lookups = step.context_lookups {
                            ForEach(lookups) { lookup in
                                DisclosureGroup((lookup.mode == "focused-v1" ? "Code-/Testkontext" : "Zusatzkontext") + " · Versuch \(lookup.attempt)") { CodingContextLookupView(value: lookup) }.font(.caption)
                            }
                        }
                        if let count = step.metrics.eval_count { Text("Modell meldet \(count) Ausgabetokens.").font(.caption2).foregroundStyle(.secondary) }
                    }.padding(16).frame(maxWidth: .infinity, alignment: .leading).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                }
            }.padding(.trailing, 8)
        }
        .sheet(isPresented: $showReview) { CodingReviewView(client: client) }
        .sheet(item: $reportSelection) { selection in CodingReportView(client: client, selection: selection) }
        .sheet(isPresented: $showApproval) { TaskApprovalView(client: client, runID: value.run.id, connected: connected) }
        .sheet(item: $resultDraft) { draft in ResultDraftView(client: documents, text: draft.text, draftID: draft.key) }
        .confirmationDialog("Neuen Planentwurf aus diesem Auftrag erstellen?", isPresented: $confirmReplan, titleVisibility: .visible) {
            Button("Auftragstext in neuen Entwurf übernehmen") { client.prepareFollowUp() }
            Button("Abbrechen", role: .cancel) {}
        } message: {
            Text("Ein vorhandener Textentwurf wird ersetzt. Projektkopie und bisherige Ergebnisse bleiben erhalten. Dateien, Zielpfade und Rechte erneut prüfen; es wird nichts gestartet.")
        }
        .confirmationDialog("Aufgabe abbrechen?", isPresented: $confirmCancel) {
            Button("Aufgabe abbrechen", role: .destructive) { Task { await client.action("task_cancel") } }
            Button("Weiterlaufen lassen", role: .cancel) {}
        } message: { Text("Die laufende Antwort wird gestoppt. Bereits gespeicherte Ergebnisse bleiben erhalten.") }
    }
    @ViewBuilder private var taskActions: some View {
        if client.archived {
            Label("Archivierte Aufgabe · schreibgeschützt", systemImage: "archivebox").font(.callout)
        }
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) { actionButtons }
            VStack(alignment: .leading, spacing: 10) { actionButtons }
        }
    }
    @ViewBuilder private var actionButtons: some View {
        if !client.archived {
            if value.run.state == "awaiting_approval" {
                Button("Freigabe prüfen …") { showApproval = true }
                    .buttonStyle(.borderedProminent).tint(AgentTheme.action)
                    .disabled(client.working || !connected)
            }
            if ["running", "queued"].contains(value.run.state) {
                Button("Nach Schritt pausieren") { Task { await client.action("task_pause") } }
                    .disabled(client.working || !connected)
            }
            if value.run.state == "paused" {
                Button("Fortsetzung prüfen") { Task { await client.action("task_resume") } }
                    .buttonStyle(.borderedProminent).tint(AgentTheme.action)
                    .disabled(client.working || !connected)
            }
            if !terminal {
                Button("Abbrechen", role: .destructive) { confirmCancel = true }
                    .disabled(client.working || !connected)
            }
        }
        if value.plan.coding != nil && terminal {
            Button { showReview = true; Task { await client.loadReview() } } label: {
                Label("Änderungen prüfen", systemImage: "doc.text.magnifyingglass")
            }.buttonStyle(.borderedProminent).tint(AgentTheme.action)
                .disabled(!connected || client.working)
        }
        if value.progress?.can_replan == true {
            Button("Neu planen …") { confirmReplan = true }
                .disabled(client.archived || client.working || !connected)
        }
    }

}
private struct TaskResultDraft: Identifiable { let id = UUID(); let key: String; let text: String }

private struct TaskStepOutput: View {
    let step: PlanStep
    @ObservedObject var stream: TaskStream
    @State private var expanded: Bool
    init(step: PlanStep, stream: TaskStream) {
        self.step = step
        self._stream = ObservedObject(wrappedValue: stream)
        self._expanded = State(initialValue: step.state == "running")
    }
    var body: some View {
        let text = stream.stepID == step.id ? stream.text : step.output
        if !text.isEmpty || step.state == "running" {
            DisclosureGroup("Antwort", isExpanded: $expanded) {
                if !text.isEmpty {
                    if step.state == "running" { LiveReplyText(text: text).padding(.top, 8) }
                    else { AgentReply(text: text).equatable().padding(.top, 8) }
                }
                else { ProgressView("Antwort wird vorbereitet …").controlSize(.small) }
            }.font(.callout)
                .onChange(of: step.state, initial: true) { _, state in if state == "running" { expanded = true } }
        }
    }
}
