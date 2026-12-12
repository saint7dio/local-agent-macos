import Foundation
import Observation

/// Session-owned form choices. These are not execution grants: saving a plan
/// still requires the existing backend validation and separate approval.
@Observable @MainActor
final class TaskDraftState {
    var practiceTitle: String? = nil
    var practiceSteps: String? = nil
    var workspace: String = ""
    var paths: Set<String> = []
    var longRun: Bool = false
    var writePaths: Set<String> = []
    var testPaths: Set<String> = []
    var newPaths: String = ""
    var contextPaths: Set<String> = []
    var dependencyPaths: Set<String> = []
    var codingLanguage: String = "python"
    var focusedContext: Bool = false
    var staticTypecheck: Bool = false
    var buildCheck: Bool = false
    var sequenceEnabled: Bool = false
    var stepTests: [Set<String>] = Array(repeating: [], count: 4)
    var documentIDs: Set<String> = []
    var loadedRecipe: TaskRecipe? = nil
    var notice = ""
    var practice: PreparedPractice?

    init(workspace: String = "") { self.workspace = workspace }

    func seedPractice(_ value: PreparedPractice) {
        practice = value
        practiceTitle = value.draft.title
        practiceSteps = value.draft.steps.joined(separator: "\n")
        workspace = value.workspace.id.uuidString
        codingLanguage = value.draft.coding_language
        writePaths = Set(value.draft.write_paths)
        testPaths = Set(value.draft.test_paths)
        dependencyPaths = Set(value.draft.dependency_paths)
        staticTypecheck = value.draft.static_typecheck
        buildCheck = value.draft.build_check
        focusedContext = value.draft.focused_context
        sequenceEnabled = true
        let groups = value.draft.coding_step_tests.prefix(4).map { Set($0) }
        stepTests = groups + Array(repeating: [], count: 4 - groups.count)
    }
}
