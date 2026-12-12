import SwiftUI

struct ProjectActivityView: View {
    @ObservedObject var client: ProjectClient
    let project: ProjectRecord
    let connected: Bool
    let startChat: (UUID,String?) -> Void
    let startPlan: (UUID,Bool) -> Void
    let openChat: (UUID) -> Void
    let openRun: (UUID) -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Button("Neuer Projektchat") { startChat(project.id, nil) }
                Button("Analyse planen") { startPlan(project.id, false) }
                Button("Codeauftrag planen") { startPlan(project.id, true) }
                Spacer()
                Button("Aktualisieren") { Task { await client.refreshActivity() } }
            }.disabled(!connected)
            List {
                Text("Die Zuordnung erteilt keine Dateirechte. Unter Dateien kannst du eine Vorschau ausdrücklich in einen neuen Projektchat übernehmen. Pläne benötigen weiterhin eine eigene Freigabe. Chats und Aufträge teilen nicht automatisch ihren gesamten Inhalt.")
                    .font(.caption).foregroundStyle(.secondary)
                    .listRowSeparator(.hidden)
                Section("Projektchats") {
                    ForEach(client.activity?.chats ?? []) { item in
                        Button { openChat(item.id) } label: {
                            VStack(alignment: .leading, spacing: 5) { Text(item.title); Text((item.model_title ?? localModelTitle(item.model))).font(.caption).foregroundStyle(.secondary) }
                        }.buttonStyle(.plain)
                    }
                    if client.activity?.chats.isEmpty != false { Text("Hier erscheinen die Chats dieser Projektkopie.").foregroundStyle(.secondary) }
                }
                Section("Aufträge und Review") {
                    ForEach(client.activity?.runs ?? []) { item in
                        Button { openRun(item.id) } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(item.title)
                                Text((item.coding ? "Code · " : "Analyse · ") + taskStateLabel(item.state)).font(.caption).foregroundStyle(.secondary)
                            }
                        }.buttonStyle(.plain)
                    }
                    if client.activity?.runs.isEmpty != false { Text("Gespeicherte Pläne und Ergebnisse bleiben hier erreichbar. Coding-Diffs öffnest du im jeweiligen Auftrag.").foregroundStyle(.secondary) }
                }
                if client.activity?.has_more == true { Button("Weitere Einträge") { Task { await client.refreshActivity(more: true) } } }
                Text("Archivierte Einträge findest du weiterhin unter Verlauf → Archiv.")
                    .font(.caption).foregroundStyle(.secondary)
                    .listRowSeparator(.hidden)
            }.listStyle(.plain).scrollContentBackground(.hidden)
        }.task(id: project.id) { await client.refreshActivity() }
    }
}
