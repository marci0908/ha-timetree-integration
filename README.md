# TimeTree für Home Assistant

Zeigt die Kalender eines [TimeTree](https://timetreeapp.com)-Kontos als Kalender in Home Assistant an. Die Integration liest nur und ändert in TimeTree nichts.

- Jeder TimeTree-Kalender wird ein eigener Kalender, zum Beispiel `calendar.timetree_familie`.
- Neue, geänderte und gelöschte Termine erscheinen bei der nächsten Abfrage, standardmäßig alle 5 Minuten.
- Serientermine, gelöschte oder verschobene Einzeltermine, ganztägige Termine und Zeitzonen werden berücksichtigt.
- Memos werden nicht übernommen.

## Wichtig zu wissen

TimeTree bietet keine öffentliche Schnittstelle an. Diese Integration nutzt die Schnittstelle der TimeTree-Web-App und steht in keiner Verbindung zu TimeTree, Inc.

- TimeTree kann die Schnittstelle jederzeit ändern. Dann sind die Kalender bis zu einer Anpassung nicht verfügbar.
- TimeTree unterstützt inoffizielle Werkzeuge nicht und behält sich vor, Konten zu sperren. Die Nutzung geschieht auf eigenes Risiko.
- E-Mail-Adresse und Passwort werden in Home Assistant gespeichert, wie bei anderen Integrationen unverschlüsselt in `.storage`, und nur an TimeTree gesendet.

## Installation

Benötigt Home Assistant 2026.3 oder neuer.

**Über den Marketplace (ab Home Assistant 2026.11, früher HACS):**

1. **Einstellungen → Marketplace** öffnen und oben rechts einen Link hinzufügen.
2. `https://github.com/marci0908/ha-timetree-integration` eintragen. Beim ersten Mal fragt Home Assistant nach einer Verbindung zu GitHub.
3. TimeTree öffnen, installieren und Home Assistant neu starten, wenn es danach fragt.

Neue Versionen erscheinen danach unter den Updates.

**Von Hand:** Den Ordner `custom_components/timetree` nach `/config/custom_components/timetree` kopieren und Home Assistant neu starten.

**Umstieg von der Installation von Hand:** Einfach wie oben über den Marketplace installieren. Der vorhandene Ordner wird ersetzt. Die Integration dabei nicht löschen, dann bleiben Konto und Kalender eingerichtet.

## Einrichtung

Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** nach „TimeTree“ suchen und mit E-Mail-Adresse und Passwort anmelden. Konten, die nur die Anmeldung über Google, Apple oder Facebook nutzen, brauchen zuerst ein Passwort in TimeTree.

Das Abfrageintervall (2 bis 120 Minuten) lässt sich über **Konfigurieren** ändern.

## Wenn etwas nicht stimmt

Die Diagnosedatei der Integration enthält nur Anzahlen und Wiederholungsregeln, keine Titel, Namen oder Zugangsdaten. Termine, die nicht gelesen werden können, stehen ohne Titel als Warnung im Protokoll.

## Entwicklung

```sh
pip install -r requirements_test.txt   # Python 3.14
pytest
ruff check . && ruff format --check .
```

Die Tests laufen gegen einen nachgebauten TimeTree-Server und brauchen kein Konto.

## Dank

Das Verhalten der Schnittstelle ist durch [TimeTree-Exporter](https://github.com/eoleedi/TimeTree-Exporter) und [TimeTree-MCP](https://github.com/ehs208/TimeTree-MCP) bekannt.
