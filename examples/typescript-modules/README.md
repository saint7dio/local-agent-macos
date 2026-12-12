# Zwei Schreibziele, zwei unveränderte Module

Dieses Beispiel enthält absichtliche Rechenfehler in `scale.mts` und `score.mts`. Die beiden Tests sollen anfangs fehlschlagen. `math.mts` und `bonus.mts` sind zusätzliche benötigte Module und bleiben unverändert.

1. Diesen Ordner an einen eigenen Ort außerhalb privater Konfigurationsordner kopieren, zum Beispiel `~/Local Agent Examples/TypeScript Modules`, und in Local Agent als Projektkopie importieren. Ein Repository unter `.codex` wird absichtlich nicht direkt importiert.
2. Unter Code TypeScript, **Statische Typprüfung**, **Kompilierten Build testen** und **Mehrere Coding-Schritte** aktivieren.
3. `scale.mts` und `score.mts` zum Bearbeiten sowie beide `*.test.mts`-Dateien als unveränderte Tests wählen.
4. Unter **Unveränderte TypeScript-Module** ausschließlich `math.mts` und `bonus.mts` hinzufügen. Sie werden mitkompiliert und können im geschützten Testlauf beim Import ausgeführt werden. Der Agent darf sie nicht bearbeiten.
5. Zwei Schritte eingeben:
   - „scale soll das Ergebnis von multiply ohne Abzug zurückgeben. Nur scale korrigieren.“
   - „score soll bonus zum skalierten Wert addieren. Nur score korrigieren.“
6. Schritt 1 prüft nur `scale.test.mts`, Schritt 2 beide Tests. Auszüge, Modulversionen, Zugriffe und Modell in der Freigabe prüfen; erst anschließend starten.
7. Tests, Build-Dateien und Diff ansehen. Nur Änderungen an den zwei Schreibzielen können nach eigener Bestätigung ins Original übernommen werden. Die Zusatzmodule bleiben unverändert.

Weitere Grenzen und Nachweise stehen im Repository in TYPESCRIPT-MODULES.md. Dieses kleine Beispiel ist keine Abnahme beliebiger Projekte oder längerer autonomer Arbeit.
