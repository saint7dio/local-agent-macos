import SwiftUI

struct HistoryView: View {
    @ObservedObject var model: AppModel
    static let focusSearch = Notification.Name("LocalAgent.focusHistorySearch")
    @FocusState private var searchFocused: Bool
    @State private var search = ""
    var body: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 12) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 16) { filters; Spacer(minLength: 8); searchField }
                    VStack(alignment: .leading, spacing: 12) { filters; searchField }
                }
                Label(model.archive.archived ? "Archiv · Einträge bleiben gespeichert und lassen sich wiederherstellen." : "Aktueller Verlauf · abgeschlossene Einträge kannst du archivieren.", systemImage: model.archive.archived ? "archivebox" : "clock")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    Text(model.archive.archived ? "Archivierte Einträge" : "Aktueller Verlauf").font(.headline)
                    Spacer()
                    Text("\(model.archive.rows.count) geladen").font(.caption).foregroundStyle(.secondary).monospacedDigit()
                }
                Text(model.archive.kind == "run" ? "Läufe sind einzelne Aufgaben und Chat-Antworten. Unter Gespräche findest du den zusammenhängenden Verlauf." : "Chats und Aufgabengespräche zusammen ansehen. Archivieren eines Gesprächs betrifft auch seine zugehörigen Läufe.")
                    .font(.caption).foregroundStyle(.secondary)
            }.padding(.horizontal, 32).padding(.bottom, 16)
            if let message = model.archive.message {
                HStack {
                    Label(message, systemImage: "exclamationmark.circle").font(.caption)
                    Spacer()
                    Button("Erneut verbinden") { Task { await model.archive.start() } }
                }.padding(16).foregroundStyle(.secondary)
            }
            List {
                if model.archive.rows.isEmpty {
                    VStack(spacing: 14) {
                        Image(systemName: model.archive.archived ? "archivebox" : "clock").font(.largeTitle).foregroundStyle(AgentTheme.accent)
                        Text(search.isEmpty ? (model.archive.archived ? "Dein Archiv ist leer" : "Noch keine Einträge") : "Keine passenden Einträge")
                            .font(.title2)
                        Text(model.archive.archived ? "Archivierte Chats und Aufgaben bleiben hier erhalten." : "Abgeschlossene Einträge lassen sich über ihr Menü archivieren.")
                            .foregroundStyle(.secondary).multilineTextAlignment(.center)
                        if !search.isEmpty { Button("Suche löschen") { search = "" } }
                        else if model.archive.archived { Button("Zum aktuellen Verlauf") { model.archive.archived = false } }
                        else { Button("Neue Aufgabe") { model.tasks.newPlan(); model.page = .tasks } }
                    }.frame(maxWidth: .infinity).padding(.vertical, 60).listRowSeparator(.hidden)
                }
                ForEach(model.archive.rows) { row in
                    HStack(spacing: 14) {
                        Button { model.selectRow(row) } label: {
                            HStack(spacing: 16) {
                                Image(systemName: row.entrySymbol)
                                    .foregroundStyle(AgentTheme.accent)
                                VStack(alignment: .leading, spacing: 7) {
                                    Text(row.title).font(.system(size: 15, weight: .medium)).lineLimit(2)
                                    Text(row.outcome).font(.system(size: 12)).foregroundStyle(.secondary)
                                    HStack(spacing: 8) {
                                        Text(row.entryLabel)
                                        if row.date != .distantPast { Text(row.date, format: .dateTime.day().month().year().hour().minute()) }
                                        else { Text("Datum unbekannt") }
                                    }.font(.system(size: 11)).foregroundStyle(.secondary)
                                    if row.kind == "run" && row.conversation_is_archived && !row.is_archived {
                                        Label("Über den Chat archiviert", systemImage: "archivebox").font(.caption).foregroundStyle(.secondary)
                                    } else if !model.archive.archived && !row.can_archive {
                                        Label("Archivieren nach Abschluss möglich", systemImage: "lock").font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                                Spacer()
                                Image(systemName: "chevron.right").foregroundStyle(.secondary)
                            }.contentShape(Rectangle())
                        }.buttonStyle(.plain).accessibilityLabel("Öffnen: \(row.title)")
                            .accessibilityValue(row.entryLabel + ", " + row.outcome)
                            .help(row.title)
                            .accessibilityIdentifier("history.open." + row.id.uuidString)
                        Menu {
                            if model.archive.archived {
                                Button("Wiederherstellen", systemImage: "arrow.uturn.backward") { model.archiveAction(row, restore: true) }
                                    .accessibilityIdentifier("history.restore." + row.id.uuidString)
                            } else {
                                Button("Archivieren", systemImage: "archivebox") { model.archiveAction(row, restore: false) }
                                    .accessibilityIdentifier("history.archive." + row.id.uuidString)
                                    .disabled(!row.can_archive)
                            }
                        } label: { Image(systemName: "ellipsis").frame(width: 30, height: 30) }
                        .menuStyle(.borderlessButton).fixedSize().help("Aktionen für \(row.title)")
                            .accessibilityLabel("Aktionen: \(row.title)")
                            .accessibilityIdentifier("history.actions." + row.id.uuidString)
                            .disabled(model.archive.working || !model.archive.connected)
                    }.padding(14).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    .listRowSeparator(.hidden).listRowBackground(Color.clear)
                    .contextMenu {
                        if model.archive.archived {
                            Button("Wiederherstellen", systemImage: "arrow.uturn.backward") { model.archiveAction(row, restore: true) }
                        } else {
                            Button("Archivieren", systemImage: "archivebox") { model.archiveAction(row, restore: false) }
                                .disabled(!row.can_archive)
                        }
                    }
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                        if model.archive.archived {
                            Button("Wiederherstellen") { model.archiveAction(row, restore: true) }.tint(AgentTheme.accent)
                        } else if row.can_archive {
                            Button("Archivieren") { model.archiveAction(row, restore: false) }.tint(AgentTheme.accent)
                        }
                    }.disabled(model.archive.working || !model.archive.connected)
                }
                if model.archive.hasMore && model.archive.rows.count < 200 {
                    Button("Weitere Einträge laden") { Task { await model.archive.more() } }.frame(maxWidth: .infinity)
                }
                Button("Technische Protokolle öffnen") { model.showExpert(.review) }
                    .frame(maxWidth: .infinity).listRowSeparator(.hidden)
            }.listStyle(.plain).scrollContentBackground(.hidden).padding(.horizontal, 20)
        }
        .focusSection()
        .onReceive(NotificationCenter.default.publisher(for: Self.focusSearch)) { _ in
            searchFocused = true
        }
        .task { await model.archive.refresh(reset: true) }
        .onChange(of: model.archive.archived) { _, _ in Task { await model.archive.refresh(reset: true) } }
        .onChange(of: model.archive.kind) { _, _ in Task { await model.archive.refresh(reset: true) } }
        .task(id: search) {
            do { try await Task.sleep(for: .milliseconds(250)) } catch { return }
            model.archive.query = String(search.prefix(256))
            await model.archive.refresh(reset: true)
        }
    }
    private var filters: some View {
        HStack(alignment: .top, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Bereich").font(.caption).foregroundStyle(.secondary)
                Picker("Bereich", selection: Binding(get: { model.archive.archived }, set: { model.archive.archived = $0 })) {
                    Text("Aktuell").tag(false); Text("Archiv").tag(true)
                }.pickerStyle(.segmented).labelsHidden().frame(width: 180)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text("Eintragsart").font(.caption).foregroundStyle(.secondary)
                Picker("Einträge", selection: Binding(get: { model.archive.kind }, set: { model.archive.kind = $0 })) {
                    Text("Läufe").tag("run"); Text("Gespräche").tag("conversation")
                }.pickerStyle(.segmented).labelsHidden().frame(width: 190)
            }
        }.fixedSize(horizontal: true, vertical: false)
    }
    private var searchField: some View {
        HStack {
            TextField(model.archive.archived ? "Archiv durchsuchen" : "Verlauf durchsuchen", text: $search).textFieldStyle(.roundedBorder)
                .focused($searchFocused)
                .accessibilityLabel(model.archive.archived ? "Archiv durchsuchen" : "Verlauf durchsuchen")
                .help("Suche fokussieren (⌘F)")
            if !search.isEmpty { Button("Suche löschen", systemImage: "xmark.circle") { search = "" }.labelStyle(.iconOnly).help("Verlaufssuche löschen") }
        }.frame(minWidth: 140, maxWidth: 300)
    }
}
