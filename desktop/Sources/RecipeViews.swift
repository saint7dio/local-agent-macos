import SwiftUI

func recipeContextLabel(_ context: String) -> String {
    switch context {
    case "project": return "Projektkopie und ausdrücklich ausgewählte Dateien/Tests"
    case "documents": return "Ausdrücklich ausgewählte Bibliotheksdokumente"
    default: return "Kein Kontext vorgeschrieben"
    }
}
struct RecipeLibraryView: View {
    @ObservedObject var client: TaskClient
    let use: (TaskRecipe) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var archived = false
    @State private var query = ""
    @State private var pending: TaskRecipe?
    @State private var archiveTarget: TaskRecipe?
    private var items: [TaskRecipe] { client.recipes.filter { $0.coding == client.draftCoding && $0.is_archived == archived && (query.isEmpty || $0.name.localizedCaseInsensitiveContains(query)) } }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack { Text("Deine Aufgabenrezepte").font(.title2).fontWeight(.semibold); Spacer(); Button("Schließen") { dismiss() }.keyboardShortcut(.cancelAction) }
            Text("Ein Rezept füllt nur den Entwurf. Dateien, Modelle, Budgets und Freigaben werden vor jedem Auftrag geprüft.").font(.callout).foregroundStyle(.secondary)
            HStack { TextField("Rezepte suchen", text: $query).textFieldStyle(.roundedBorder); Toggle("Archiv", isOn: $archived).toggleStyle(.checkbox) }
            if let error = client.error { Text(error).font(.caption).foregroundStyle(.orange) }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    ForEach(items) { recipe in
                        VStack(alignment: .leading, spacing: 10) {
                            Text(recipe.name).font(.headline)
                            Text((recipe.builtin ? "Mitgeliefert" : "Eigenes Rezept") + " · Revision \(recipe.revision) · " + (recipe.coding ? "Python-Coding" : "Analyse")).font(.caption).foregroundStyle(.secondary)
                            Text(recipeContextLabel(recipe.context)).font(.caption).foregroundStyle(.secondary)
                            ForEach(Array(recipe.steps.enumerated()), id: \.offset) { index,step in Text("\(index + 1). " + step).font(.callout) }
                            HStack {
                                if !recipe.is_archived { Button("In Entwurf laden") { pending = recipe } }
                                if !recipe.builtin {
                                    if recipe.is_archived { Button("Wiederherstellen") { Task { await client.archiveRecipe(recipe) } } }
                                    else { Button("Archivieren …") { archiveTarget = recipe } }
                                }
                            }.disabled(client.working)
                        }.padding(16).frame(maxWidth: .infinity, alignment: .leading).background(AgentTheme.panel, in: RoundedRectangle(cornerRadius: 12))
                    }
                    if items.isEmpty { Text("Keine passenden Rezepte. Eigene Vorlagen kannst du aus einem Aufgabenentwurf speichern.").foregroundStyle(.secondary) }
                }
            }
            Text("Bis zu 50 eigene Rezepte einschließlich Archiv. Zum Bearbeiten laden, Text anpassen und beim Speichern ausdrücklich aktualisieren. Bereits erstellte Aufträge bleiben unverändert.").font(.caption).foregroundStyle(.secondary)
        }.padding(26).frame(width: 720, height: 610)
        .task { await client.refreshRecipes() }
        .confirmationDialog("Rezept in den Entwurf laden?", isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } }), titleVisibility: .visible) {
            Button("Entwurf ersetzen und Dateiauswahl zurücksetzen") { if let pending { use(pending) }; pending = nil; dismiss() }
            Button("Abbrechen", role: .cancel) { pending = nil }
        } message: { Text("Der aktuelle Titel und die Schritte werden ersetzt. Dateien, Tests, neue Ziele und Bibliotheksanhänge werden abgewählt; das Budget wird auf 10 Minuten gesetzt. Es wird nichts gestartet.") }
        .confirmationDialog("Eigenes Rezept archivieren?", isPresented: Binding(get: { archiveTarget != nil }, set: { if !$0 { archiveTarget = nil } }), titleVisibility: .visible) {
            Button("Archivieren") { if let recipe = archiveTarget { Task { await client.archiveRecipe(recipe) } }; archiveTarget = nil }
            Button("Abbrechen", role: .cancel) { archiveTarget = nil }
        } message: { Text("Die Vorlage kann wiederhergestellt werden. Bestehende Pläne und Ergebnisse bleiben unverändert.") }
    }
}
struct RecipeSaveView: View {
    @ObservedObject var client: TaskClient
    let title: String; let steps: String; let coding: Bool; let initialContext: String; let loaded: TaskRecipe?
    let saved: (TaskRecipe) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var context = "none"
    @State private var update = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Aufgabenrezept speichern").font(.title2).fontWeight(.semibold)
            TextField("Rezeptname", text: $name).textFieldStyle(.roundedBorder)
            if let loaded, !loaded.builtin { Toggle("Geladenes eigenes Rezept aktualisieren · Revision \(loaded.revision)", isOn: $update).toggleStyle(.checkbox) }
            Picker("Benötigter Kontext", selection: $context) {
                if !coding { Text("Kein Kontext vorgeschrieben").tag("none"); Text("Bibliotheksdokumente").tag("documents") }
                Text("Projektkopie und Dateien/Tests").tag("project")
            }.disabled(coding)
            ScrollView { VStack(alignment: .leading, spacing: 12) { Text(title).font(.headline); Text(steps).font(.callout).textSelection(.enabled) } }.frame(maxHeight: 210)
            Text("Gespeichert werden nur Name, Titel, Schritte, Aufgabenart und Kontextbedarf. Keine strukturierten Dateipfade, Zugriffsrechte, Modelle, Zugangsdaten oder Langlaufbudgets. Selbst eingegebene Texte werden unverändert gespeichert; keine Secrets eintragen.").font(.caption).foregroundStyle(.secondary)
            if let error = client.error { Text(error).font(.caption).foregroundStyle(.orange) }
            HStack {
                Button("Abbrechen") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(update ? "Rezept aktualisieren" : "Eigenes Rezept speichern") {
                    Task {
                        if let recipe = await client.saveRecipe(name: name, title: title, steps: steps, coding: coding, context: context, updating: update ? loaded : nil) { saved(recipe); dismiss() }
                    }
                }.buttonStyle(.borderedProminent).tint(AgentTheme.action).disabled(client.working || name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }.padding(26).frame(width: 620).disabled(client.working)
        .onAppear { name = loaded?.name ?? title; context = coding ? "project" : initialContext }
    }
}
