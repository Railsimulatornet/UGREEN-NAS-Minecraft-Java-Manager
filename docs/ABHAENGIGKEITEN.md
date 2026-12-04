# Abhängigkeiten aktualisieren

Dependabot bündelt reguläre Updates für Python-Pakete, Docker-Basisimages und GitHub-Actions in einem wöchentlichen Pull Request. Sicherheitsupdates können separat eingehen. Einen Wechsel der Haupt- oder Nebenversion des Python-Basisimages planen und prüfen wir separat.

Vor der Übernahme müssen die Python- und JavaScript-Tests, die Guard-Builds, CodeQL und die Sicherheitsprüfung des Images für den aktuellen PR-Commit erfolgreich sein. Der Image-Build prüft auch Aktualisierung und Rückfall in einer isolierten Installation. Wenn Änderungen das Laufzeitverhalten auf dem NAS betreffen, folgt vor dem Merge ein isolierter Test auf dem DXP 4800 Pro.

Ein neuer PR-Stand löst die vorhandenen GitHub-Prüfungen aus. Der manuelle Workflow für einzelne Python-Patchupdates zeigt ausschließlich den Prüfstatus an. Routine-PRs werden nach der Prüfung manuell zusammengeführt.

Die Veröffentlichung eines Images und die Aktualisierung einer NAS-Installation sind getrennte Schritte.
