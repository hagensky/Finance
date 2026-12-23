# Finanzen

Private Finanzverwaltung für den eigenen Rechner: Umsätze aus mehreren Konten zusammenführen, Einnahmen und Ausgaben auswerten, vorausschauen. Der Schwerpunkt liegt auf Konten der Deutschen Kreditbank (DKB).

![Übersicht mit erfundenen Daten](docs/uebersicht.png)

## Ausprobieren

Einzige Voraussetzung ist [uv](https://docs.astral.sh/uv/getting-started/installation/). Es holt Python und alle Bibliotheken von selbst.

```bash
uv run finanzen --demo
```

Der Demo-Modus zeigt erfundene Konten und eine simulierte Bank. Er braucht kein Passwort, läuft in einem temporären Verzeichnis und berührt keine echten Daten.

## Loslegen

```bash
uv run finanzen
```

Der Browser öffnet sich unter <http://localhost:8765>. Alternativ `start.sh` (Linux, macOS) oder `start.bat` (Windows) aufrufen.

1. **Passwort festlegen.** Es schützt die Anwendung und hat nichts mit dem Online-Banking zu tun.
2. **Umsätze hereinholen.** Am schnellsten geht der Datei-Import: bei der DKB die Umsatzliste als CSV herunterladen und auf die Seite „Datei-Import“ ziehen.
3. **Bank verbinden.** Der direkte Abruf braucht einmalig eine kostenlose Registrierungsnummer, die bis zu zwei Wochen dauern kann. Am besten gleich beantragen: [Anleitung](docs/bank-anbindung.md).

## Was die Anwendung kann

| Bereich | Funktionen |
|---|---|
| Übersicht | Vermögen, Ausgabentempo im laufenden Monat, nächste Buchungen, Budgets, Einnahmen und Ausgaben nach Monat und Kategorie, Vergleich mit dem Vorzeitraum |
| Umsätze | Suche und Filter, Kategorie per Klick, auf ähnliche Umsätze anwenden, Aufteilen auf mehrere Kategorien, Notizen, Sammelbearbeitung, eigene Umsätze erfassen, CSV-Export |
| Auswertung | Alle Kategorien über die Monate, bis zu den einzelnen Umsätzen |
| Forecast | 3 bis 24 Monate mit Bandbreite, tiefster Kontostand, Warnschwelle, geplante Zahlungen, Was-wäre-wenn |
| Verträge | Erkennt regelmäßige Zahlungen, Preisänderungen und beendete Verträge, erinnert an Kündigungsfristen |
| Budgets | Monatliche Obergrenzen mit Stand und Durchschnitt |
| Konten | Bankkonten, Karten, Depot, Bargeld, Kredite, auch ganz von Hand geführt |
| Import | DKB-CSV (Girokonto und Visa, altes und neues Format), CAMT.053, MT940, beliebige CSV mit Spaltenzuordnung, Vorschau, Rücknahme |
| Bankabruf | FinTS mit Freigabe in der Banking-App oder TAN, nur lesend |

Im Hintergrund:

- **Doppeltes wird erkannt**, auch wenn dieselbe Buchung einmal als Datei und einmal per Abruf kommt, in zwei Dateiformaten vorliegt oder vorher von Hand erfasst wurde.
- **Jeder Import lässt sich zurücknehmen**, samt gemeldetem Kontostand. Eigene Einträge, die er ergänzt hat, bekommen ihre alten Angaben zurück.
- **Umbuchungen** zwischen eigenen Konten und Kreditkartenabrechnungen werden verknüpft und zählen nicht als Einnahme oder Ausgabe.
- **Lücken fallen auf:** Passen gemeldete Kontostände und Umsätze nicht zusammen, erscheint ein Hinweis mit Zeitraum und Betrag.
- **Kategorien** kommen aus eigenen Regeln, dann aus früheren Zuordnungen, zuletzt aus einer Liste bekannter Händler.

Weitere Vorschläge stehen in [docs/ideen.md](docs/ideen.md).

## Wo die Daten liegen

Außerhalb dieses Ordners, damit sie nie versehentlich ins Repository geraten:

| System | Verzeichnis |
|---|---|
| Linux | `~/.local/share/finanzen` |
| macOS | `~/Library/Application Support/Finanzen` |
| Windows | `%APPDATA%\Finanzen` |

- Vor jedem Import und Abruf entsteht eine Sicherung unter `backups/`, die letzten 20 bleiben erhalten. Von Hand: `uv run finanzen sicherung`.
- **Wiederherstellen:** Anwendung beenden, `finanzen.db` durch die gewünschte Sicherung ersetzen und `finanzen.db-wal` sowie `finanzen.db-shm` löschen, falls vorhanden.
- **Passwort vergessen:** `uv run finanzen passwort`.
- Die Datenbank ist nicht eigens verschlüsselt. Eine verschlüsselte Festplatte wird empfohlen.

## Datenschutz

- Die Anwendung läuft nur auf dem eigenen Rechner und lädt nichts von fremden Servern nach. Die einzige Verbindung nach außen ist der Bankabruf, direkt zum Server der Bank.
- Das Banking-Passwort wird nie gespeichert oder protokolliert. Es steht während des Abrufs im Arbeitsspeicher, auf Wunsch bis zum Beenden der Anwendung.
- Der Bankzugang ist auf lesende Aufträge beschränkt. Überweisungen lehnt das Programm ab, bevor etwas gesendet wird.
- Entwickelt wurde ausschließlich mit erfundenen Daten und einer simulierten Bank. [CLAUDE.md](CLAUDE.md) und `.claude/settings.json` legen fest, dass Claude auch künftig weder Datenverzeichnis noch Bankzugang anfasst.

## Später auf einem Server

Vorbereitet mit Docker: [docs/server.md](docs/server.md).

## Entwicklung

```bash
uv run pytest -n auto
uv run ruff check src tests
```

Python mit FastAPI und SQLite, Oberfläche mit Preact ohne Build-Schritt. Aufbau und Regeln stehen in [CLAUDE.md](CLAUDE.md).
