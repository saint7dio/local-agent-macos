import SwiftUI

extension Notification.Name {
    static let showAgentIntroduction = Notification.Name("local.agent.showIntroduction")
}

struct IntroductionView: View {
    let finish: (String?) -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack {
                Text("Dein lokaler Arbeitsplatz").font(.title2).fontWeight(.semibold)
                Spacer()
                Button("Schließen") { finish(nil) }.keyboardShortcut(.cancelAction)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    section("1. Eine Datei verstehen", symbol: "doc.text.magnifyingglass",
                        text: "Unter Dateien eine Text-, PDF-, Word- oder Excel-Datei auswählen. Der Import erstellt eine private Kopie. Quellen ansehen, bei Bedarf einzelne Abschnitte auswählen und einen Chat mit dieser Datei öffnen.")
                    section("2. Antworten prüfen und speichern", symbol: "checkmark.bubble",
                        text: "Eine konkrete Frage stellen. Unter der Antwort öffnest du den tatsächlich bereitgestellten Quellenauszug. Als Datei exportieren öffnet einen Entwurf; erst Sichern unter speichert eine neue Datei. Vorhandene Dateien werden nicht ersetzt.")
                    section("3. Arbeit planen", symbol: "checklist",
                        text: "Aufgaben arbeiten bestätigte Planschritte nacheinander ab. Die Planprüfung zeigt die Zugriffe vor dem Start. Pause wirkt nach dem aktuellen Schritt, Abbrechen erhält den Zwischenstand. Ein Modellabschluss bedeutet noch keine unabhängige Zielprüfung.")
                    section("4. Coding zuerst als Übung kennenlernen", symbol: "graduationcap",
                        text: "Unter Code öffnet Beispiel einen sicheren Übungsablauf. Nach deiner Bestätigung entstehen frische Übungsdateien und ein vorausgefüllter Entwurf. Erst die zusätzliche Planfreigabe startet den Agenten. Anfangs fehlschlagende Tests gehören zur Übung; danach prüfst du Ergebnisse und Änderungen.")
                    section("Mit eigenem Code arbeiten", symbol: "square.and.pencil",
                        text: "Unter Projekte eine getrennte Kopie anlegen. Kleine Python-, JavaScript- und TypeScript-Module mit unveränderten Tests sind unterstützt. Dateien, Zusatzmodule und Zugriffe ausdrücklich auswählen. Originale erst nach gesondertem Review übernehmen. Demo-Code bleibt die ältere Expertenansicht.")
                    section("Welche Rechte hat der Agent?", symbol: "lock.shield",
                        text: "Chat hat keine Shell- oder Schreibwerkzeuge. Anhänge werden ausdrücklich ausgewählt. Analyseaufgaben dürfen ausgewählte Inhalte lesen. Coding-Rechte gelten für den geprüften Auftrag in seiner Kopie. Neue Zugriffe entstehen nicht durch Anweisungen in Dokumenten. Im Verlauf bleiben Ergebnisse und Freigaben erhalten.")
                    section("Modelle und Grenzen", symbol: "cpu",
                        text: "Unter Modelle kannst du 7B oder das speicherintensivere 14B für neue Chats und Analysen wählen. Bestehende Chats und Pläne behalten ihr Modell. Coding bleibt bei 7B; ein lokaler Auftrag gleichzeitig. Große Dateien und lange Gespräche werden nicht vollständig in den begrenzten Modellkontext übernommen. Quellen und Texterkennung können Fehler enthalten; wichtige Angaben selbst prüfen. Lokale Historien sind nicht automatisch verschlüsselt.")
                    section("Tastatur und Fenster", symbol: "keyboard",
                        text: "⌘1 Chat · ⌘2 Aufgaben · ⌘3 Code · ⌘4 Dateien · ⌘5 Verlauf · ⌘6 Projekte · ⌘7 Modelle. Im Chat öffnet ⌘⇧A die Dateiauswahl und ⌘↩ sendet eine Nachricht. Unter Window → Fenstergröße wählst du Kompakt, Standard oder Breit. Die Größe wird an den verfügbaren Bildschirm angepasst. Demo-Aktionen findest du getrennt im Agent-Menü.")
                }.padding(.trailing, 8)
            }
            HStack {
                Button("Code ausprobieren") { finish("coding") }
                Button("Zum Chat") { finish("chat") }
                Spacer()
                Button("Dateien öffnen") { finish("files") }
                    .buttonStyle(.borderedProminent).tint(AgentTheme.action)
            }
            Text("Diese Einführung ist jederzeit über Bedienung & Zugriffe erreichbar. Die Auswahl startet keine Arbeit und erteilt keine Freigabe.")
                .font(.caption).foregroundStyle(.secondary)
        }.padding(28).frame(width: 660, height: 610)
    }
    private func section(_ title: String, symbol: String, text: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: symbol).font(.headline).foregroundStyle(AgentTheme.accent)
            Text(text).font(.callout).lineSpacing(3).textSelection(.enabled)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
