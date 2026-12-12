# Local Agent · Quellcode-Vorschau 1.0.0-rc.1

Local Agent ist eine native macOS-App für lokale KI-Chats, Dokumente und kleine Coding-Aufträge. Ich habe sie gebaut, um lokale Modelle mit einem nachvollziehbaren Arbeitsablauf zu verbinden: Dateien auswählen, einen Plan prüfen, Tests ausführen und Änderungen einzeln übernehmen.

Die Vorschau zeigt drei Abläufe:

- **Chat und Dateien.** Text, PDF, Word und Excel als lokale Kopien hinzufügen. Ausgewählte Quellenausschnitte im Chat verwenden und Ergebnisse als neue Dateien exportieren.
- **Code mit Freigabe.** Einen kleinen Auftrag in einer Projektkopie planen und die Schreibziele und Tests vor dem Start prüfen. Die mitgelieferte TypeScript-Übung zeigt den vollständigen Weg vom fehlschlagenden Ausgangstest bis zum Diff.
- **Fortschritt und Verlauf.** Einen Auftrag nach dem aktuellen Schritt pausieren, mit erneuter Freigabe fortsetzen oder abbrechen. Gespeicherte Zwischenstände prüfen und abgeschlossene Aufträge archivieren oder wiederherstellen.

Die App wird aus dem Quellcode gebaut. Die Einrichtung wurde auf einem MacBook Air M5 mit 16 GB und macOS 27.2 geprüft. Die Modelllaufzeit und das 7B-Modell werden separat bezogen. Die Anleitung beschreibt die benötigten Werkzeuge und die Beispielübung. [Einrichtung](README.md)

Seitenleiste und Chat-Eingabe nutzen natives Liquid Glass ab macOS 26 beim Build mit passendem SDK. Violette Auswahlflächen, frei stehende Überschriften und eine einheitliche Eingabefläche geben der Oberfläche eine ruhige Hierarchie. Bei reduzierter Transparenz oder erhöhtem Kontrast verwenden die Bedienelemente deckende Flächen.

Die Chat-Eingabe besitzt ein gemeinsames Plus-Menü für Dateien, Pfade und Bibliothek. Beim Schreiben leuchtet ihr äußerer Rand violett. Modellname und die aufklappbare Infoanzeige stehen darunter. Dateigrenzen und Tastenkürzel sind über Info & Zugriffe erreichbar.

Die Vorschau unterstützt kleine Aufgaben mit festen Ausführungsprofilen. Im synthetischen Streaming- und Scrolltest traten Ruckler auf. Eine Framequote für das vereinbarte Leistungsziel konnte bisher nicht bestätigt werden. Ausgewählte Tastaturabläufe sind geprüft. Die Sprachausgabe mit VoiceOver und der Klick auf einen macOS-Mitteilungsbanner sind ungeprüft. Rückmeldungen zu Einrichtung, Lesbarkeit und Bedienung auf weiteren Apple-Silicon-Macs sind willkommen.

Im Verlauf fokussiert ⌘F die Suche im aktuellen Bereich. Beim Wechsel ins Archiv
ändert sich auch die Beschriftung für Bedienungshilfen. Die Auswahl von Projekt,
Dateirollen und Prüfprofil im Entwurf gilt für die aktuelle App-Sitzung.
