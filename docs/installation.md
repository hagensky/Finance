# Installation unter Windows

Du brauchst Windows 10 oder 11 und etwa fünf Minuten. Vorkenntnisse und Administratorrechte sind nicht nötig, Python und alles andere bringt das Programm mit.

## 1. Herunterladen

Öffne die Seite [Releases](https://github.com/hagensky/Finance/releases/latest) und klicke unter „Assets“ auf **Finanzen-Setup.exe**. Weil das Projekt privat ist, musst du dafür bei GitHub angemeldet sein. Du kannst die Datei auch jemand anderem geben, zum Beispiel auf einem USB-Stick.

Meldet Edge, die Datei werde „nicht häufig heruntergeladen“, wähle neben der Meldung die drei Punkte, dann **Beibehalten** und noch einmal **Trotzdem beibehalten**.

## 2. Installieren

1. Öffne die heruntergeladene Datei mit einem Doppelklick.
2. Windows zeigt wahrscheinlich „Der Computer wurde durch Windows geschützt“. Klicke auf **Weitere Informationen** und dann auf **Trotzdem ausführen**.
3. Klicke auf **Installieren** und am Ende auf **Fertigstellen**.

Die Warnung erscheint, weil das Programm keine kostenpflichtige Signatur hat, an der Windows den Herausgeber erkennt. Sie sagt nichts über den Inhalt. Führe das Programm nur aus, wenn du die Datei von der Seite oben oder von jemandem hast, dem du vertraust.

Auf manchen neuen Rechnern mit Windows 11 fehlt „Trotzdem ausführen“, weil dort die „Intelligente App-Steuerung“ nicht signierte Programme ganz sperrt. Sie lässt sich nur für den ganzen Rechner ausschalten, nicht für ein einzelnes Programm. Überlege dir das in Ruhe, das betrifft auch alle anderen Programme.

## 3. Einrichten

Nach der Installation öffnet sich Finanzen in deinem Browser. Es läuft trotzdem nur auf deinem Rechner und ist aus dem Internet nicht erreichbar.

1. **Passwort festlegen.** Es verschlüsselt deine Daten, und du brauchst es bei jedem Start. Nimm ein eigenes, nicht das deines Online-Bankings.
2. **Wiederherstellungsschlüssel aufbewahren.** Drucke ihn aus oder lege ihn in einen Passwortmanager. Vergisst du dein Passwort, kommst du nur damit wieder an deine Daten.
3. **Umsätze hereinholen.** Am schnellsten geht es mit „Datei importieren“: Lade bei deiner Bank die Umsatzliste herunter (bei der DKB als CSV) und wähle sie aus. Der direkte Abruf bei der Bank braucht etwas Vorlauf.
4. **Weiter geht es in der Anwendung.** Die Checkliste auf der Übersicht zeigt die nächsten Schritte, unter „Hilfe“ stehen Anleitungen zu allem.

Ziehst du von einem anderen Rechner um, wähle statt eines Passworts **Ich habe schon eine Sicherung**.

### Erst einmal nur ausprobieren

Auf der Startseite gibt es unten **Mit erfundenen Daten ausprobieren**, später findest du die Demo unter „Einstellungen“. Dafür brauchst du weder ein Passwort noch eine Bankverbindung.

- Konten, Umsätze, Verträge, Budgets und Sparziele sind schon da. Du kannst alles ändern und löschen.
- Unter „Bankverbindung“ spielst du einen Abruf mit einer simulierten Bank durch.
- Unter „Datei-Import“ liegen Beispieldateien der DKB, einer anderen Bank, von PayPal und von Amazon bereit.

Die Demo ist von deinen eigenen Daten getrennt. Mit **Demo verlassen** oben rechts kommst du zurück, **Von vorn beginnen** stellt den Anfangszustand her. Beim Beenden des Programms wird sie verworfen.

## Im Alltag

- **Öffnen:** Symbol „Finanzen“ auf dem Desktop oder im Startmenü. Läuft es schon, öffnet sich nur die Seite neu.
- **Beenden:** unten links auf „Beenden“. Nur die Seite zu schließen genügt auch, dann beendet sich das Programm nach etwa einer halben Stunde selbst.
- **Sichern:** Unter „Einstellungen“ bei „Sicherungen“ ab und zu eine herunterladen und auf einen USB-Stick kopieren. Geht der Rechner kaputt, ist sie deine einzige Kopie.
- **Älteren Stand zurückholen:** an derselben Stelle „Einspielen“.
- **Aktualisieren:** die neue Finanzen-Setup.exe herunterladen und genauso ausführen. Deine Daten bleiben erhalten.
- **Entfernen:** in den Windows-Einstellungen unter „Apps“. Deine Finanzdaten bleiben dabei auf dem Rechner. Wo sie liegen, zeigt das Programm am Ende an.

## Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Nach dem Doppelklick öffnet sich keine Seite | Einen Moment warten und noch einmal doppelklicken. Der erste Start nach der Installation dauert länger, weil Windows das Programm prüft. |
| „Finanzen ist beendet“ oder „läuft nicht mehr“ | Über das Symbol neu öffnen. |
| Passwort vergessen | Auf der Anmeldeseite „Passwort vergessen?“ und den Wiederherstellungsschlüssel eingeben. |
| „Deine Datenbank lässt sich nicht öffnen“ | Die vorgeschlagene Sicherung einspielen. |
| Das Virenprogramm schlägt an | Bei nicht signierten Programmen kommen Fehlalarme vor. Nicht einfach übergehen: erst prüfen, ob die Datei wirklich von der Seite oben stammt. |

Nach Fehlern steht im Ordner `%APPDATA%\Finanzen` die Datei `fehler.log`. Sie enthält nur Fehlerarten und Stellen im Programm, keine Umsätze und Kontodaten, und darf weitergegeben werden.
