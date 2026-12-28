# Finanzen

Private Finanzverwaltung für den eigenen Rechner: Umsätze aus mehreren Konten zusammenführen, Einnahmen und Ausgaben auswerten, vorausschauen. Der Schwerpunkt liegt auf Konten der Deutschen Kreditbank (DKB).

![Übersicht mit erfundenen Daten](docs/uebersicht.png)

## Installieren

**Windows:** [Finanzen-Setup.exe](https://github.com/hagensky/Finance/releases/latest) herunterladen, doppelklicken, fertig. Die [Anleitung](docs/installation.md) führt Schritt für Schritt durch, auch durch die Warnung, die Windows dabei zeigt.

**Linux und macOS:** Für diese Systeme gibt es kein Installationsprogramm. Einzige Voraussetzung ist [uv](https://docs.astral.sh/uv/getting-started/installation/), es holt Python und alle Bibliotheken von selbst:

```bash
uv run finanzen          # oder start.sh
uv run finanzen --demo   # erfundene Konten, simulierte Bank, kein Passwort
```

## Die ersten Schritte

Zum Ausprobieren gibt es eine Demo mit erfundenen Konten, einer simulierten Bank und Beispieldateien für den Import. Sie öffnet sich direkt aus der Anwendung, auf der Startseite oder unter „Einstellungen“, und bleibt von den eigenen Daten getrennt. Ein Rundgang zeigt dort die wichtigsten Stellen.

1. **Passwort festlegen.** Es verschlüsselt deine Daten und hat nichts mit dem Online-Banking zu tun. Danach erscheint ein Wiederherstellungsschlüssel. Bewahre ihn getrennt vom Rechner auf.
2. **Umsätze hereinholen.** Am schnellsten geht der Datei-Import: bei der DKB die Umsatzliste als CSV herunterladen und auf die Seite „Datei-Import“ ziehen.
3. **Der Checkliste folgen.** Auf der Übersicht steht, was als Nächstes sinnvoll ist.

Alle Anleitungen stehen in der Anwendung unter „Hilfe“, mit Suche und ohne Internet. Das „?“ neben jeder Überschrift öffnet das passende Thema, ein kleines „i“ erklärt einzelne Begriffe.

## Was die Anwendung kann

| Bereich | Funktionen |
|---|---|
| Übersicht | Vermögen, Ausgabentempo im laufenden Monat, nächste Buchungen, Budgets, Sparziele, Einnahmen und Ausgaben nach Monat und Kategorie, Vergleich mit dem Vorzeitraum |
| Hilfe | Anleitungen zu jeder Seite, „Wo ordne ich … ein?“ für häufige Fälle, Checkliste für den Anfang, Rundgang durch die Demo |
| Umsätze | Suche und Filter, Kategorie per Klick, auf ähnliche Umsätze anwenden, Aufteilen auf mehrere Kategorien, Schlagwörter, Notizen, Sammelbearbeitung, eigene Umsätze erfassen, CSV-Export |
| Auswertung | Alle Kategorien über die Monate, bis zu den einzelnen Umsätzen. Jahresvergleich mit den größten Veränderungen, Summen je Schlagwort |
| Mein Plan | Der ganze Haushalt auf einen Blick: Rücklage, feste Kosten, laufender Monat, Schulden und Ziele, jeweils mit der Rechnung dahinter. Daraus höchstens drei Entscheidungen in sinnvoller Reihenfolge, ein Topf für freie Wünsche mit einer Zahl je Woche und der Vergleich „So weiter“ gegen „Mit Plan“ über zehn Jahre |
| Sparpotenzial | Was im Monat mehr oder weniger übrig bleibt als vor einem Jahr und woran es liegt: neue Empfänger, häufigere oder teurere Einkäufe, Verträge. Trends gelten erst, wenn sie größer sind als die üblichen Schwankungen. Dazu Vorschläge aus den eigenen Zahlen und jeden Monat der Blick, ob sie gewirkt haben |
| Belege | PDF und Fotos an Umsätze hängen, ansehen und nach „Mit Beleg“ oder „Ohne Beleg“ filtern. Sie liegen verschlüsselt in der Datenbank und sind in jeder Sicherung enthalten |
| Steuer | Umsätze oder Teile davon nach Art markieren, auch über Regeln. Jahresliste mit Belegen zum Drucken und als CSV. Sie hilft beim Sammeln und bewertet nichts steuerlich |
| Forecast | 3 bis 24 Monate mit Bandbreite, für die Alltagskonten oder das Gesamtvermögen. Dazu die Rechnung hinter der Veränderung, tiefster Kontostand, Warnschwelle, geplante Zahlungen, Saisonales wie Weihnachten, Urlaub oder Weihnachtsgeld und Was-wäre-wenn, auch mit angenommener Wertentwicklung des Depots |
| Verträge | Erkennt regelmäßige Zahlungen, Preisänderungen und beendete Verträge, erinnert an Kündigungsfristen |
| Budgets | Monatliche Obergrenzen mit Stand und Durchschnitt |
| Sparziele | Betrag und Termin je Ziel, nötige Rate, voraussichtlicher Zeitpunkt. Mehrere Ziele auf einem Konto werden der Reihe nach gefüllt |
| Konten | Bankkonten, Karten, Bargeld, auch ganz von Hand geführt |
| Depot | Positionen mit Stückzahl, Kurs, Wert, Kaufwert, Verlauf und Aufteilung, aus dem Bankabruf oder von Hand |
| Kredite | Tilgungsplan je Monat, Restschuld im Vermögen, Sondertilgung und Anschlusszins durchspielen |
| Import | DKB-CSV (Girokonto und Visa, altes und neues Format), CAMT.053, MT940, beliebige CSV mit Spaltenzuordnung, Vorschau, Rücknahme |
| PayPal und Amazon | Dateien der Anbieter einlesen, dann stehen Händler oder Artikel am Umsatz statt nur „PayPal“. Summen ändern sich dadurch nicht |
| Bankabruf | FinTS mit Freigabe in der Banking-App oder TAN, nur lesend |

Im Hintergrund:

- **Doppeltes wird erkannt**, auch wenn dieselbe Buchung einmal als Datei und einmal per Abruf kommt, in zwei Dateiformaten vorliegt oder vorher von Hand erfasst wurde.
- **Jeder Import lässt sich zurücknehmen**, samt gemeldetem Kontostand. Eigene Einträge, die er ergänzt hat, bekommen ihre alten Angaben zurück.
- **Umbuchungen** zwischen eigenen Konten und Kreditkartenabrechnungen werden verknüpft und zählen nicht als Einnahme oder Ausgabe.
- **Lücken fallen auf:** Passen gemeldete Kontostände und Umsätze nicht zusammen, erscheint ein Hinweis mit Zeitraum und Betrag.
- **Kategorien** kommen aus eigenen Regeln, dann aus früheren Zuordnungen, zuletzt aus einer Liste bekannter Händler. Die Anwendung lernt nur auf dem eigenen Rechner. Wo sie zweifelt, fragt sie auf der Seite „Zuordnung prüfen“ nach, statt still falsch zuzuordnen.
- **Fehlende Kategorien** wie Kfz-Steuer oder Nachhilfe entstehen von selbst, sobald es mehrere passende Umsätze gibt, mit Hinweis und „Rückgängig“. Auf Wunsch wird nur gefragt.

**Noch nicht mit echten Daten erprobt:** Der Bankabruf ist nur gegen eine simulierte Bank getestet, das gilt auch für die Depotpositionen. Die Formate von PayPal und Amazon folgen öffentlichen Beschreibungen. Heißen die Spalten in deiner Datei anders, lassen sie sich beim Einlesen zuordnen.

Weitere Vorschläge stehen in [docs/ideen.md](docs/ideen.md).

## Wo die Daten liegen

Außerhalb dieses Ordners, damit sie nie versehentlich ins Repository geraten:

| System | Verzeichnis |
|---|---|
| Linux | `~/.local/share/finanzen` |
| macOS | `~/Library/Application Support/Finanzen` |
| Windows | `%APPDATA%\Finanzen` |

- Vor jedem Import und Abruf entsteht eine Sicherung unter `backups/`, die letzten 20 bleiben erhalten. Werden sie durch viele Belege zusammen größer als 2 GB, sind es weniger, mindestens aber die letzten 5. Von Hand geht es unter „Einstellungen“.
- **Wiederherstellen:** unter „Einstellungen“ bei „Sicherungen“, aus der Liste oder aus einer Datei. Auf einem neuen Rechner gleich beim ersten Start über „Ich habe schon eine Sicherung“. Gebraucht wird das Passwort vom Zeitpunkt der Sicherung oder der Wiederherstellungsschlüssel. Der bisherige Stand wird vorher selbst gesichert.

## Verschlüsselung

Datenbank und Sicherungen sind mit SQLCipher (AES-256) verschlüsselt. Nach jedem Start ist die Datenbank gesperrt, bis du dich anmeldest.

- **Passwort vergessen:** Auf der Anmeldeseite „Passwort vergessen?“ wählen und mit dem Wiederherstellungsschlüssel ein neues setzen. **Ohne Passwort und ohne Wiederherstellungsschlüssel sind die Daten verloren**, daran lässt sich nichts ändern.
- **Schlüsseldatei:** Neben `finanzen.db` liegt `finanzen.schluessel`. Beide gehören zusammen, die eine ist ohne die andere wertlos. Sicherungen (`.sicherung`) enthalten beides. Kopiere deshalb Sicherungen, nicht einzelne Dateien.
- **Neues Passwort:** Es gilt sofort, ältere Sicherungen behalten aber ihr damaliges Passwort. Wer ein altes Passwort kennt und eine Sicherung aus dieser Zeit besitzt, kann damit auch eine Kopie der aktuellen Datenbank öffnen.
- **Umstieg von einer Version ohne Verschlüsselung:** Die erste Anmeldung verschlüsselt Datenbank und vorhandene Sicherungen. Kopien, die du früher woanders abgelegt hast, bleiben lesbar. Lösche sie und lege neue an. Reste der alten Dateien können auf der Festplatte noch auffindbar sein, bis sie überschrieben werden.
- **Was sie nicht leistet:** Heruntergeladene Kontoauszüge und exportierte CSV-Dateien sind unverschlüsselt. Gegen Schadsoftware auf dem laufenden Rechner hilft sie nicht, denn nach der Anmeldung liegt der Schlüssel im Arbeitsspeicher. Eine verschlüsselte Festplatte bleibt deshalb sinnvoll.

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

Python mit FastAPI und SQLite (SQLCipher), Oberfläche mit Preact ohne Build-Schritt. Das Installationsprogramm entsteht auf GitHub aus `packaging/`: Version in `pyproject.toml` und `src/finanzen/__init__.py` erhöhen, dann auf GitHub unter „Releases“ eine Veröffentlichung mit dem Tag `v…` und derselben Nummer anlegen. Das Installationsprogramm hängt sich nach etwa fünf Minuten von selbst an. Aufbau und Regeln stehen in [CLAUDE.md](CLAUDE.md).
