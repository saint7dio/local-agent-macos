# Kleines TypeScript-Buildbeispiel

Zwei Module mit **absichtlichen Rechenfehlern** und zwei unveränderten Tests. Die Ausgangstests sollen fehlschlagen. Das Beispiel benötigt keine Projektpakete, npm-Skripte oder eigene tsconfig.

1. Den Ordner zuerst an einen eigenen Ort außerhalb privater Konfigurationsordner kopieren (zum Beispiel `~/Local Agent Examples/TypeScript Build`). Ein Repository unter `.codex` wird absichtlich nicht direkt als Projekt importiert. Anschließend die Kopie in Local Agent als eigene Projektkopie importieren. Die Quelldateien dieses Beispiels bleiben zunächst unverändert.
2. Unter **Code → Code bearbeiten → TypeScript** die Optionen **Statische Typprüfung**, **Kompilierten Build testen** und **Mehrere Coding-Schritte** auswählen.
3. `scale.mts` und `score.mts` als Schreibziele sowie beide `*.test.mts`-Dateien als unveränderte Tests wählen.
4. Zwei Schritte eingeben:
   - „scale soll value mit factor multiplizieren. Nur scale korrigieren.“
   - „score soll zum skalierten Wert bonus addieren. Nur score korrigieren.“
5. Im ersten Schritt nur `scale.test.mts`, im zweiten beide Tests auswählen. Modell, Dateien, Buildprofil und Zugriffe prüfen und erst dann freigeben.
6. Nach dem Lauf Testberichte und **Build-Dateien ansehen …** öffnen. Die erzeugten `.mjs`-Dateien verwenden passende `.mjs`-Importpfade. Den Diff für die ursprünglichen `.mts`-Dateien separat prüfen; Originalübernahme ist eine eigene Entscheidung.

Das ist ein überprüfbares Vier-Dateien-Beispiel, keine Abnahme beliebiger TypeScript-/React-/Next.js-Projekte oder längerer autonomer Arbeit. Das Buildprofil und seine Grenzen sind im Repository in BUILD-PROFILES.md beschrieben.
