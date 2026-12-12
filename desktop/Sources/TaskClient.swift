import Foundation
import Combine

func taskStateLabel(_ state: String) -> String {
    switch state {
    case "awaiting_approval": return "Plan prüfen"
    case "queued": return "In der Warteschlange"
    case "running": return "Wird bearbeitet"
    case "pausing": return "Pause nach diesem Schritt"
    case "paused": return "Pausiert"
    case "cancelling": return "Wird abgebrochen"
    case "cancelled": return "Abgebrochen"
    case "completed": return "Schritte bearbeitet"
    case "failed": return "Fehlgeschlagen"
    case "budget_exceeded": return "Limit erreicht"
    case "interrupted": return "Unterbrochen"
    default: return "Noch offen"
    }
}
struct TaskSummary: Decodable, Identifiable, Sendable {
    let id: UUID; let title: String; let state: String
    let completed_steps: Int; let total_steps: Int; let queue_position: Int?
}
struct TaskSource: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let excerpt: String; let truncated: Bool; let used_bytes: Int
    let start_line: Int?; let end_line: Int?; let reason: String?
    let sha256: String?
    let test_dependency: Bool?
}
struct TaskMetrics: Decodable, Sendable {
    let eval_count: Int?; let prompt_eval_count: Int?
}
struct PlanStep: Decodable, Identifiable, Sendable {
    let id: UUID; let instruction: String; let state: String; let output: String
    let metrics: TaskMetrics; let context: [TaskSource]
    let previous_excerpt: String?
    let attempts: Int?; let test_reports: [CodingTestReport]?
    let context_lookups: [CodingContextLookup]?
    let sources: [SourceReference]?; let citation_warning: String?
    let coding_checkpoint_id: UUID?
}
struct CodingTestReport: Decodable, Sendable {
    let status: String; let tests_run: Int; let failures: Int; let errors: Int; let skipped: Int
    let exit_code: Int; let log: String
    let dependency_hashes: [String: String]?
    let runtime: String?
    let log_truncated: Bool?
    let report_artifact_id: UUID?
    let type_check: String?
    let compiler: String?
    let runtime_tests: String?
    let build_status: String?
    let build_artifact_id: UUID?
    let build_outputs: [BuildOutputSummary]?
}
struct TypeCheckerSnapshot: Decodable, Sendable {
    let compiler: String; let node_types: String; let undici_types: String; let manifest_sha256: String
}
struct CodingGrant: Decodable, Sendable {
    let profile: String; let write_paths: [String]; let test_paths: [String]; let max_attempts: Int; let new_paths: [String]?
    let context_files: [CodingContextFile]?
    let test_dependencies: [CodingContextFile]?
    let test_layout: [String]?
    let context_mode: String?
    let base_profile: String?
    let step_tests: [[String]]?
    let checker: TypeCheckerSnapshot?
    let build_profile: String?
    let build_modules: [CodingContextFile]?
}
struct CodingReviewFile: Decodable, Identifiable, Sendable {
    var id: String { path }
    let path: String; let ticket: String; let diff: String; let source: String; let tests: String; let change_type: String?
}
private struct CodingReviewList: Decodable, Sendable { let items: [CodingReviewFile] }
private struct CodingAdoption: Decodable, Sendable { let path: String; let state: String }
struct TaskRecipe: Decodable, Identifiable, Sendable {
    let id: UUID; let name: String; let title: String; let steps: [String]
    let coding: Bool; let context: String; let revision: Int; let builtin: Bool; let is_archived: Bool
}
struct TaskRecipeReference: Decodable, Sendable {
    let id: UUID; let name: String; let revision: Int; let context: String; let modified: Bool
}
private struct TaskRecipeList: Decodable, Sendable { let items: [TaskRecipe] }
struct PlanRecord: Decodable, Sendable {
    let id: UUID; let workspace_id: UUID?; let paths: [String]; let budget_seconds: Int
    let instructions: [String]
    let workflow: TaskRecipeReference?
    let coding: CodingGrant?
    let practice: PracticeProvenance?
    let model: String?
    let model_title: String?
    let document_ids: [UUID]?
}
struct TaskRun: Decodable, Sendable {
    let id: UUID; let title: String; let state: String; let conversation_id: UUID
    let plan_hash: String
    let budget_seconds: Int; let used_seconds: Double; let tool_count: Int; let tool_budget: Int
    let steps: [PlanStep]; let error: String?; let is_archived: Bool; let conversation_is_archived: Bool
    let tests: String
    var hasTestHistory: Bool { steps.contains { $0.test_reports?.isEmpty == false } }
}
struct TaskAction: Decodable, Identifiable, Sendable {
    let id: UUID; let kind: String; let state: String; let label: String
    let path: String?; let created_at: String; let finished_at: String?
}
struct TaskCheckpoint: Decodable, Identifiable, Sendable {
    let id: UUID; let kind: String; let label: String; let created_at: String
    let completed_steps: Int; let current_step: Int?; let tests: String; let tool_count: Int
}
struct TaskProgress: Decodable, Sendable {
    let headline: String; let detail: String; let completed_steps: Int; let total_steps: Int
    let current_step: Int?; let current_action: TaskAction?; let actions: [TaskAction]
    let has_more_actions: Bool; let checkpoints: [TaskCheckpoint]
    let can_replan: Bool; let can_review: Bool; let waiting_for_execution: Bool
}
struct TaskSnapshot: Decodable, Sendable {
    let run: TaskRun; let plan: PlanRecord; let queue_position: Int?; let cursor: Int
    let progress: TaskProgress?
}
private struct TaskList: Decodable, Sendable { let items: [TaskSummary]; let active_run_id: UUID? }
private struct TaskFilePage: Decodable, Sendable { let items: [ProjectFile]; let has_more: Bool }

@MainActor
final class TaskStream: ObservableObject {
    @Published var stepID: UUID?
    @Published var text = ""
}

@MainActor
final class TaskClient: ObservableObject {
    @Published private(set) var items: [TaskSummary] = []
    @Published private(set) var recipes: [TaskRecipe] = []
    @Published private(set) var document: TaskSnapshot?
    @Published private(set) var working = false
    @Published private(set) var running = false
    @Published private(set) var contextFiles: [ProjectFile] = []
    @Published private(set) var moreContextFiles = false
    @Published var error: String?
    @Published private(set) var draftRevision = 0
    @Published private(set) var draft = TaskDraftState()
    private var analysisDraft: TaskDraftState?
    private var codingDraft: TaskDraftState?
    var preparedPractice: PreparedPractice? { draft.practice }
    var draftNotice: String {
        get { draft.notice }
        set { draft.notice = newValue }
    }
    @Published var draftCoding = false
    @Published private(set) var reviewFiles: [CodingReviewFile] = []
    @Published private(set) var reviewLoaded = false
    @Published private(set) var reviewRunID: UUID?
    @Published private(set) var adoptionMessage = ""
    let stream = TaskStream()
    private let archive: ArchiveClient
    private var cursor = 0
    private var generation = 0
    private var filesGeneration = 0
    private var pending: Task<Void,Never>?
    var archived: Bool { document?.run.is_archived == true || document?.run.conversation_is_archived == true }
    var codingMode: Bool { document.map { $0.plan.coding != nil } ?? draftCoding }
    var codingModeChanges: AnyPublisher<Bool, Never> {
        Publishers.CombineLatest($document.map { $0.map { $0.plan.coding != nil } }, $draftCoding)
            .map { documentMode, draftMode in documentMode ?? draftMode }
            .removeDuplicates().eraseToAnyPublisher()
    }

    init(archive: ArchiveClient) {
        self.archive = archive
        archive.onTaskEvent = { [weak self] event in self?.received(event) }
    }
    deinit { pending?.cancel() }
    /// Navigation resumes a draft; only an explicit new-plan action resets it.
    func resumePlan(coding: Bool) {
        guard !working else { return }
        if draftCoding { codingDraft = draft } else { analysisDraft = draft }
        let restored = coding ? codingDraft : analysisDraft
        showDraft(restored ?? TaskDraftState(), coding: coding)
    }
    func newPlan(coding: Bool = false, workspaceID: UUID? = nil) {
        guard !working else { return }
        if draftCoding { codingDraft = draft } else { analysisDraft = draft }
        showDraft(TaskDraftState(workspace: workspaceID?.uuidString ?? ""), coding: coding)
    }
    private func showDraft(_ value: TaskDraftState, coding: Bool) {
        generation += 1; filesGeneration += 1; draftRevision += 1
        draft = value
        if coding { codingDraft = value } else { analysisDraft = value }
        draftCoding = coding; document = nil; stream.stepID = nil; stream.text = ""
        contextFiles = []; moreContextFiles = false
        reviewFiles = []; reviewLoaded = false; reviewRunID = nil; adoptionMessage = ""
        UserDefaults.standard.removeObject(forKey: "nativeTaskID")
    }
    func usePractice(_ value: PreparedPractice) {
        guard value.supported else { error = "Übungsentwurf ist ungültig."; return }
        newPlan(coding: true, workspaceID: value.workspace.id)
        draft.seedPractice(value)
        draftNotice = "Übungsentwurf vorbereitet. Dateien und Tests sind vorausgewählt. Erst Plan prüfen und freigeben; Anfangsfehler sind beabsichtigt."
    }
    func refreshRecipes() async {
        do { recipes = try await archive.rpc("workflow_list", as: TaskRecipeList.self).items }
        catch { self.error = error.localizedDescription }
    }
    func saveRecipe(name: String, title: String, steps: String, coding: Bool, context: String, updating: TaskRecipe?) async -> TaskRecipe? {
        guard !working else { return nil }
        working = true; error = nil
        defer { working = false }
        var params: [String: WireValue] = ["name": .text(name), "title": .text(title), "steps": .strings(steps.split(separator: "\n").map { String($0).trimmingCharacters(in: .whitespaces) }), "coding": .flag(coding), "context": .text(context)]
        if let updating { params["workflow_id"] = .text(updating.id.uuidString); params["expected_revision"] = .number(updating.revision) }
        do {
            let recipe = try await archive.rpc("workflow_save", params: params, as: TaskRecipe.self)
            await refreshRecipes(); return recipe
        } catch { self.error = error.localizedDescription; return nil }
    }
    func archiveRecipe(_ recipe: TaskRecipe) async {
        guard !working && !recipe.builtin else { return }
        working = true; error = nil
        defer { working = false }
        do {
            let _: TaskRecipe = try await archive.rpc(recipe.is_archived ? "workflow_restore" : "workflow_archive", params: ["workflow_id": .text(recipe.id.uuidString)], as: TaskRecipe.self)
            await refreshRecipes()
        } catch { self.error = error.localizedDescription }
    }
    func prepareFollowUp() {
        guard let value = document, !archived,
              ["completed","failed","cancelled","budget_exceeded","interrupted"].contains(value.run.state) else { return }
        UserDefaults.standard.set(value.run.title, forKey: "planDraftTitle")
        UserDefaults.standard.set(value.plan.instructions.joined(separator: "\n"), forKey: "planDraftSteps")
        newPlan(coding: value.plan.coding != nil, workspaceID: value.plan.workspace_id)
        draftNotice = "Auftragstext übernommen. Vorhandene Änderungen bleiben in der Kopie. Dateien, neue Zielpfade und Tests erneut auswählen und den neuen Plan prüfen. Das Modell richtet sich nach der aktuellen Auswahl."
    }
    func refreshProgress() async {
        guard items.contains(where: { ["queued","running","pausing","cancelling"].contains($0.state) }) else { return }
        await refresh()
        if let current = document, ["queued","running","pausing","cancelling"].contains(current.run.state) { await open(current.run.id) }
    }
    func refresh() async {
        do {
            let list = try await archive.rpc("task_list", as: TaskList.self)
            items = list.items; running = list.active_run_id != nil
            if document == nil, let raw = UserDefaults.standard.string(forKey: "nativeTaskID"), let id = UUID(uuidString: raw) {
                await open(id, restoring: true)
            }
        } catch { self.error = error.localizedDescription }
    }
    func open(_ id: UUID, restoring: Bool = false) async {
        generation += 1
        let expected = generation
        do {
            let value = try await archive.rpc("task_get", params: ["run_id": .text(id.uuidString)], as: TaskSnapshot.self)
            guard generation == expected else { return }
            adopt(value)
        } catch {
            guard generation == expected else { return }
            if restoring, (error as? ArchiveFailure)?.missingRecord == true { return }
            self.error = error.localizedDescription
        }
    }
    private func adopt(_ value: TaskSnapshot) {
        if document?.run.id == value.run.id && value.cursor < cursor { return }
        if document?.run.id != value.run.id {
            reviewFiles = []; reviewLoaded = false; reviewRunID = nil; adoptionMessage = ""
        }
        document = value; cursor = value.cursor
        UserDefaults.standard.set(value.run.id.uuidString, forKey: "nativeTaskID")
        if let step = value.run.steps.first(where: { $0.state == "running" }) {
            stream.stepID = step.id; stream.text = step.output
        } else { stream.stepID = nil; stream.text = "" }
    }
    func create(title: String, steps: String, workspace: String, paths: Set<String>, longRun: Bool, coding: Bool = false, writePaths: Set<String> = [], testPaths: Set<String> = [], documentIDs: [String] = [], newPaths: [String] = [], contextPaths: Set<String> = [], dependencyPaths: Set<String> = [], codingLanguage: String = "python", focusedContext: Bool = false, staticTypecheck: Bool = false, buildCheck: Bool = false, codingStepTests: [[String]]? = nil, recipe: TaskRecipe? = nil) async -> Bool {
        guard !working else { return false }
        working = true
        defer { working = false }
        var params: [String: WireValue] = ["title": .text(title), "steps": .strings(steps.split(separator: "\n").map(String.init)),
            "budget_seconds": .number(longRun ? 7200 : 600), "model": .text(coding ? defaultLocalModel : (UserDefaults.standard.string(forKey: "preferredLocalModel") ?? defaultLocalModel))]
        if !workspace.isEmpty { params["workspace_id"] = .text(workspace); params["paths"] = .strings(coding ? [] : paths.sorted()) }
        if coding {
            params["coding"] = .flag(true); params["write_paths"] = .strings(writePaths.sorted()); params["test_paths"] = .strings(testPaths.sorted()); params["new_paths"] = .strings(newPaths)
            if codingLanguage != "python" { params["coding_language"] = .text(codingLanguage) }
            if codingLanguage == "typescript" && staticTypecheck { params["static_typecheck"] = .flag(true) }
            if codingLanguage == "typescript" && buildCheck { params["build_check"] = .flag(true) }
            if focusedContext { params["focused_context"] = .flag(true) }
            if let codingStepTests { params["coding_step_tests"] = .groups(codingStepTests) }
            if !contextPaths.isEmpty { params["context_paths"] = .strings(contextPaths.sorted()) }
            if !dependencyPaths.isEmpty { params["dependency_paths"] = .strings(dependencyPaths.sorted()) }
        }
        if !documentIDs.isEmpty { params["document_ids"] = .strings(documentIDs) }
        if let recipe { params["workflow_id"] = .text(recipe.id.uuidString); params["workflow_revision"] = .number(recipe.revision) }
        do {
            let value = try await archive.rpc("task_create", params: params, as: TaskSnapshot.self)
            generation += 1; adopt(value); await refresh()
            return true
        } catch { self.error = error.localizedDescription; return false }
    }
    func loadReview() async {
        guard !working, let id = document?.run.id else { return }
        working = true; reviewLoaded = false; reviewFiles = []; adoptionMessage = ""
        reviewRunID = nil
        defer { working = false }
        do {
            let result = try await archive.rpc("task_review", params: ["run_id": .text(id.uuidString)], as: CodingReviewList.self)
            guard document?.run.id == id else { return }
            reviewFiles = result.items; reviewLoaded = true; reviewRunID = id
        } catch { self.error = error.localizedDescription }
    }
    func buildArtifact(runID: UUID, artifactID: UUID) async throws -> BuildArtifact {
        try await archive.rpc("task_build_artifact", params: ["run_id": .text(runID.uuidString), "artifact_id": .text(artifactID.uuidString)], as: BuildArtifact.self)
    }
    func testReport(runID: UUID, artifactID: UUID) async throws -> CodingTestReport {
        try await archive.rpc("task_test_report", params: ["run_id": .text(runID.uuidString), "artifact_id": .text(artifactID.uuidString)], as: CodingTestReport.self)
    }
    func adopt(_ file: CodingReviewFile, resetCopy: Bool = false) async {
        guard !working, !archived, document?.run.id == reviewRunID,
              reviewFiles.contains(where: { $0.ticket == file.ticket }) else { return }
        working = true
        defer { working = false }
        do {
            let result = try await archive.rpc(resetCopy ? "task_reset_copy" : "task_adopt", params: ["ticket": .text(file.ticket), "confirmed": .flag(true)], as: CodingAdoption.self)
            if result.state == "completed" {
                reviewFiles.removeAll { $0.ticket == file.ticket }
                adoptionMessage = result.path + (resetCopy ? " wurde in der Kopie auf den Stand vor diesem Auftrag zurückgesetzt." : " wurde ins Original übernommen.")
            }
        } catch { self.error = error.localizedDescription }
    }
    func approvalPreview(_ id: UUID) async throws -> TaskApprovalPreview {
        try await archive.rpc("task_approval_preview", params: ["run_id": .text(id.uuidString)], as: TaskApprovalPreview.self)
    }
    func codingContextPreview(_ id: UUID) async throws -> CodingContextPreview {
        try await archive.rpc("task_context_preview", params: ["run_id": .text(id.uuidString)], as: CodingContextPreview.self)
    }
    func approve(_ preview: TaskApprovalPreview) async -> Bool {
        guard !working, let value = document, value.run.id == preview.run_id,
              value.run.state == "awaiting_approval", value.run.plan_hash == preview.plan_hash, !archived else { return false }
        working = true; error = nil
        defer { working = false }
        do {
            let result = try await archive.rpc("task_approve", params: ["run_id": .text(preview.run_id.uuidString), "expected_plan_hash": .text(preview.plan_hash)], as: TaskSnapshot.self)
            if document?.run.id == preview.run_id { adopt(result) }
            await refresh(); return true
        } catch { self.error = error.localizedDescription; return false }
    }
    func action(_ method: String) async {
        guard !working, let id = document?.run.id else { return }
        guard ["task_pause","task_resume","task_cancel"].contains(method) else { return }
        working = true
        defer { working = false }
        do {
            let value = try await archive.rpc(method, params: ["run_id": .text(id.uuidString)], as: TaskSnapshot.self)
            if document?.run.id == id { adopt(value) }
            await refresh()
        } catch { self.error = error.localizedDescription }
    }
    func loadFiles(_ workspace: String) async {
        filesGeneration += 1
        let expected = filesGeneration
        contextFiles = []; moreContextFiles = false
        guard !workspace.isEmpty else { return }
        do {
            let page = try await archive.rpc("workspace_files", params: ["workspace_id": .text(workspace), "limit": .number(200)], as: TaskFilePage.self)
            if filesGeneration == expected { contextFiles = page.items.filter { !$0.excluded }; moreContextFiles = page.has_more }
        } catch { if filesGeneration == expected { self.error = error.localizedDescription } }
    }
    private func received(_ event: ArchiveEvent) {
        if event.kind.hasPrefix("workflow.") {
            if !working { Task { await refreshRecipes() } }
            return
        }
        if event.kind == "task.delta" {
            guard let payload = event.payload, payload.run_id == document?.run.id, event.seq > cursor else { return }
            cursor = event.seq
            if stream.stepID != payload.step_id {
                stream.stepID = payload.step_id
                stream.text = document?.run.steps.first(where: { $0.id == payload.step_id })?.output ?? ""
            }
            stream.text += payload.delta ?? ""
            return
        }
        pending?.cancel()
        pending = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(80)) } catch { return }
            guard let self else { return }
            await self.refresh()
            if let id = self.document?.run.id { await self.open(id) }
        }
    }
}
