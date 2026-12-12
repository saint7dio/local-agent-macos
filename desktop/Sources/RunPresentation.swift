import SwiftUI

enum RunTone: Equatable { case neutral, accent, caution
    var color: Color {
        switch self { case .neutral: .secondary; case .accent: AgentTheme.accent; case .caution: .orange }
    }
}

struct RunStatePresentation {
    let label: String
    let symbol: String
    let tone: RunTone
    init(_ state: String) {
        let symbol: String
        let tone: RunTone
        switch state {
        case "pending": symbol = "circle"; tone = .neutral
        case "awaiting_approval": symbol = "hand.raised"; tone = .accent
        case "queued": symbol = "tray"; tone = .neutral
        case "running": symbol = "arrow.triangle.2.circlepath"; tone = .accent
        case "pausing", "paused": symbol = "pause.circle"; tone = .neutral
        case "cancelling", "cancelled": symbol = "stop.circle"; tone = .neutral
        case "completed": symbol = "checklist"; tone = .neutral
        case "failed": symbol = "exclamationmark.triangle"; tone = .caution
        case "budget_exceeded": symbol = "hourglass"; tone = .caution
        case "interrupted": symbol = "bolt.slash"; tone = .caution
        default:
            self.label = "Status unbekannt"; self.symbol = "questionmark.circle"; self.tone = .caution
            return
        }
        self.label = taskStateLabel(state); self.symbol = symbol; self.tone = tone
    }
}

struct RunStatusLabel: View {
    let state: String
    var body: some View {
        let status = RunStatePresentation(state)
        Label(status.label, systemImage: status.symbol).foregroundStyle(status.tone.color)
    }
}

struct RunOutcomeSummary: View {
    let state: String
    let tests: String
    let coding: Bool
    var hasTestHistory = false

    static func testLabel(_ tests: String, coding: Bool, hasTestHistory: Bool) -> String {
        guard coding else { return "Nicht vorgesehen" }
        if tests == "not_run", hasTestHistory { return "Aktueller Dateistand noch nicht geprüft" }
        return codingTestLabel(tests)
    }
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .top, spacing: 12) { metrics }.fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 12) { metrics }.fixedSize(horizontal: false, vertical: true)
        }
    }
    @ViewBuilder private var metrics: some View {
        metric("Ausführung", value: RunStatePresentation(state).label,
               symbol: RunStatePresentation(state).symbol, tone: RunStatePresentation(state).tone)
        metric("Tests", value: Self.testLabel(tests, coding: coding, hasTestHistory: hasTestHistory),
               symbol: coding && tests == "passed" ? "checkmark.seal" : "testtube.2",
               tone: coding && ["failed", "error"].contains(tests) ? .caution : .neutral)
        metric("Auftragsziel", value: "Nicht unabhängig geprüft", symbol: "eye", tone: .neutral)
    }
    private func metric(_ title: String, value: String, symbol: String, tone: RunTone) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Label(value, systemImage: symbol).font(.system(size: 12, weight: .medium))
                .foregroundStyle(tone.color).fixedSize(horizontal: false, vertical: true)
        }.padding(12).frame(minWidth: 140, maxWidth: .infinity, minHeight: 76, maxHeight: .infinity, alignment: .topLeading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: AgentTheme.controlRadius))
            .accessibilityElement(children: .combine)
    }
}

enum DiffLineRole: Equatable { case context, header, hunk, addition, deletion }
struct ReviewDiffLine: Equatable {
    let raw: String
    let role: DiffLineRole
}
enum ReviewDiff {
    /// Preserve literal data and line endings; only unified diff markers affect color.
    static func lines(_ text: String) -> [ReviewDiffLine] {
        var result: [ReviewDiffLine] = []
        var cursor = text.startIndex
        while cursor < text.endIndex {
            let end = text[cursor...].firstIndex(where: { $0.isNewline })
            let next = end.map { text.index(after: $0) } ?? text.endIndex
            let raw = String(text[cursor..<next])
            let role: DiffLineRole
            if raw.hasPrefix("--- ") || raw.hasPrefix("+++ ") { role = .header }
            else if raw.hasPrefix("@@") { role = .hunk }
            else if raw.hasPrefix("+") { role = .addition }
            else if raw.hasPrefix("-") { role = .deletion }
            else { role = .context }
            result.append(ReviewDiffLine(raw: raw, role: role)); cursor = next
        }
        return result
    }
    static func attributed(_ text: String) -> AttributedString {
        var result = AttributedString()
        for line in lines(text) {
            var part = AttributedString(line.raw)
            switch line.role {
            case .header: part.foregroundColor = .white
            case .hunk: part.foregroundColor = AgentTheme.accent
            case .addition: part.foregroundColor = Color(red: 0.58, green: 0.88, blue: 0.69)
            case .deletion: part.foregroundColor = Color(red: 1, green: 0.67, blue: 0.67)
            case .context: part.foregroundColor = Color(white: 0.86)
            }
            result += part
        }
        return result
    }
}

struct ReviewDiffView: View, Equatable {
    let text: String
    var body: some View {
        ScrollView([.horizontal, .vertical]) {
            Text(ReviewDiff.attributed(text)).font(.system(size: 12, design: .monospaced))
                .textSelection(.enabled).fixedSize(horizontal: true, vertical: false).padding(14)
        }.frame(minHeight: 90, maxHeight: 280)
            .background(AgentTheme.background, in: RoundedRectangle(cornerRadius: 10))
    }
}
