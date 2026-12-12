# Local Agent

**Lokale KI für den Mac. Du entscheidest, welche Änderungen ins Projekt kommen.**

Local Agent verbindet Chat, Dokumentanalyse und kleine Coding-Aufträge in einer nativen macOS-App. Vor jedem Coding-Auftrag siehst du die Dateien, erlaubten Änderungen und Tests. Der Agent arbeitet in einer Projektkopie. Im Review übernimmst du ausgewählte Änderungen ins Original.

[Quellcode-Vorschau 1.0.0-rc.1](https://github.com/saint7dio/local-agent-macos/releases/tag/v1.0.0-rc.1) · [Einrichtung](#einrichtung-aus-dem-quellcode) · [Grenzen](#umfang-und-grenzen) · [Apache 2.0](LICENSE)

[![Neuer lokaler Chat mit Dateiauswahl, Modellanzeige und Zugriffsinformationen](docs/images/chat.png)](docs/images/chat.png)

> **Für Apple Silicon.** Die Vorschau enthält den Quellcode zum Selbstbauen. Laufzeiten und Modelle installierst du separat. Der Chat zeigt hier die optionale 14B-Auswahl. Die Coding-Übung verwendet Qwen2.5-Coder 7B.

## Schnell ausprobieren

### Zwei Fehler, zwei Dateien, eine Entscheidung pro Änderung

Öffne nach der Einrichtung von Node und TypeScript **Code → Beispiel …**. Die Übung enthält zwei absichtliche Rechenfehler. Prüfe die Schreibziele und gib den Plan frei.

| 01 · Testergebnis lesen | 02 · Änderung prüfen |
| --- | --- |
| [![Beide Schritte sind abgeschlossen. Die Tests bestehen, das Auftragsziel bleibt offen.](docs/images/tests.png)](docs/images/tests.png) | [![Vergleich von scale.mts in Original und Projektkopie vor der Übernahme](docs/images/review.png)](docs/images/review.png) |
| Typprüfung, Build und Laufzeittests haben eigene Ergebnisse. Ob die Lösung deine Aufgabe erfüllt, beurteilst du selbst. | Öffne **Änderungen prüfen**. Vergleiche die Zeilen und bestätige für jede Datei, was du übernehmen möchtest. |

Über **Verlauf** kannst du abgeschlossene oder abgebrochene Aufträge archivieren und später wiederherstellen. Ein Klick auf eine Aufnahme öffnet sie in voller Größe.

### Ein Dokument ohne Coding ausprobieren

Importiere die [Beispiel-PDF](tests/fixtures/documents/Quellenbeispiel.pdf) unter **Dateien**. Frage im Chat nach der Kennzahl auf Seite zwei und vergleiche die Antwort mit der Quellenvorschau. Speichere das Ergebnis unter einem neuen Namen.

## Einrichtung aus dem Quellcode

Voraussetzungen sind Apple Silicon, ein macOS mit funktionierendem `sandbox-exec`, Swift 6 mit macOS-SDK, Xcode Command Line Tools, natives Python 3.12 und freier Speicher für lokale Modelle. Der Build zielt auf macOS 14 oder neuer. Die vollständige Live-Übung wurde auf einem M5 mit macOS 27.2 geprüft. Für JavaScript und TypeScript prüft die App zusätzlich eine root-eigene, nicht allgemein beschreibbare Node-24.15.0-Binärdatei unter `/usr/local/bin/node`.

Die folgenden Schritte im entpackten Quellordner ausführen. `demo/` wird bei der erstmaligen Einrichtung aus dem Beispiel angelegt.

```sh
umask 077
mkdir -p runtime models logs state/tmp state/ollama state/agent-home/tiktoken
test -d demo || cp -R examples/aider-demo demo
git -C demo init
git -C demo -c user.name='Local Agent Example' -c user.email=example@localhost add names.py test_names.py
git -C demo -c user.name='Local Agent Example' -c user.email=example@localhost commit -m 'Add example files'
python3.12 -m venv runtime/aider
runtime/aider/bin/python -m pip --isolated install --no-deps --require-hashes -r requirements-aider-macos-arm64.lock
runtime/aider/bin/python -m pip check
TIKTOKEN_CACHE_DIR="$PWD/state/agent-home/tiktoken" runtime/aider/bin/python -c 'import tiktoken; tiktoken.get_encoding("cl100k_base")'
```

Die Paketliste fixiert Aider 0.86.0 und seine Abhängigkeiten für Python 3.12 auf Apple Silicon. `pyperclip` 1.9.0 wird aus einem geprüften Quellarchiv lokal gebaut. `pip` richtet die dafür benötigten Bauwerkzeuge in einer temporären Umgebung ein.

Die [offizielle Ollama-Version 0.40.12](https://github.com/ollama/ollama/releases/tag/v0.40.12) stellt `ollama-darwin.tgz` bereit. SHA-256 des Archivs: `1d1b4c2cf40d2a239f9b08a77384830800a8542c744a55f47247f9baf85b55d2`. Die vollständige CLI-Laufzeit mit den zugehörigen Bibliotheken so nach `runtime/ollama/` entpacken, dass `runtime/ollama/ollama` ausführbar ist. Der Start belegt die lokalen Ports 7860, 11434 und 11436. Eine bereits laufende Ollama-Instanz auf 11434 vorher regulär beenden.

In einem Terminal die Modellverwaltung vor dem App-Start ausführen:

```sh
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MODELS="$PWD/models" OLLAMA_NO_CLOUD=1 runtime/ollama/ollama serve
```

Im zweiten Terminal im selben Quellordner das lokale Modell laden und bei Bedarf den TypeScript-Checker einrichten:

```sh
OLLAMA_HOST=127.0.0.1:11434 runtime/ollama/ollama pull qwen2.5-coder:7b-instruct-q4_K_M
/usr/bin/python3 scripts/setup_typechecker.py
```

Den manuell gestarteten Ollama-Server mit `Ctrl+C` beenden. Danach `bash build_mac_app.sh` ausführen. Die App startet ihren lokalen Dienst selbst. Der Build verwendet den Quellordner als Backend-Ordner. Bleibt die App installiert, muss dieser Ordner am selben Ort bleiben.

## Umfang und Grenzen

- Coding ist auf ausgewählte Dateien, feste Python-/Node-Testprofile und begrenzte Planschritte ausgelegt. Die TypeScript-Profile unterstützen kleine ES-Module. Für die Abnahme gelten die Ergebnisse der Beispielprojekte.
- Ollama läuft lokal. Der integrierte Modellserver bindet an Loopback. Lokale Verläufe und Arbeitskopien bleiben auf dem Mac gespeichert. Optional registrierte LM-Studio-Profile sind für Text vorgesehen.
- Die App prüft Dateiversionen, Zugriffe und Testberichte. Für die Ausführung von Projektcode ist ein erfolgreiches macOS-Schutzprofil Voraussetzung. Die App stoppt, wenn dessen Prüfung fehlschlägt.
- Bei einem synthetischen Test mit 600 Textfragmenten und 30 Scrollwechseln wurden sichtbare Verzögerungen als Hitches erfasst. Die Messung bestätigt das Ziel von 95 Prozent vollständiger Frames innerhalb von 16,7 ms noch nicht. Ausgewählte Tastaturabläufe sind geprüft. Die Sprachausgabe mit VoiceOver ist ungeprüft.

Die SwiftUI-App startet einen privaten lokalen Dienst und kommuniziert mit ihm über einen Unix-Socket. Der Dienst verwaltet Pläne, Freigaben und Ergebnisse in SQLite. Ollama führt die Modellanfragen aus. Die Ausführung von Projektcode verwendet feste, gesondert geprüfte Testprofile. Die [Compiler-Hinweise](TYPECHECKER-NOTICES.md) nennen die separat bezogenen TypeScript-Pakete.

## Bedienung

Mit ⌘1 bis ⌘7 wechselst du zwischen Chat, Aufgaben, Code, Dateien, Verlauf,
Projekten und Modellen. Im Verlauf führt ⌘F zur Suche.

## Lizenz und Komponenten

Die eigenen Quellen von Local Agent stehen unter der [Apache License 2.0](LICENSE).
Für separat bezogene Modelle und Werkzeuge gelten die jeweils mitgelieferten
Lizenztexte. Dazu gehören Ollama, die Modellgewichte, Aider und seine
Python-Abhängigkeiten sowie optional Node.js und der
[TypeScript-Checker](TYPECHECKER-NOTICES.md). Die Vorschau enthält die
Installationsangaben und Versionsbindungen. Die Laufzeiten und Modellgewichte
beziehst du separat. Siehe auch die [Releasehinweise](RELEASE-NOTES.md).
