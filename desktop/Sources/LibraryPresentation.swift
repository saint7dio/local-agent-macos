import SwiftUI

extension DocumentSection {
    func selectionUnavailableReason(selectedCount: Int, selected: Bool) -> String? {
        if method == "unreadable" { return "Nicht lesbar · dieser Abschnitt kann nicht ausgewählt werden." }
        if selectedCount >= 4 && !selected { return "Höchstens vier Abschnitte. Entferne zuerst eine Auswahl." }
        return nil
    }
    func applyingSelection(_ selected: Bool, to current: Set<String>) -> Set<String> {
        var result = current
        if !selected { result.remove(id) }
        else if selectionUnavailableReason(selectedCount: current.count, selected: current.contains(id)) == nil { result.insert(id) }
        return result
    }
}

extension ArchiveSummary {
    var entryLabel: String {
        if kind == "conversation" { return mode == "chat" ? "Chat" : mode == "task" ? "Aufgabengespräch" : "Gespräch" }
        if mode == "chat" { return "Chat-Antwort" }
        return mode == "task" ? "Aufgabe" : "Lauf"
    }
    var entrySymbol: String {
        if kind == "conversation" { return "bubble.left.and.bubble.right" }
        if mode == "chat" && ["completed", "idle"].contains(state) { return "bubble.left" }
        return RunStatePresentation(state).symbol
    }
}

struct LibraryItemLabel: View {
    let title: String
    let detail: String
    let symbol: String
    let selected: Bool
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol).foregroundStyle(selected ? AgentTheme.accent : Color.secondary)
                .frame(width: 16).padding(.top, 2).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(.system(size: 13, weight: .medium)).lineLimit(2)
                Text(detail).font(.caption).foregroundStyle(.secondary)
            }
        }.padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? AgentTheme.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
    }
}
