import Foundation
import AppKit
import Combine
@preconcurrency import UserNotifications

enum NativeChecks {
    static func notificationDiagnostics() -> Never {
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            let values = ["authorizationStatus": settings.authorizationStatus.rawValue,
                          "alertSetting": settings.alertSetting.rawValue,
                          "soundSetting": settings.soundSetting.rawValue]
            let data = try! JSONSerialization.data(withJSONObject: values, options: [.sortedKeys])
            print(String(decoding: data, as: UTF8.self))
            exit(0)
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + 10) { exit(124) }
        RunLoop.main.run()
        exit(1)
    }

    @MainActor static func run() {
        precondition(WindowLayout.fitted(CGSize(width: 1200, height: 800), maximum: CGSize(width: 1500, height: 950)) == CGSize(width: 1200, height: 800))
        precondition(WindowLayout.fitted(CGSize(width: 1440, height: 900), maximum: CGSize(width: 1280, height: 820)) == CGSize(width: 1280, height: 820))
        precondition(WindowLayout.fitted(.zero, maximum: CGSize(width: 1500, height: 950)) == CGSize(width: 900, height: 600))
        let archive = ArchiveClient(root: URL(fileURLWithPath: "/private/tmp/local-agent-native-check"))
        var publications = 0
        let observation = archive.objectWillChange.sink { publications += 1 }
        defer { observation.cancel() }
        let chat = ChatClient(archive: archive)
        var chatPublications = 0
        let chatObservation = chat.objectWillChange.sink { chatPublications += 1 }
        defer { chatObservation.cancel() }
        let fragment = "🟣 Text\n`Code` "
        chat.stream.runID = UUID()
        for _ in 0..<600 { chat.stream.text += fragment }
        precondition(chat.stream.text == String(repeating: fragment, count: 600))
        precondition(chatPublications == 0, "Live fragments must not invalidate the whole chat client")
        let taskClient = TaskClient(archive: archive)
        var modes: [Bool] = []
        let modeObservation = taskClient.codingModeChanges.sink { modes.append($0) }
        defer { modeObservation.cancel() }
        taskClient.draftCoding = true
        taskClient.draftCoding = true
        for _ in 0..<600 { taskClient.stream.text += fragment }
        taskClient.draftCoding = false
        precondition(modes == [false, true, false], "Navigation updates only when task mode changes")
        // Draft navigation must preserve choices, but an explicit new plan must
        // never inherit them. Restore the user's selection after this local check.
        let savedTaskID = UserDefaults.standard.object(forKey: "nativeTaskID")
        defer {
            if let savedTaskID { UserDefaults.standard.set(savedTaskID, forKey: "nativeTaskID") }
            else { UserDefaults.standard.removeObject(forKey: "nativeTaskID") }
        }
        let analysis = taskClient.draft
        analysis.workspace = "analysis-project"
        analysis.paths = ["notes.md"]
        analysis.documentIDs = ["document-a"]
        taskClient.resumePlan(coding: true)
        let coding = taskClient.draft
        precondition(coding !== analysis && coding.workspace.isEmpty)
        coding.workspace = "code-project"
        coding.codingLanguage = "typescript"
        coding.writePaths = ["main.mts"]
        coding.testPaths = ["main.test.mts"]
        coding.dependencyPaths = ["helper.mts"]
        coding.contextPaths = ["reference.py"]
        coding.newPaths = "new.py"
        coding.staticTypecheck = true; coding.buildCheck = true
        coding.sequenceEnabled = true; coding.focusedContext = true; coding.longRun = true
        coding.stepTests = [["first.test.mts"], ["main.test.mts"], [], []]
        taskClient.resumePlan(coding: false)
        precondition(taskClient.draft === analysis && taskClient.draft.paths == ["notes.md"])
        precondition(taskClient.draft.documentIDs == ["document-a"])
        taskClient.resumePlan(coding: true)
        precondition(taskClient.draft === coding && coding.workspace == "code-project")
        precondition(coding.codingLanguage == "typescript" && coding.writePaths == ["main.mts"])
        precondition(coding.testPaths == ["main.test.mts"] && coding.dependencyPaths == ["helper.mts"])
        precondition(coding.staticTypecheck && coding.buildCheck && coding.longRun && coding.focusedContext)
        precondition(coding.stepTests[0] == ["first.test.mts"] && coding.stepTests[1] == ["main.test.mts"])
        taskClient.newPlan(coding: true)
        precondition(taskClient.draft !== coding && taskClient.draft.workspace.isEmpty)
        precondition(taskClient.draft.writePaths.isEmpty && taskClient.draft.testPaths.isEmpty)
        precondition(!taskClient.draft.longRun && !taskClient.draft.buildCheck)
        taskClient.resumePlan(coding: false)
        precondition(taskClient.draft === analysis, "New code plans must not erase the analysis draft")
        taskClient.newPlan(coding: true, workspaceID: UUID(uuidString: "00000000-0000-0000-0000-000000000001"))
        precondition(taskClient.draft.workspace == "00000000-0000-0000-0000-000000000001")
        precondition(taskClient.draft.writePaths.isEmpty, "A project seed is not a file grant")
        for state in ["pending", "awaiting_approval", "queued", "running", "pausing", "paused", "cancelling", "cancelled", "completed", "failed", "budget_exceeded", "interrupted"] {
            precondition(RunStatePresentation(state).label == taskStateLabel(state))
        }
        precondition(RunStatePresentation("completed").tone == .neutral)
        precondition(RunStatePresentation("failed").tone == .caution)
        precondition(RunStatePresentation("future_state").label == "Status unbekannt")
        precondition(codingTestLabel("not_run") == "Nicht ausgeführt")
        precondition(RunOutcomeSummary.testLabel("not_run", coding: true, hasTestHistory: true) == "Aktueller Dateistand noch nicht geprüft")
        precondition(RunOutcomeSummary.testLabel("not_run", coding: true, hasTestHistory: false) == "Nicht ausgeführt")
        precondition(codingTestLabel("unrecognized") == "Teststatus unbekannt")
        let diff = "--- Original/a.py\r\n+++ Projektkopie/a.py\r\n@@ -1 +1 @@\r\n-🟣 e\u{301}\r\n+  x = '<script>'\r\n Kontext\r\n\\ No newline at end of file"
        let diffLines = ReviewDiff.lines(diff)
        precondition(diffLines.map(\.raw).joined().utf8.elementsEqual(diff.utf8))
        precondition(diffLines.map(\.role) == [.header, .header, .hunk, .deletion, .addition, .context, .context])
        precondition(String(ReviewDiff.attributed(diff).characters).utf8.elementsEqual(diff.utf8))
        precondition(ReviewDiff.lines("").isEmpty)
        precondition(ReviewDiff.lines("+ohne Zeilenende").first?.raw == "+ohne Zeilenende")
        for input in ["", "🟣", "a\n", String(repeating: "🟣 Zeile\n", count: 16),
                      String(repeating: "\n", count: 33), String(repeating: "Langer Absatz ", count: 1000),
                      String(repeating: "```swift\nlet x = 1\n```\n", count: 30)] {
            let blocks = LiveReplyBlock.split(input)
            precondition(blocks.map(\.text).joined() == input)
            precondition(Set(blocks.map(\.id)).count == blocks.count)
            precondition(blocks.allSatisfy { $0.text.count <= LiveReplyBlock.maximumCharacters })
        }
        for unit in ["x", "👩🏽‍💻", "e\u{301}", "\r\n", "中文 "] {
            let input = String(repeating: unit, count: 5000)
            let blocks = LiveReplyBlock.split(input)
            precondition(blocks.map(\.text).joined().utf8.elementsEqual(input.utf8))
            precondition(blocks.allSatisfy { $0.text.count <= LiveReplyBlock.maximumCharacters })
            let extended = LiveReplyBlock.split(input + " weitere Ausgabe")
            precondition(blocks.dropLast().elementsEqual(extended.prefix(blocks.count - 1)))
        }
        let boundary = String(repeating: "x", count: LiveReplyBlock.maximumCharacters)
        precondition(LiveReplyBlock.split(boundary).count == 1)
        precondition(LiveReplyBlock.split(boundary + "y").map(\.text) == [boundary, "y"])
        let stable = String(repeating: "🟣 Zeile\n", count: 32)
        let first = LiveReplyBlock.split(stable + "Anfang")
        let next = LiveReplyBlock.split(stable + "Anfang und Fortsetzung")
        precondition(first.dropLast().elementsEqual(next.dropLast()))
        _ = NSApplication.shared
        let liveView = StreamingTextView()
        var nativeText = "A👩🏽‍💻 e\u{301} 中文\r\n"
        liveView.replace(with: nativeText)
        liveView.setSelectedRange(NSRange(location: 0, length: 1))
        for i in 0..<600 {
            nativeText += "🟣 Fragment \(i)\n"
            liveView.replace(with: nativeText)
            precondition(liveView.string.utf8.elementsEqual(nativeText.utf8))
        }
        precondition(liveView.selectedRange() == NSRange(location: 0, length: 1))
        for replacement in ["e", "e\u{301}", "é", "", "```swift\nlet x = 1\n```", String(repeating: "Absatz 🟣 ", count: 2000)] {
            liveView.replace(with: replacement)
            precondition(liveView.string.utf8.elementsEqual(replacement.utf8))
            precondition(liveView.textStorage?.length == replacement.utf16.count)
        }
        let wide = liveView.measuredHeight(width: 800)
        let narrow = liveView.measuredHeight(width: 320)
        precondition(wide.isFinite && narrow.isFinite && narrow > wide && wide > 20)
        precondition(liveView.measuredHeight(width: 320) == narrow)
        liveView.replace(with: "")
        precondition(liveView.measuredHeight(width: 320) < narrow)
        // Keep the same first native surface as subsequent blocks are added.
        let firstSurface = StreamingTextView()
        let beforeBlocks = LiveReplyBlock.split(String(repeating: "🟣 Zeile\n", count: 16))
        firstSurface.replace(with: beforeBlocks[0].displayedText)
        firstSurface.setSelectedRange(NSRange(location: 0, length: 2))
        let afterBlocks = LiveReplyBlock.split(String(repeating: "🟣 Zeile\n", count: 600))
        firstSurface.replace(with: afterBlocks[0].displayedText)
        precondition(firstSurface.selectedRange() == NSRange(location: 0, length: 2))
        precondition(afterBlocks.map(\.text).joined() == String(repeating: "🟣 Zeile\n", count: 600))
        for block in afterBlocks {
            let surface = StreamingTextView()
            surface.replace(with: block.displayedText)
            precondition(surface.string.utf8.elementsEqual(block.displayedText.utf8))
            precondition(surface.measuredHeight(width: 400).isFinite)
        }
        for ending in ["\n", "\r\n", "\r", "\u{2028}"] {
            let raw = String(repeating: "A" + ending, count: 16)
            let blocks = LiveReplyBlock.split(raw + "weiter")
            precondition(blocks[0].displayedText == String(raw.dropLast()))
        }
        let lineSample = String(repeating: "Lesbarer Text\n", count: 48)
        let fullSurface = StreamingTextView()
        fullSurface.replace(with: lineSample)
        let fullHeight = fullSurface.measuredHeight(width: 400)
        var blockHeight: CGFloat = 0
        let lineBlocks = LiveReplyBlock.split(lineSample)
        for block in lineBlocks {
            let surface = StreamingTextView()
            surface.replace(with: block.displayedText)
            blockHeight += surface.measuredHeight(width: 400)
        }
        blockHeight += LiveReplyBlock.spacing * CGFloat(lineBlocks.count - 1)
        // Only per-surface rounding may add height, not a second line break.
        precondition(abs(blockHeight - fullHeight) <= CGFloat(lineBlocks.count) + 1)
        let renderCache = ReplyRenderCache()
        for input in ["", "**Fett** 🟣 e\u{301}", "```swift\nlet x = 1\n```",
                      "Offen ```code", "[Link](https://example.com)", "Zeile\r\nZwei"] {
            let cached = renderCache.document(for: input)
            precondition(cached.sections == RenderedReply(text: input).sections)
            renderCache.removeAll()
            precondition(renderCache.document(for: input).sections == cached.sections)
        }
        let preserved = renderCache.document(for: "```swift\n🟣 let x = 1\n```")
        if case .code(let code) = preserved.sections[0].content {
            precondition(code.language == "swift" && code.source == "🟣 let x = 1\n")
        } else { preconditionFailure("Fenced code must remain literal") }
        func codeBlocks(_ text: String) -> [ReplyCode] {
            RenderedReply(text: text).sections.compactMap {
                if case .code(let code) = $0.content { return code }; return nil
            }
        }
        precondition(codeBlocks("Prosa mit ``` innerhalb der Zeile").isEmpty)
        precondition(codeBlocks("    ```swift\nCode\n    ```").isEmpty)
        precondition(codeBlocks("```\n  a\r\n\r\n🟣 e\u{301}\r\n``` trailing\r\n```\r\nEnde") == [
            ReplyCode(language: nil, source: "  a\r\n\r\n🟣 e\u{301}\r\n``` trailing\r\n")])
        precondition(codeBlocks("````markdown\n```swift\nlet x = 1\n```\n````") == [
            ReplyCode(language: "markdown", source: "```swift\nlet x = 1\n```\n")])
        precondition(codeBlocks("```python\n    pass") == [ReplyCode(language: "python", source: "    pass")])
        precondition(codeBlocks("```swift\n```") == [ReplyCode(language: "swift", source: "")])
        precondition(codeBlocks("```c++ title\nint x;\n```\n```../../evil\nx\n```") == [
            ReplyCode(language: "c++", source: "int x;\n"), ReplyCode(language: nil, source: "x\n")])
        let fenced = RenderedReply(text: "Vorher\n```js\nx()\n```\nNachher")
        precondition(fenced.sections.count == 3 && fenced.sections.map(\.id) == [0, 1, 2])
        if case .prose(let text) = fenced.sections[2].content {
            precondition(String(text.characters) == "Nachher")
        } else { preconditionFailure("Text after a fence must remain visible") }
        let summaryJSON = #"{"id":"42a14658-ee3b-4afc-981a-f218fe04964e","kind":"run","mode":"task","run_id":"42a14658-ee3b-4afc-981a-f218fe04964e","conversation_id":"10f31378-aa02-4d11-848a-0a2fc1337662","title":"Eigene Prüfung","created_at":"2026-11-02T00:00:00Z","state":"running","is_archived":false,"run_is_archived":false,"conversation_is_archived":false,"effective_is_archived":false,"can_archive":false}"#
        let summary = try! JSONDecoder().decode(ArchiveSummary.self, from: Data(summaryJSON.utf8))
        precondition(summary.entryLabel == "Aufgabe" && summary.entrySymbol == "arrow.triangle.2.circlepath")
        func historyVariant(kind: String, mode: String, state: String) -> ArchiveSummary {
            var raw = try! JSONSerialization.jsonObject(with: Data(summaryJSON.utf8)) as! [String: Any]
            raw["kind"] = kind; raw["mode"] = mode; raw["state"] = state
            return try! JSONDecoder().decode(ArchiveSummary.self, from: JSONSerialization.data(withJSONObject: raw))
        }
        precondition(historyVariant(kind: "run", mode: "chat", state: "completed").entryLabel == "Chat-Antwort")
        precondition(historyVariant(kind: "run", mode: "chat", state: "completed").entrySymbol == "bubble.left")
        precondition(historyVariant(kind: "conversation", mode: "chat", state: "idle").entryLabel == "Chat")
        precondition(historyVariant(kind: "conversation", mode: "task", state: "completed").entryLabel == "Aufgabengespräch")
        precondition(historyVariant(kind: "run", mode: "task", state: "completed").outcome == "Schritte bearbeitet · Ziel ungeprüft")
        precondition(historyVariant(kind: "run", mode: "task", state: "new_state").outcome == "Status unbekannt")
        let readable = DocumentSection(id: "p5", label: "Seite 5", text: "Text", method: "text", truncated: false)
        let unreadable = DocumentSection(id: "scan", label: "Scan", text: "", method: "unreadable", truncated: false)
        let fourSections: Set<String> = ["hidden1", "p2", "p3", "p4"]
        precondition(readable.applyingSelection(true, to: fourSections) == fourSections)
        precondition(readable.selectionUnavailableReason(selectedCount: 4, selected: false) != nil)
        let threeSections = fourSections.subtracting(["p2"])
        let selected = readable.applyingSelection(true, to: threeSections)
        precondition(selected.count == 4 && selected.contains("hidden1") && selected.contains("p5"))
        precondition(readable.applyingSelection(true, to: selected) == selected)
        precondition(readable.selectionUnavailableReason(selectedCount: 4, selected: true) == nil)
        precondition(readable.applyingSelection(false, to: selected) == threeSections)
        precondition(unreadable.applyingSelection(true, to: threeSections) == threeSections)
        precondition(unreadable.selectionUnavailableReason(selectedCount: 0, selected: false) != nil)
        archive.applySummaries(active: [summary], rows: [summary], hasMore: false)
        let initialPublications = publications
        for _ in 0..<100 { archive.applySummaries(active: [summary], rows: [summary], hasMore: false) }
        precondition(publications == initialPublications)
        let finished = try! JSONDecoder().decode(ArchiveSummary.self, from: Data(summaryJSON.replacingOccurrences(of: #""state":"running""#, with: #""state":"completed""#).utf8))
        archive.applySummaries(active: [finished], rows: [finished], hasMore: true)
        precondition(publications == initialPublications + 3 && archive.rows.first?.state == "completed" && archive.hasMore)
        precondition(SurfaceKind.matching(URL(string: "http://127.0.0.1:7860/")!) == .coding)
        precondition(SurfaceKind.matching(URL(string: "http://127.0.0.1:11436/review")!) == .review)
        for address in ["http://127.0.0.1:11434/", "http://127.0.0.1:11436/api/pull", "https://example.com/", "file:///etc/passwd", "http://127.0.0.1.attacker.example:7860/", "http://user@127.0.0.1:7860/"] {
            precondition(SurfaceKind.matching(URL(string: address)!) == nil)
        }
        let raw = #"{"version":1,"id":"42a14658-ee3b-4afc-981a-f218fe04964e","kind":"job_finished","result":"passed","run_id":"10f31378-aa02-4d11-848a-0a2fc1337662","parent_job_id":null,"finished_at":"2026-10-29T00:00:00.123456+00:00"}"#
        let event = try! JSONDecoder().decode(ResultEvent.self, from: Data(raw.utf8))
        precondition(event.valid)
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try! FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("event.json")
        try! Data(raw.utf8).write(to: file)
        precondition(ResultEvent.read(from: file) != nil)
        let link = folder.appendingPathComponent("link.json")
        try! FileManager.default.createSymbolicLink(at: link, withDestinationURL: file)
        precondition(ResultEvent.read(from: link) == nil)
        try! Data(repeating: 32, count: 4097).write(to: file)
        precondition(ResultEvent.read(from: file) == nil)
        precondition(!event.title.contains("42a14658"))
        let invalid = raw.replacingOccurrences(of: "job_finished", with: "shell")
        precondition(!(try! JSONDecoder().decode(ResultEvent.self, from: Data(invalid.utf8))).valid)
        let recordID = UUID()
        let recordFile = folder.appendingPathComponent(recordID.uuidString.lowercased() + ".json")
        let record: [String: Any] = ["version": 1, "id": recordID.uuidString, "task": "Native test", "kind": "job", "started_at": "2026-10-29T00:00:00.123456+00:00", "stage": "finished", "result": "passed", "response": "Actual reply", "diff": "", "test_result": "passed"]
        try! JSONSerialization.data(withJSONObject: record).write(to: recordFile)
        precondition(RunRecord.read(from: recordFile)?.response == "Actual reply")
        let wrongFile = folder.appendingPathComponent(UUID().uuidString + ".json")
        try! FileManager.default.copyItem(at: recordFile, to: wrongFile)
        precondition(RunRecord.read(from: wrongFile) == nil)
        try! FileManager.default.removeItem(at: link)
        try! FileManager.default.createSymbolicLink(at: link, withDestinationURL: recordFile)
        precondition(RunRecord.read(from: link) == nil)
        let typeResult = #"{"status":"failed","tests_run":0,"failures":0,"errors":1,"skipped":0,"exit_code":1,"log":"TS2322","type_check":"failed","compiler":"6.0.3","runtime_tests":"not_run"}"#
        let checked = try! JSONDecoder().decode(CodingTestReport.self, from: Data(typeResult.utf8))
        precondition(checked.type_check == "failed" && checked.runtime_tests == "not_run" && checked.tests_run == 0)
        let legacyResult = #"{"status":"passed","tests_run":1,"failures":0,"errors":0,"skipped":0,"exit_code":0,"log":""}"#
        let legacy = try! JSONDecoder().decode(CodingTestReport.self, from: Data(legacyResult.utf8))
        precondition(legacy.compiler == nil && legacy.type_check == nil)
        precondition(legacy.build_status == nil && legacy.build_artifact_id == nil)
        let buildJSON = #"{"version":1,"id":"42a14658-ee3b-4afc-981a-f218fe04964e","run_id":"10f31378-aa02-4d11-848a-0a2fc1337662","step_id":"3cf5c2ab-31f0-42bb-9f19-0c229197b1ce","compiler":"6.0.3","build_profile":"typescript-esm-build-v1","files":[{"path":"value.mjs","source":"value.mts","sha256":"example","code":"export const value=1;\n"}],"file_hashes":{"value.mts":"example"}}"#
        let build = try! JSONDecoder().decode(BuildArtifact.self, from: Data(buildJSON.utf8))
        precondition(build.version == 1 && build.files.first?.path == "value.mjs" && build.files.first?.source == "value.mts")
        let moduleJSON = #"{"profile":"typescript-node-v10","write_paths":["core.mts"],"test_paths":["core.test.mts"],"max_attempts":3,"build_modules":[{"path":"helper.mts","sha256":"example","bytes":42}]}"#
        let modules = try! JSONDecoder().decode(CodingGrant.self, from: Data(moduleJSON.utf8))
        precondition(modules.build_modules?.first?.path == "helper.mts" && !modules.write_paths.contains("helper.mts"))
        let practiceJSON = #"{"title":"Übung: zwei Module sicher reparieren","steps":["scale soll das Ergebnis von multiply ohne Abzug zurückgeben. Nur scale korrigieren.","score soll bonus zum skalierten Wert addieren. Nur score korrigieren."],"coding":true,"coding_language":"typescript","static_typecheck":true,"build_check":true,"focused_context":true,"write_paths":["scale.mts","score.mts"],"test_paths":["scale.test.mts","score.test.mts"],"dependency_paths":["bonus.mts","math.mts"],"coding_step_tests":[["scale.test.mts"],["scale.test.mts","score.test.mts"]],"budget_seconds":600}"#
        let practice = try! JSONDecoder().decode(PracticeDraft.self, from: Data(practiceJSON.utf8))
        precondition(practice.supported && practice.coding_step_tests.count == 2 && practice.write_paths.count == 2)
        let invalidPracticeJSON = practiceJSON.replacingOccurrences(of: "bonus.mts", with: "unselected.mts")
        let invalidPractice = try! JSONDecoder().decode(PracticeDraft.self, from: Data(invalidPracticeJSON.utf8))
        precondition(!invalidPractice.supported)
        print("Native checks passed: local navigation, spoofed hosts, credentials, event schema, fractional timestamps, bounded reads, symlinks, separate static/runtime reports, build artifacts and distinct readonly module roles and guarded practice draft decoding.")
    }
}
