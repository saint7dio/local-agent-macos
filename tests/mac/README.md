# Bewusste native Bedienprüfung

Diese Werkzeuge sind Entwicklerprüfungen und werden nicht in die App eingebaut. Sie steuern ausschließlich das bereits laufende Bündel `local.agent.desktop`. Bereits vorhandene macOS-Bedienungshilfenfreigabe ist nötig; die Werkzeuge fordern keine neue Berechtigung an. Fehlt sie, wird abgebrochen. Kein installiertes Fremdprogramm, Browserkonto oder Projekt wird bedient.

Vom Repository aus mit den vorhandenen Xcode-Werkzeugen bauen:

```bash
mkdir -p state
xcrun swiftc -module-cache-path "$PWD/state/swift-cache" \
  -framework AppKit -framework ApplicationServices -framework CoreGraphics \
  tests/mac/AcceptanceUI.swift -o state/ui-probe
```

`snapshot` liest nur den eigenen App-Baum ohne Systemmenüleiste. `press-id` bevorzugt die stabilen Archivkennungen; `press-label` erfordert einen eindeutigen sichtbaren Treffer. Nach jeder Aktion den echten Zustand prüfen: Ein macOS-AX-Rückgabewert allein beweist keine durchgeführte Backend-Aktion. Virtualisierte Listen gegebenenfalls manuell scrollen. Zahlenindizes sind ausschließlich für unmittelbar zuvor gelesene Entwicklungsdiagnosen geeignet und dürfen nicht als stabile Workflow-Ziele verwendet werden.

`type-label` sendet Tastatureingaben nur bei eindeutigem Textfeld und tatsächlich im Vordergrund befindlicher Ziel-App. Tab bestätigt ein einzeiliges Feld, kann in einem mehrzeiligen Editor aber ein Tabulatorzeichen einfügen. `controls`, `value` und Rohbilder können private Inhalte enthalten; deshalb nicht ungeprüft in Git oder Veröffentlichungsexporte übernehmen.

Fensterprüfung ausdrücklich starten, nachdem genau ein Hauptfenster der installierten App geöffnet ist:

```bash
LOCAL_AGENT_MAC_UI=1 state/backend-tests/bin/python -m pytest \
  tests/mac/test_window_lifecycle.py -q
```

Der Test blendet das Hauptfenster aus, prüft den weiterlaufenden Prozess und öffnet dieselbe Instanz zweimal. Er schreibt keine Projekte oder Nachrichten und beendet keinen Hintergrunddienst. Ohne das ausdrücklich gesetzte Flag wird er übersprungen. VoiceOver, vollständige Tastaturbedienung, Erscheinungsbild und Mitteilungsinteraktion bleiben separate praktische Prüfungen.

## Getrennte synthetische Absatz-/Abschlussprüfung

`bash tests/mac/build_streaming_fixture.sh` baut ausschließlich die Test-App. Mit `LOCAL_AGENT_BENCH_SCENARIO=paragraph-completion` erhält sie einen langen Einzelabsatz und wechselt am Ende tatsächlich zur fertigen Produktionsdarstellung. `LOCAL_AGENT_BENCH_RESULT` muss ein neuer, noch nicht belegter absoluter Dateipfad sein. Die JSON-Datei enthält Texttreue, den angewendeten Abschlusszustand und Main-Actor-Abstände von 20 angeforderten 100-ms-Pausen; letztere sind keine Framezeiten. Kein Modell, Backend oder Nutzerprojekt wird geöffnet. Ohne Szenariovariable läuft die bisherige `lines`-Szene. Beide Szenen verlangen 50 ms je Fragment, garantieren aber keinen exakten Takt.

Der Test verwendet inzwischen einen expliziten AppKit-Fensterhost mit SwiftUI-`NSHostingView`, um Starts ohne erzeugtes Prüffenster zu verhindern. Die Produkt-App selbst verwendet weiterhin ihre bisherige Fensterarchitektur. Daher werden frühere Hitch-Aufnahmen nicht ohne neuen Vergleich als Messung dieser Hostvariante ausgegeben. Die gehostete Szene wurde zusätzlich per gezielter Fensteraufnahme visuell geprüft; ihr AX-Wurzelknoten stellte keine Nachrichtenelemente bereit. Sie ersetzt keine Accessibility-Abnahme der Produkt-App.

## Eindeutige Prozess- und Phasenprüfung

Die Szene schreibt optional `LOCAL_AGENT_BENCH_READY` einmalig mit ihrem PID und wartet optional auf die Datei `LOCAL_AGENT_BENCH_WAIT_FILE`. Ergebnisdateien enthalten PID, UTC-Start/Ende der Lastphase, 600 Aktivitäts- und Sichtbarkeitskontrollen. `LOCAL_AGENT_BENCH_QUIT=1` beendet die reine Test-App zwei Sekunden nach dem Ergebnis sauber, um erzwungene Profiling-Enden und Wiederherstellungsdialoge zu vermeiden. Testfenster werden nicht wiederhergestellt. Produktfenster sind davon unberührt. Neue absolute Dateipfade verwenden; Ergebnisdateien werden nicht überschrieben. Keine zusätzliche gleichnamige Instanz während einer Aufnahme starten.

`summarize_app_updates.py` wertet einen exportierten `hitches-updates`-XML-Abschnitt aus, z.B. `python3 tests/mac/summarize_app_updates.py export.xml --pid 123 --start-ms 5000 --end-ms 40000`. Zuvor mit xctrace genau diese Tabelle exportieren. Die Ausgabe zählt nur die CPU-App-Updatephase, ausdrücklich keine FPS. Vier isolierte Tests: `state/backend-tests/bin/python -m pytest tests/mac/test_app_update_summary.py -q`. Andere Xcode-Schemata dürfen nicht stillschweigend gleichgesetzt werden.

Wenn der Mac gesperrt ist oder null sichtbare Kontrollpunkte liefert, besteht keine sichtbare Leistungsabnahme. Ein Null-Hitch-Ergebnis ohne zugeordnete App-Updates ist kein Erfolg. Siehe [Grenzen der Vorschau](../../RELEASE-NOTES.md).

## Gemeinsamer Vergleich mit einmaligem Startknopf

Die Test-App kann alle drei Renderer nacheinander im selben Prozess prüfen. Der Build setzt ausschließlich für die Prüfbinary `STREAMING_BENCHMARK`; die installierte Produkt-App erhält keine Rendererwahl oder Aufzeichnungsfunktion. `BenchmarkRenderers.swift` enthält die Referenzdarstellung.

Für die lokale Startknopf-Steuerung werden eindeutige Dateien unter `state/<prefix>` verwendet: `.ready` und `.start` enthalten denselben Test-PID, `.go` wird erst nach bestätigtem Recorderstart geschrieben. `watch_foreground_comparison.py --prefix <prefix>` wartet maximal 20 Minuten auf den nativen Knopf, prüft den ausführbaren Pfad und startet ausschließlich `xcrun xctrace` mit getrennten Argumenten. Er verändert keinen Produktcode. Die Szene erhält `LOCAL_AGENT_BENCH_COMPARE=1`, `LOCAL_AGENT_BENCH_START_FILE`, `LOCAL_AGENT_BENCH_READY`, `LOCAL_AGENT_BENCH_WAIT_FILE`, `LOCAL_AGENT_BENCH_STOP_FILE`, `LOCAL_AGENT_BENCH_RESULT` und optional `LOCAL_AGENT_BENCH_QUIT=1` mit den jeweils passenden Präfixdateien.

Ein Vergleich enthält je 600 Fragmente und 30 Scrollanforderungen für SwiftUI-Referenz, einzelne native Textfläche und begrenzte native Textflächen. Der Parse-Cache wird vorher gleichmäßig aufgewärmt. Ein gültiger Abschnitt benötigt 600 aktive und 600 sichtbare Kontrollpunkte. Fokusverlust verwirft den Abschnitt; pro Renderer gibt es höchstens drei Versuche. Warm-up und Statuswechsel liegen außerhalb der separat markierten Messphasen. Vergleiche dauern etwa zwei Minuten ohne Fokusverlust. Die Reihenfolge ist fest, nicht randomisiert; aus einer Einzelmessung folgt keine statistische Garantie.

Wichtig für die Bedienung: Am Mac **im Testfenster** auf „Vergleich starten“ klicken, dort bleiben und erst nach dem automatischen Schließen zum Chat zurückkehren. Eine Antwort „Fenster aktiv“ im Chat würde den Fokus erneut wechseln. Die Quelldaten und alten Fehlversuche bleiben erhalten; ein vollständig kontrollierter Ablauf ist noch keine bestandene FPS-Abnahme. Der Helfer schreibt `-watcher.json`; nur `complete: true` mit drei gültigen Abschnitten erlaubt die anschließende Auswertung. Keine bestehenden Ergebnisdateien überschreiben.

Für einen **funktionalen** Auswahl-/Langtexttest kann außerhalb des Vergleichs `LOCAL_AGENT_BENCH_NO_SCROLL=1` mit `paragraph-completion` verwendet werden. Dabei gibt es nur eine initiale Scrollanforderung; diese Daten dürfen nicht mit dem 30-Sprung-Leistungsablauf verglichen werden. Der Dreifachvergleich verweigert diese Konfiguration.
