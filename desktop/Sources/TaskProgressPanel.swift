import SwiftUI

private func recordedTime(_ raw: String) -> String {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let date = formatter.date(from: raw) ?? ISO8601DateFormatter().date(from: raw)
    return date?.formatted(date: .omitted, time: .standard) ?? "Zeitpunkt nicht lesbar"
}
private func actionState(_ state: String) -> String {
    switch state {
    case "started": return "Läuft"
    case "completed": return "Beendet"
    case "failed": return "Fehlgeschlagen"
    case "cancelled": return "Abgebrochen"
    case "interrupted": return "Unterbrochen"
    case "budget_exceeded": return "Limit erreicht"
    default: return "Status prüfen"
    }
}
struct TaskProgressPanel: View {
    let progress: TaskProgress
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(progress.headline, systemImage: progress.waiting_for_execution ? "clock" : "list.bullet.rectangle")
                .font(.headline).accessibilityAddTraits(.isHeader)
            Text(progress.detail).font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            ProgressView(value: Double(progress.completed_steps), total: Double(max(1,progress.total_steps))) {
                HStack {
                    Text("Planschritte")
                    Spacer()
                    Text("\(progress.completed_steps) von \(progress.total_steps) abgeschlossen").monospacedDigit()
                }.font(.caption).foregroundStyle(.secondary)
            }.tint(AgentTheme.accent)
                .accessibilityLabel("Abgeschlossene Schritte")
                .accessibilityValue("\(progress.completed_steps) von \(progress.total_steps)")
            if let index = progress.current_step, index >= 0 && index < progress.total_steps {
                Text("Zuletzt bearbeiteter Schritt: \(index + 1)").font(.caption).foregroundStyle(.secondary)
            }
            if let action = progress.current_action {
                HStack(alignment: .top) {
                    ProgressView().controlSize(.small)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(action.label)
                        if let path = action.path { Text(path).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }
                        Text("Beginn: " + recordedTime(action.created_at)).foregroundStyle(.secondary)
                    }.font(.caption)
                }
            }
            if !progress.checkpoints.isEmpty || !progress.actions.isEmpty { Divider() }
            if !progress.checkpoints.isEmpty {
                DisclosureGroup("Gespeicherte Zwischenstände · \(progress.checkpoints.count)") {
                    Text("Zeitpunkte gespeicherter Antworten, Berichte und Zustände. Keine vollständigen Dateisystem-Sicherungen und keine automatische Wiederherstellung.").font(.caption).foregroundStyle(.secondary)
                    ForEach(progress.checkpoints.reversed()) { checkpoint in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(checkpoint.label).fontWeight(.medium)
                            Text(recordedTime(checkpoint.created_at) + " · \(checkpoint.completed_steps) Schritte · \(checkpoint.tool_count) Aktionen")
                            Text("Teststand damals: " + codingTestLabel(checkpoint.tests)).foregroundStyle(.secondary)
                        }.font(.caption).padding(.vertical, 6)
                    }
                }.font(.callout)
            }
            if !progress.actions.isEmpty {
                DisclosureGroup(progress.has_more_actions ? "Letzte 20 Werkzeugaktionen" : "Werkzeugaktionen · \(progress.actions.count)") {
                    ForEach(progress.actions) { action in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(action.label + " · " + actionState(action.state)).fontWeight(.medium)
                            if let path = action.path { Text(path).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }
                            Text(recordedTime(action.created_at)).foregroundStyle(.secondary)
                        }.font(.caption).padding(.vertical, 6)
                    }
                }.font(.callout)
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(AgentTheme.line, lineWidth: 1))
    }
}

/// Recorded usage only; no timer or estimated completion is fabricated by the UI.
struct RunBudgetSummary: View {
    let usedSeconds: Double
    let totalSeconds: Int
    let usedActions: Int
    let totalActions: Int
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) { values }
            VStack(alignment: .leading, spacing: 8) { values }
        }.font(.caption).foregroundStyle(.secondary).monospacedDigit()
    }
    @ViewBuilder private var values: some View {
        Label("\(Int(usedSeconds)) / \(totalSeconds) Sek. genutzt", systemImage: "timer")
        Label("\(usedActions) / \(totalActions) Aktionen", systemImage: "wrench.and.screwdriver")
    }
}
