# Hinweise für Claude Code

## Datenschutz: gilt immer, auch bei der Fehlersuche

Der Besitzer dieses Repositorys will, dass Claude **keinen Zugriff auf sein Online-Banking** bekommt und **seine Finanzdaten nicht sieht**.

- Das Datenverzeichnis nie lesen, auflisten oder kopieren: `~/.local/share/finanzen` (Linux), `~/Library/Application Support/Finanzen` (macOS), `%APPDATA%\Finanzen` (Windows) oder was in `FINANZEN_DATA_DIR` steht. Das gilt auch für Sicherungen und für exportierte Kontoauszüge (CSV, CAMT, MT940, PDF).
- Die Anwendung nur mit `--demo` starten oder in Tests mit temporärem Verzeichnis. Nie gegen die echte Datenbank, nie gegen einen echten Bankserver.
- Nie nach PIN, TAN, Anmeldename, IBAN, Umsätzen, dem Passwort der Anwendung oder dem Wiederherstellungsschlüssel fragen. Tauchen sie im Gespräch auf, darauf hinweisen und nicht weiterverwenden.
- Bei Problemen mit dem Bankabruf genügt der Diagnosebericht aus der Oberfläche (Bankverbindung → Diagnosebericht). Er enthält nur Rückmeldecodes und Fähigkeiten der Bank. Fehlt eine Angabe, den Bericht im Code erweitern, statt Daten anzufordern.
- Beispiele in Tests, Doku und Demo sind erfunden. IBANs: die Beispiel-IBAN `DE02 1203 0000 0000 2020 51` oder offensichtlich falsche.

`.claude/settings.json` sperrt die wichtigsten Pfade zusätzlich. Diese Sperren nicht lockern.

## Befehle

```bash
uv run finanzen --demo          # erfundene Daten, simulierte Bank, kein Login
uv run pytest -n auto           # alle Tests
uv run ruff check src tests
```

## Aufbau

- `src/finanzen/vault.py`: verschlüsselte Datenbank (SQLCipher) entsperren, Passwort, Umwandlung älterer Datenbanken. `keyfile.py` packt den Datenschlüssel mit Passwort und Wiederherstellungsschlüssel ein.
- `src/finanzen/importers/`: Dateiformate → `RawTransaction`. `orders.py` liest PayPal- und Amazon-Dateien, `mt535.py` Depotaufstellungen.
- `src/finanzen/banking/`: FinTS-Abruf. `fints_connector.py` sendet nur Segmente aus `_READ_ONLY_SEGMENTS`; Überweisungen bleiben gesperrt.
- `src/finanzen/services/`: Fachlogik ohne HTTP (Kontostände, Dubletten, Kategorien, Umbuchungen, Verträge, Forecast)
  - `recurring.py`: Verträge werden bei jedem Lauf neu aus den Umsätzen bestimmt. Was schon gebucht ist, darf nicht zugleich als Termin im Forecast stehen, auch nicht nach einer Preiserhöhung oder bei Zahlung vor dem Termin.
  - `rules.py` und `marks.py`: Regeln vergeben Kategorie, Schlagwort und Steuer-Merker. Was von Hand gesetzt oder entfernt wurde, ändern sie nicht.
  - `orders.py`: Zahlungen von PayPal und Amazon erklären vorhandene Umsätze (`transactions.merchant`), sie sind selbst keine Umsätze. `enrich.py` legt fest, was nach neuen Umsätzen nacheinander läuft.
  - `receipts.py`: Belege als Inhalt in der Datenbank, nie als Datei daneben. Das Format wird am Inhalt erkannt; angenommen wird nur, was der Browser nicht als Code ausführt. Hochladen ohne Formular, weil Formulare größere Dateien lesbar zwischenlagern.
  - `learning.py`: lernt aus Zuordnungen von Hand, bei jedem Lauf neu aus der Datenbank, gespeichert ist kein Modell. `review.py` stellt Fragen, wo die Entscheidung zweifelhaft ist. Lieber fragen als still falsch zuordnen. Derselbe Empfänger ist nur, wer genauso heißt (`full_key`), und eine Frage enthält nur einen Empfänger mit einem Zweck. `counterparty_key` ist gröber, verschiedene Empfänger können denselben haben.
  - `categories.py` und `../usual.py`: gebräuchliche Kategorien, die erst bei Bedarf entstehen. Jede lässt sich zurücknehmen, Abgelehntes kommt nicht wieder.
  - `first_steps.py`: Checkliste auf der Übersicht. Was sich an den Daten erkennen lässt, wird nie gespeichert.
  - `savings.py`: Sparpotenzial. Hinweise werden bei jedem Aufruf neu berechnet, gespeichert ist nur, was der Benutzer entschieden hat (`savings_hidden`, `savings_plans`, `categories.need`). Was Vorgemerktes noch bringt, ergibt sich aus den aktuellen Ausgaben, `before_cents` dient nur dem Rückblick. `trends.py` erkennt Veränderungen ohne Datenbank (Schwelle `CERTAIN`, darunter ist es Schwankung), `spending.py` stellt die Ausgaben dafür zusammen, `comparison.py` erklärt den Unterschied zum Vorjahr.
  - `plan.py`: Mein Plan. `household.py` stellt den typischen Monat nach vorn gerichtet zusammen (Verträge zum heutigen Preis, alles andere im Schnitt), `projection.py` rechnet ohne Datenbank Monat für Monat weiter. „So weiter“ muss dieselben Termine zeigen wie Sparziele und Kreditseite. Gespeichert sind nur Antworten und Entscheidungen (`plan`, `plan_decisions`, `pot_exclusions`).
  - Vorschläge entstehen nur aus den eigenen Zahlen des Benutzers und festen Regeln, die die Oberfläche nennt. Keine Produktempfehlungen und keine Preisvergleiche, dafür müssten Daten den Rechner verlassen.
  - `amortization.py`: Tilgungsplan ohne Datenbank, `loans.py` wendet ihn auf Kreditkonten an.
- `src/finanzen/api/`: dünne HTTP-Schicht
- `src/finanzen/desktop.py`: Start per Doppelklick ohne Konsole. `instance.py` sorgt für höchstens eine laufende Anwendung je Datenverzeichnis, `server.py` für Bereitschaft und Beenden.
- `src/finanzen/demo.py`: erfundene Daten und simulierte Bank, `demo_files.py` passende Beispieldateien für den Import. `demo_space.py` hängt die Demo als zweite, vollständig getrennte Anwendung unter `/demo/` ein. Adressen im Frontend deshalb immer relativ. Im Serverbetrieb gibt es sie nicht, weil sie keine Anmeldung hat.
- `packaging/`: Installationsprogramm für Windows (PyInstaller, Inno Setup). `.github/workflows/windows.yml` baut es und spielt es mit `pruefen.py` auf echtem Windows durch.
- `src/finanzen/static/`: Oberfläche ohne Build-Schritt (Preact + htm als eine mitgelieferte Datei)
  - `js/help-texts.js`: alle Hilfetexte, Begriffserklärungen und die Checkliste. Neue Seiten und Funktionen brauchen hier einen Text, `tests/test_help.py` prüft Seiten, Ziele und Namen der Knöpfe. Anleitungen stehen nur hier, nicht zusätzlich in `docs/`.
  - `js/tour.js`: Rundgang durch die Demo. Die gezeigten Stellen tragen `data-tour`, `packaging/pruefen.py` geht alle Stationen durch.

## Regeln im Code

- Datenbankzugriff nur über `Vault.session()`. `sqlite3` immer als `from sqlcipher3 import dbapi2 as sqlite3` einbinden, die Fassung der Standardbibliothek kann die Datei nicht öffnen und ihre Ausnahmen passen nicht.
- Nichts Lesbares neben die Datenbank schreiben: keine Klartextkopien, keine Umsätze oder Schlüssel in Protokollen.
- In `async`-Funktionen nie direkt auf die Datenbank zugreifen, sondern über `run_in_threadpool`. Sonst steht beim Warten der ganze Server.
- Beträge sind ganze Cent (`*_cents`), Datumswerte ISO-Text. Nie `float` für Geld.
- Kontostände werden aus Ankern (`balance_anchors`) plus Umsätzen berechnet, nie gespeichert.
- Umbuchungen (`kind = 'transfer'`) zählen weder als Einnahme noch als Ausgabe.
- Schemaänderungen als neue Migration in `db.py`, vorhandene Migrationen nicht ändern.
- Keine Inline-Skripte und keine fremden Server im Frontend, die CSP blockiert beides. Texte aus Umsätzen nie als HTML einsetzen.
- Diagrammfarben aus `app.css` verwenden. Einnahmen Blau, Ausgaben Orange, eine Achse, immer mit Tabellenansicht.
- Benutzer haben keine Kommandozeile: Alles muss über die Oberfläche gehen, Hinweise dürfen nicht auf Befehle verweisen.
- Oberfläche, Fehlermeldungen und Doku auf Deutsch.
