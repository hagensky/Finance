# Bankanbindung

Der Abruf nutzt FinTS, die offene Schnittstelle deutscher Banken. Die Verbindung geht direkt vom eigenen Rechner zur Bank, ohne Dienstleister dazwischen.

**Die Anleitung steht in der Anwendung** unter „Hilfe“: „Registrierungsnummer beantragen“, „Bank verbinden und Umsätze abrufen“ und „Wenn der Bankabruf nicht klappt“. Hier stehen nur Hintergründe.

> **Stand der Prüfung:** Der Ablauf ist gegen einen simulierten FinTS-Server getestet, nicht gegen die echte DKB. Das ist Absicht, denn bei der Entwicklung sollte es keinen Zugang zum Online-Banking geben. Beim ersten echten Abruf kann also noch etwas nachzubessern sein.

## Registrierungsnummer

Banken verlangen, dass sich jedes FinTS-Programm mit einer Nummer ausweist, auch „Produkt-ID“ genannt. Es gibt sie kostenlos bei der Deutschen Kreditwirtschaft über das Formular auf [fints.org](https://www.fints.org/de/hersteller/produktregistrierung), in der Regel 10 bis 15 Werktage nach Eingang. Sie gilt für alle Banken.

## Was zur DKB bekannt ist

- Bankleitzahl (12030000) und Serveradresse (`https://fints.dkb.de/fints`) sind voreingestellt, die Kunden-ID bleibt leer.
- Laut Berichten im Netz liefert die DKB Visa-Karten seit der Umstellung im November 2024 auch über FinTS. Falls eine Karte nicht erscheint, hilft der CSV-Import.
- Für mehr als 90 Tage verlangen Banken meist eine zusätzliche Freigabe, und sehr alte Umsätze liefern sie oft gar nicht. Für die Vergangenheit ist der CSV-Import meist der bessere Weg.

## Was mit den Zugangsdaten geschieht

- Das Passwort steht nur während des Abrufs im Arbeitsspeicher, auf Wunsch bis zum Beenden der Anwendung. Es wird nicht gespeichert und nicht protokolliert.
- Gespeichert werden Anmeldename, Freigabeverfahren und der technische Verbindungszustand, alles in der verschlüsselten Datenbank auf dem eigenen Rechner.
- Erlaubt sind nur Kontoliste, Kontostand, Umsätze und Depotbestand. Jeder andere Auftrag wird vor dem Senden abgelehnt.
- Ob wirklich der Server der Bank antwortet, wird vor jeder Übertragung geprüft. Unter Windows gelten dafür dieselben Zertifikate wie im Browser.
- Eine abgelehnte Anmeldung wird nicht wiederholt. Nach mehreren Fehlversuchen sperrt die Bank sonst den Zugang.

## Fehlersuche ohne Preisgabe von Daten

Der **Diagnosebericht** auf der Seite „Bankverbindung“ enthält Rückmeldecodes, Freigabeverfahren und Fähigkeiten des Bankservers und bei Verbindungsproblemen deren Ursache, aber keine Kontonummern, Namen, Beträge oder Umsätze. Er genügt zur Fehlersuche, auch durch Claude. Passwort, TAN, Kontoauszüge und die Datenbank gehören nicht dazu.
