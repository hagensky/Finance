# Bankanbindung

Der Abruf nutzt FinTS, die offene Schnittstelle deutscher Banken. Die Verbindung geht direkt vom eigenen Rechner zur Bank, ohne Dienstleister dazwischen.

> **Stand der Prüfung:** Der Ablauf ist gegen einen simulierten FinTS-Server getestet, nicht gegen die echte DKB. Das ist Absicht, denn bei der Entwicklung sollte es keinen Zugang zum Online-Banking geben. Beim ersten echten Abruf kann also noch etwas nachzubessern sein. Der Abschnitt [Wenn etwas nicht klappt](#wenn-etwas-nicht-klappt) beschreibt, wie das ohne Preisgabe von Daten geht.

## 1. Registrierungsnummer beantragen (einmalig)

Banken verlangen, dass sich jedes FinTS-Programm mit einer Nummer ausweist, auch „Produkt-ID“ genannt. Sie kommt nicht von der DKB, sondern von der Deutschen Kreditwirtschaft, dem Zusammenschluss der Bankenverbände, und gilt für alle Banken.

1. Auf [fints.org](https://www.fints.org/de/hersteller/produktregistrierung) das Formular zur Produktregistrierung herunterladen.
2. Ausfüllen und so abschicken, wie es im Formular steht. Der Produktname ist frei wählbar, zum Beispiel „Finanzen privat“. Als Hersteller trägst du dich selbst ein. Das Feld für die Registrierungsnummer bleibt leer, sie wird ja erst vergeben. Die Registrierung ist kostenlos.
3. Die Nummer kommt in der Regel 10 bis 15 Werktage nach Eingang. In der Anwendung unter „Bankverbindung“ eintragen.

Bis dahin funktioniert der Datei-Import. Später abgerufene Umsätze werden mit den importierten abgeglichen.

## 2. DKB einrichten

1. „Bankverbindung“ → „Bank hinzufügen“.
2. Den **Anmeldenamen** eintragen, derselbe wie auf dkb.de. Bankleitzahl (12030000) und Serveradresse (`https://fints.dkb.de/fints`) sind voreingestellt, die Kunden-ID bleibt leer.
3. „Jetzt abrufen“, Passwort eingeben, Startdatum wählen.
4. Beim ersten Mal das Freigabeverfahren auswählen, falls gefragt, dann in der DKB-App bestätigen. Mit chipTAN erscheint stattdessen ein Feld für die TAN.

Danach werden die Konten angelegt oder bereits importierten Konten zugeordnet, bei Girokonten über die IBAN.

**Kreditkarten:** Laut Berichten im Netz liefert die DKB Visa-Karten seit der Umstellung im November 2024 auch über FinTS. Falls deine Karte nicht erscheint, importiere ihre Umsätze als CSV.

**Zeitraum:** Für mehr als 90 Tage verlangen Banken meist eine zusätzliche Freigabe, und sehr alte Umsätze liefern sie oft gar nicht. Für die Vergangenheit ist der CSV-Import meist der bessere Weg.

## Andere Banken

Unter „Erweitert“ lassen sich Bankleitzahl und FinTS-Adresse einer anderen Bank eintragen. Viele Sparkassen und Volksbanken bieten FinTS an. Für Banken ohne FinTS gibt es den Datei-Import.

## Was mit den Zugangsdaten geschieht

- Das Passwort steht nur während des Abrufs im Arbeitsspeicher, auf Wunsch bis zum Beenden der Anwendung. Es wird nicht gespeichert und nicht protokolliert.
- Gespeichert werden Anmeldename, Freigabeverfahren und der technische Verbindungszustand, alles in der lokalen Datenbank.
- Erlaubt sind nur Kontoliste, Kontostand, Umsätze und Depotbestand. Jeder andere Auftrag wird vor dem Senden abgelehnt.
- Eine abgelehnte Anmeldung wird nicht wiederholt. Nach mehreren Fehlversuchen sperrt die Bank sonst den Zugang.

## Wenn etwas nicht klappt

| Meldung oder Beobachtung | Was hilft |
|---|---|
| Anmeldung abgelehnt | Erst auf dkb.de prüfen, ob die Anmeldung dort klappt. Nicht mehrfach probieren. |
| Registrierungsnummer unbekannt oder ungültig | Nummer auf Tippfehler prüfen. Neue Nummern sind den Banken möglicherweise erst nach einigen Tagen bekannt. |
| Keine Freigabe in der App | App öffnen und nach offenen Aufträgen sehen. Nach einem Handywechsel „Verfahren zurücksetzen“ wählen. |
| Ein Konto fehlt | Es ist vielleicht nicht für FinTS freigegeben. Umsätze als CSV importieren. |
| Hinweis auf eine Lücke | Zwischen zwei Kontoständen fehlen Umsätze. Eine Datei für diesen Zeitraum importieren. |

Bleibt ein Fehler bestehen, hilft der **Diagnosebericht** auf der Seite „Bankverbindung“. Er enthält Rückmeldecodes, Freigabeverfahren und Fähigkeiten des Bankservers, aber keine Kontonummern, Namen, Beträge oder Umsätze. Lies ihn durch, dann kannst du ihn zur Fehlersuche weitergeben, auch an Claude. Passwort, TAN, Kontoauszüge und die Datenbank gehören nicht dazu.
