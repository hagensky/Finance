// Alle Texte der Hilfe, nur hier gepflegt. Ein Test liest diese Datei und prüft drei Dinge:
//   - jede Seite im Menü hat ein Thema (`pages`),
//   - jedes „Dorthin“ (`to`) führt zu einer vorhandenen Seite, jeder Verweis (`see`) zu einem vorhandenen Thema,
//   - was *zwischen Sternchen* steht, gibt es in der Oberfläche genau so. Anderes, etwa auf den Seiten der Bank, steht in „Anführungszeichen“.
// Absätze sind Text oder { steps: […] } für eine Schrittfolge, { list: […] } für eine Aufzählung, { head: "…" } für eine Zwischenüberschrift.

export const GROUPS = ["Einrichten", "Im Alltag", "Auswerten und planen", "Sicherheit"];

export const TOPICS = [
  // --- Einrichten -------------------------------------------------------------------------------------
  { id: "erste-schritte", group: "Einrichten", title: "Die ersten Schritte", pages: [], words: "anfangen beginnen einrichten start neu checkliste demo rundgang",
    text: [
      "Du brauchst mindestens ein Konto und seine Umsätze. Alles andere ergibt sich daraus oder kann warten. Auf der *Übersicht* steht das alles als Checkliste. Was Finanzen selbst erkennt, ist dort schon abgehakt.",
      { steps: [
        "Umsätze hereinholen. Am schnellsten geht es mit einer Datei deiner Bank unter *Datei-Import*. Das Konto entsteht dabei von selbst.",
        "Weitere Konten auf demselben Weg ergänzen. Was keine Datei hat, zum Beispiel Bargeld, legst du unter *Konten* an.",
        "Kontostände vergleichen: Stimmt unter *Konten* jeder Betrag mit deiner Bank überein?",
        "Unter *Zuordnung prüfen* die Fragen beantworten, bei denen Finanzen unsicher ist.",
        "Unter *Verträge* bestätigen, was wirklich regelmäßig kommt. Danach ist der Forecast brauchbar.",
        "Eine Sicherung herunterladen und auf einem USB-Stick aufbewahren.",
      ] },
      "Den direkten Abruf bei der Bank kannst du später einrichten. Die Nummer dafür solltest du aber gleich beantragen, sie braucht zwei bis drei Wochen.",
      "Die Checkliste kannst du ausblenden. Unter *Einstellungen* holst du sie zurück.",
      "Zum Üben gibt es die Demo mit erfundenen Konten. Dort zeigt dir ein Rundgang in wenigen Minuten, wo was zu finden ist. Du startest ihn oben auf der Seite *Hilfe*.",
    ], to: [["", "Zur Übersicht"], ["import", "Zum Datei-Import"]], see: ["import", "konten", "registrierungsnummer", "sicherung"] },

  { id: "konten", group: "Einrichten", title: "Konten anlegen", pages: ["konten"], words: "girokonto tagesgeld kreditkarte depot kredit bargeld portemonnaie archivieren löschen gesamtvermögen alltagskonto iban",
    text: [
      "Konten entstehen beim ersten Datei-Import oder Bankabruf von selbst. Von Hand legst du nur an, wofür es beides nicht gibt.",
      { steps: [
        "Unter *Konten* auf *Konto anlegen* klicken.",
        "Name und Art wählen. Bei einem Bankkonto auch die *IBAN* eintragen, daran erkennt Finanzen spätere Dateien und Umbuchungen.",
        "Als *Anfangsbestand* eintragen, was an dem Tag unter *Stand am* auf dem Konto war.",
        "Speichern. Ab diesem Tag zählt jeder Umsatz dazu.",
      ] },
      { head: "Welche Art passt?" },
      { list: [
        "Girokonto und Bargeld: Von hier bezahlst du den Alltag. Lass *Alltagskonto* eingeschaltet, dann erscheint das Geld im Forecast.",
        "Tagesgeld und Sparkonto: Schalte *Alltagskonto* aus. Überweisungen dorthin zählen dann als Sparen.",
        "Kreditkarte: Trage die letzten vier Ziffern ein, damit Dateien zur richtigen Karte finden. Die monatliche Abrechnung vom Girokonto zählt nicht noch einmal als Ausgabe.",
        "Depot: Nach dem Speichern kannst du einzelne Wertpapiere erfassen. Der Gesamtwert allein genügt auch.",
        "Kredit: Trage die Restschuld als normalen Betrag ein, ohne Minus. Mit Zinssatz und Rate entsteht ein Tilgungsplan.",
      ] },
      "Ein geschlossenes Konto solltest du *Archivieren* statt löschen: Es verschwindet aus der Liste, seine Umsätze bleiben in den Auswertungen.",
    ], to: [["konten", "Zu den Konten"]], see: ["kontostand", "depot", "kredit", "umbuchungen"] },

  { id: "kontostand", group: "Einrichten", title: "Der Kontostand passt nicht", pages: [], words: "saldo stimmt nicht falsch lücke fehlen korrigieren eintragen bestätigen differenz",
    text: [
      "Finanzen speichert keinen Kontostand, sondern rechnet: von einem bekannten Stand aus, plus und minus aller Umsätze danach. Bekannte Stände kommen von der Bank, aus einer Datei oder von dir.",
      { steps: [
        "Unter *Konten* beim Konto auf *Kontostand* klicken.",
        "Betrag und Tag eintragen. Gemeint ist der Stand am Ende dieses Tages.",
        "*Übernehmen*. Unter *Bekannte Kontostände* siehst du, welche Stände schon hinterlegt sind, und kannst falsche löschen.",
      ] },
      { head: "Warum er abweichen kann" },
      { list: [
        "Es fehlen Umsätze. Dann erscheint ein Hinweis mit Zeitraum und Betrag. Importiere eine Datei für diesen Zeitraum, dann schließt sich die Lücke.",
        "Die Bank zeigt vorgemerkte Umsätze schon an. Finanzen zählt sie erst, wenn sie gebucht sind.",
        "Das Konto wurde von Hand mit einem falschen Anfangsbestand angelegt. Trage den heutigen Stand ein, er hat ab dann Vorrang.",
      ] },
    ], to: [["konten", "Zu den Konten"]], see: ["import", "konten"] },

  { id: "import", group: "Einrichten", title: "Umsätze aus einer Datei einlesen", pages: ["import"], words: "csv camt mt940 xml dkb export herunterladen hochladen kontoauszug doppelt rückgängig zurücknehmen spalten",
    text: [
      "Fast jede Bank bietet im Browser an, die Umsatzliste herunterzuladen. Am besten als CSV, auch CAMT.053 und MT940 gehen.",
      { steps: [
        "Bei der Bank anmelden, das Konto öffnen und einen Zeitraum wählen. Bei der DKB steht in der Umsatzliste „Export“ oder ein Symbol zum Herunterladen, dort CSV wählen.",
        "Die Datei unter *Datei-Import* in das Feld ziehen oder auswählen.",
        "Prüfen, ob das richtige Konto ausgewählt ist, und die Vorschau ansehen. Bei unbekannten Dateien ordnest du einmal die Spalten zu, das merkt sich Finanzen.",
        "Übernehmen.",
      ] },
      "Zeiträume dürfen sich überschneiden. Was schon da ist, wird erkannt und nicht doppelt gezählt.",
      "Mit der falschen Datei erwischt? Unter *Bisherige Importe und Abrufe* nimmst du jeden Import mit *Zurücknehmen* wieder heraus.",
      "Die heruntergeladene Datei ist nicht verschlüsselt. Lösche sie, wenn du sie nicht mehr brauchst.",
    ], to: [["import", "Zum Datei-Import"]], see: ["paypal-amazon", "bank", "kontostand"] },

  { id: "paypal-amazon", group: "Einrichten", title: "Was hinter PayPal und Amazon steckt", pages: [], words: "händler artikel bestellung einkauf zip bericht aktivitäten",
    text: [
      "Auf dem Kontoauszug steht oft nur PayPal oder Amazon. Mit einer Datei von dort zeigt Finanzen, bei wem oder was du gekauft hast, und ordnet es besser zu. Summen und Kontostände ändern sich dadurch nicht.",
      { head: "PayPal" },
      { steps: [
        "Im Browser bei PayPal anmelden und zu den Berichten gehen.",
        "Unter „Aktivitäten herunterladen“ Zeitraum und Format CSV wählen.",
        "Die fertige Datei unter *Datei-Import* ablegen.",
      ] },
      { head: "Amazon" },
      { steps: [
        "Unter „Mein Konto“ die eigenen Daten anfordern und dort „Meine Bestellungen“ wählen.",
        "Auf die E-Mail mit dem Link warten, das kann einige Tage dauern.",
        "Die ZIP-Datei unter *Datei-Import* ablegen, ohne sie zu entpacken.",
      ] },
      "Ist eine Zahlung nicht eindeutig, fragt Finanzen dich, welcher Umsatz dazugehört.",
    ], to: [["import", "Zum Datei-Import"]], see: ["import"] },

  { id: "bank", group: "Einrichten", title: "Bank verbinden und Umsätze abrufen", pages: ["bank"], words: "dkb fints hbci online-banking tan app freigabe passwort anmeldename abrufen sicher",
    text: [
      "Mit einer Verbindung holst du Umsätze und Kontostände per Knopfdruck, ohne Datei. Finanzen kann nur lesen. Überweisungen sind im Programm gesperrt.",
      { steps: [
        "Einmalig die Registrierungsnummer beantragen und eintragen.",
        "*Bank hinzufügen* und den Anmeldenamen eintragen, denselben wie im Online-Banking. Für die DKB ist alles andere voreingestellt.",
        "*Jetzt abrufen*, Passwort eingeben und wählen, ab wann du Umsätze möchtest.",
        "Beim ersten Mal das Freigabeverfahren wählen, falls gefragt, und in der Banking-App bestätigen. Mit einem TAN-Gerät erscheint ein Feld für die TAN.",
      ] },
      "Danach entstehen die Konten von selbst. Schon importierte Konten werden an der IBAN erkannt.",
      { list: [
        "Dein Passwort wird nie gespeichert. Es steht nur während des Abrufs im Arbeitsspeicher, auf Wunsch bis zum Beenden der Anwendung.",
        "Für mehr als 90 Tage verlangen Banken meist eine weitere Freigabe. Ältere Umsätze holst du besser mit einer Datei.",
        "Viele Sparkassen und Volksbanken funktionieren auch. Ihre Angaben trägst du unter *Erweitert: Zugangsdaten des FinTS-Servers* ein. Bietet deine Bank kein FinTS, bleibt der Datei-Import.",
      ] },
    ], to: [["bank", "Zur Bankverbindung"]], see: ["registrierungsnummer", "bank-probleme", "datenschutz"] },

  { id: "registrierungsnummer", group: "Einrichten", title: "Registrierungsnummer beantragen", pages: [], words: "produkt-id produktregistrierung fints deutsche kreditwirtschaft formular nummer",
    text: [
      "Deutsche Banken verlangen, dass sich jedes Programm mit einer Nummer ausweist. Sie kommt nicht von deiner Bank, sondern von der Deutschen Kreditwirtschaft, dem Zusammenschluss der Bankenverbände. Du beantragst sie einmal, kostenlos und auf deinen Namen. Sie gilt für alle Banken.",
      { steps: [
        "Auf fints.org im Bereich „Hersteller“ die Seite „Produktregistrierung“ öffnen und das Formular herunterladen.",
        "Ausfüllen. Der Produktname ist frei wählbar, zum Beispiel „Finanzen privat“. Als Hersteller trägst du dich selbst ein. Das Feld für die Registrierungsnummer bleibt leer.",
        "Das Formular so abschicken, wie es darin steht.",
        "Die Nummer kommt meist nach 10 bis 15 Werktagen. Trage sie unter *Bankverbindung* ein.",
      ] },
      "Bis dahin arbeitest du mit dem Datei-Import. Später abgerufene Umsätze werden damit abgeglichen, nichts steht doppelt da.",
    ], to: [["bank", "Zur Bankverbindung"], ["import", "Zum Datei-Import"]], see: ["bank", "import"] },

  { id: "bank-probleme", group: "Einrichten", title: "Wenn der Bankabruf nicht klappt", pages: [], words: "fehler abgelehnt gesperrt ungültig keine freigabe handywechsel diagnosebericht konto fehlt",
    text: [
      { list: [
        "Anmeldung abgelehnt: Prüfe erst im Browser, ob du dich bei der Bank anmelden kannst. Versuche es nicht mehrfach, sonst sperrt die Bank den Zugang.",
        "Registrierungsnummer unbekannt: Auf Tippfehler prüfen. Neue Nummern kennen die Banken manchmal erst nach einigen Tagen.",
        "Bankserver nicht erreichbar oder Verbindung nicht sicher: Die Meldung nennt den Grund. Oft steckt ein Virenschutz oder eine Firewall dahinter, manchmal eine Störung der Bank. Dann hilft es, später noch einmal abzurufen.",
        "Keine Freigabe in der App: Banking-App öffnen und nach offenen Aufträgen sehen. Nach einem Handywechsel hilft *Verfahren zurücksetzen*.",
        "Ein Konto fehlt: Die Bank gibt vielleicht nicht jedes Konto frei. Lies seine Umsätze als Datei ein.",
        "Hinweis auf eine Lücke: Zwischen zwei Kontoständen fehlen Umsätze. Eine Datei für diesen Zeitraum schließt sie.",
      ] },
      "Bleibt der Fehler, hilft der *Diagnosebericht* auf der Seite *Bankverbindung*. Er enthält nur technische Angaben, keine Kontonummern, Namen, Beträge oder Umsätze. Du kannst ihn zur Fehlersuche weitergeben. Passwort, TAN und Kontoauszüge gehören nie dazu.",
    ], to: [["bank", "Zur Bankverbindung"]], see: ["bank", "import"] },

  // --- Im Alltag --------------------------------------------------------------------------------------
  { id: "uebersicht", group: "Im Alltag", title: "Die Übersicht lesen", pages: [""], words: "dashboard startseite gesamtvermögen hinweise überschuss vorzeitraum",
    text: [
      "Oben stehen Hinweise, um die du dich kümmern solltest, darunter der heutige Stand und weiter unten deine Einnahmen und Ausgaben.",
      { list: [
        "*Gesamtvermögen*: alle Konten zusammen, abzüglich Schulden.",
        "Ausgaben im laufenden Monat: Liegt die Linie über der grauen, gibst du gerade mehr aus als sonst um diese Zeit.",
        "*Nächste 14 Tage*: was aus deinen Verträgen und geplanten Zahlungen erwartet wird. Bucht die Bank früher ab, etwa vor einem Feiertag, verschwindet der Termin mit dem nächsten Import oder Abruf.",
        "*Einnahmen und Ausgaben*: Zeitraum und Konten wählst du darüber. Ein Klick auf Monat, Kategorie oder Empfänger zeigt die Umsätze dahinter.",
      ] },
      "Der Überschuss kann positiv sein und das Girokonto trotzdem leerer werden, wenn du viel zurücklegst. Der Satz unter den Kennzahlen sagt dir, wohin das Geld gegangen ist.",
    ], to: [["", "Zur Übersicht"]], see: ["forecast", "auswertung"] },

  { id: "umsaetze", group: "Im Alltag", title: "Umsätze finden, erfassen und bearbeiten", pages: ["umsaetze"], words: "suchen filtern manuell von hand bargeld aufteilen splitten notiz mehrere nicht auswerten export",
    text: [
      "Ein Klick auf einen Umsatz öffnet alles, was dazu bekannt ist. Die Kategorie änderst du auch direkt in der Liste.",
      "Hat derselbe Empfänger weitere Umsätze mit anderer Kategorie, bietet Finanzen nach der Änderung an, sie mitzuziehen: nur die mit gleichem Zweck oder alle. *Rückgängig* holt den vorigen Stand zurück.",
      { head: "Bargeld oder etwas anderes von Hand erfassen" },
      { steps: ["*Umsatz erfassen* anklicken.", "Konto, Betrag, Datum und Empfänger eintragen. Die Kategorie kannst du offen lassen, dann sucht Finanzen eine passende.", "Speichern."] },
      { head: "Einen Einkauf aufteilen" },
      { steps: ["Den Umsatz öffnen und *Auf mehrere Kategorien aufteilen* wählen.", "Je Teil Kategorie und Betrag eintragen, bis die Summe aufgeht.", "Speichern. In den Auswertungen zählt jeder Teil bei seiner Kategorie."] },
      { head: "Viele auf einmal ändern" },
      "Die Kästchen links wählen Umsätze aus. Oben erscheint dann eine Leiste, mit der du Kategorie, Schlagwörter oder Steuer für alle gemeinsam setzt.",
      "*Nicht auswerten* nimmt einen Umsatz aus Einnahmen, Ausgaben und Forecast heraus. Für den Kontostand zählt er weiter. Das passt zum Beispiel, wenn du für eine Gruppe Geld auslegst und es zurückbekommst.",
    ], to: [["umsaetze", "Zu den Umsätzen"]], see: ["zuordnung", "wohin", "belege", "schlagwoerter-steuer"] },

  { id: "zuordnung", group: "Im Alltag", title: "Zuordnung prüfen: was Finanzen lernt", pages: ["pruefen"], words: "vorschlag zweifel lernen automatisch vorläufig immer so jedes mal fragen vergessen",
    text: [
      "Eindeutiges ordnet Finanzen selbst zu. Nur wenn es zweifelt, erscheint hier eine Frage. Zusammen stehen darin nur Umsätze mit demselben Empfänger und demselben Zweck. Bis zu deiner Antwort gilt der beste Vorschlag vorläufig, in der Liste steht dann „zu prüfen“.",
      { steps: [
        "Einen Vorschlag anklicken, mit *Andere Kategorie* selbst wählen oder eine neue anlegen. Es gehen auch die Tasten 1 bis 3, A und N.",
        "Passt nicht alles zusammen, vorher bei den übrigen den Haken wegnehmen. Der Rest bleibt als eigene Frage stehen.",
        "Unten festlegen, was beim nächsten Mal passieren soll.",
        "Vertippt? *Letzte Antwort zurücknehmen* stellt den vorigen Stand wieder her.",
      ] },
      { list: [
        "*Bei diesem Zweck*: gilt für diesen Empfänger, solange der Zweck gleich ist, etwa bei Versicherungen oder Privatpersonen.",
        "*Immer so*: für Empfänger, bei denen es keine Ausnahme gibt. Gilt auch bei anderem Zweck.",
        "*Je nach Umsatz*: für Empfänger, bei denen du schon Verschiedenes gewählt hast. Finanzen achtet auf Zweck und Betrag.",
        "*Nur diese Umsätze*: ein Einzelfall, aus dem nichts gelernt werden soll.",
        "*Jedes Mal fragen*: für Empfänger, bei denen es immer etwas anderes sein kann.",
      ] },
      "PayPal nennt den Händler nicht immer. Solche Umsätze stehen einzeln da. Liest du die Umsatzdatei von PayPal unter *Datei-Import* ein, erkennt Finanzen die Händler.",
      "Gelernt wird nur auf deinem Rechner. Unter *Was Finanzen gelernt hat* siehst du alles und kannst einzelne Einträge ändern oder vergessen lassen. Warum ein Umsatz so zugeordnet ist, steht am Umsatz selbst.",
    ], to: [["pruefen", "Zur Zuordnung"]], see: ["kategorien", "wohin"] },

  { id: "kategorien", group: "Im Alltag", title: "Kategorien und Regeln", pages: ["kategorien"], words: "unterkategorie hauptkategorie anlegen umbenennen löschen automatisch neue kategorie rang",
    text: [
      "Kategorien haben zwei Ebenen: Hauptkategorien wie „Wohnen“ und Unterkategorien wie „Miete“. Du kannst alle umbenennen, verschieben, löschen und eigene anlegen.",
      { head: "Wann brauche ich eine Regel?" },
      "Selten. Finanzen lernt aus deinen Zuordnungen von selbst. Eine Regel lohnt sich, wenn etwas immer gelten soll oder wenn auch Schlagwort und Steuer automatisch gesetzt werden sollen.",
      { steps: [
        "Neben der Überschrift *Regeln* auf *Regel* klicken.",
        "Festlegen, woran die Umsätze zu erkennen sind, zum Beispiel an einem Wort im Empfänger.",
        "Kategorie, Schlagwort oder Steuer wählen. Die Vorschau zeigt, welche Umsätze betroffen sind.",
      ] },
      "Eigene Regeln gehen immer vor. Was du von Hand zugeordnet hast, ändern sie nicht.",
      { head: "Kategorien, die von selbst entstehen" },
      "Gibt es für mehrere ähnliche Umsätze keine passende Kategorie, legt Finanzen eine gebräuchliche an, zum Beispiel „Fahrrad“ unter „Mobilität“. Auf der Übersicht erscheint dann ein Hinweis mit *Rückgängig*. In den Einstellungen kannst du festlegen, dass Finanzen immer erst fragt.",
    ], to: [["kategorien", "Zu Kategorien und Regeln"], ["einstellungen", "Zu den Einstellungen"]], see: ["zuordnung", "wohin", "schlagwoerter-steuer"] },

  { id: "wohin", group: "Im Alltag", title: "Wo ordne ich … ein?", pages: [], words: "aktien verkauf wertpapiere dividende sanierung vermietete wohnung vermietung weiterbildung fortbildung erstattung rückzahlung freunde kaution bargeld abheben geldautomat kreditkarte selbständig",
    text: [
      { list: [
        "Aktien oder Fonds verkauft: *Sparen & Anlegen*. Das Geld gehörte dir schon vorher, es ist keine Einnahme. Willst du den Gewinn sehen, teile den Umsatz auf und gib dem Gewinn eine eigene Einnahmen-Kategorie. Denk daran, dass auch der Depotwert sinken muss.",
        "Aktien oder Fonds gekauft, Sparplan: ebenfalls *Sparen & Anlegen*.",
        "Dividenden und Zinsen: *Zinsen & Dividenden*.",
        "Sanierung einer vermieteten Wohnung: „Sanierung & Reparaturen“ unter „Vermietung“, bei Steuer *Vermietung*. Mit einem Schlagwort wie „Sanierung 2026“ siehst du die Gesamtkosten. „Handwerkerleistungen“ gilt nur für die eigene Wohnung.",
        "Berufliche Weiterbildung als Angestellter: „Weiterbildung & Bücher“, bei Steuer *Werbungskosten & Arbeitsmittel*. Für die Selbständigkeit: „Weiterbildung“ unter „Selbständigkeit“, bei Steuer *Betriebsausgaben (Selbständigkeit)*.",
        "Geld zurück für eine Rücksendung: dieselbe Kategorie wie der Kauf. So zählt nur, was du wirklich ausgegeben hast.",
        "Freunde zahlen ihren Anteil zurück: ebenfalls die Kategorie der ursprünglichen Ausgabe, zum Beispiel „Restaurants & Cafés“.",
        "Erstattung von Arbeitgeber oder Versicherung: die Kategorie der Ausgabe, wenn sie dazu passt, sonst „Erstattungen“.",
        "Bargeld abgehoben: *Umbuchung*, wenn du ein Bargeldkonto führst. Sonst „Bargeld“ als Ausgabe.",
        "Abrechnung der Kreditkarte: Stehen die einzelnen Kartenumsätze auch in Finanzen, nimm *Kreditkartenabrechnung*, damit kein Einkauf doppelt zählt. Führst du die Karte hier nicht, wähle eine Ausgaben-Kategorie.",
        "Kaution bezahlt oder zurückbekommen: *Umbuchung* oder *Nicht auswerten*, denn das Geld gehört weiter dir.",
      ] },
      "Finanzen sammelt nur und bewertet nichts steuerlich. Im Zweifel hilft eine Steuerberatung.",
    ], to: [["umsaetze", "Zu den Umsätzen"], ["pruefen", "Zur Zuordnung"]], see: ["umbuchungen", "schlagwoerter-steuer", "umsaetze"] },

  { id: "umbuchungen", group: "Im Alltag", title: "Umbuchungen zwischen eigenen Konten", pages: [], words: "überweisung eigenes konto tagesgeld sparen kreditkarte zählt nicht doppelt",
    text: [
      "Überweist du Geld vom Girokonto aufs Tagesgeld, bist du weder ärmer noch reicher. Solche Umsätze zählen deshalb weder als Einnahme noch als Ausgabe.",
      "Sind beide Konten in Finanzen, wird das meist von selbst erkannt und verknüpft. Hilfreich ist, wenn bei jedem Konto die IBAN eingetragen ist.",
      { head: "Wenn eine Umbuchung nicht erkannt wird" },
      { steps: ["Den Umsatz öffnen.", "Als Kategorie *Umbuchung* wählen, für Rücklagen und Geldanlage *Sparen & Anlegen*, für die Abrechnung der Karte *Kreditkartenabrechnung*.", "Auf dem anderen Konto genauso verfahren, falls der Umsatz dort auch steht."] },
    ], to: [["umsaetze", "Zu den Umsätzen", { kind: "transfer", period: "all" }]], see: ["wohin", "konten"] },

  { id: "schlagwoerter-steuer", group: "Im Alltag", title: "Schlagwörter und Steuer", pages: [], words: "tag urlaub projekt steuererklärung werbungskosten handwerker spenden merker jahresliste drucken",
    text: [
      "Schlagwörter fassen zusammen, was in verschiedenen Kategorien liegt: Ein Urlaub besteht aus Hotel, Restaurant und Bahn. Trage am Umsatz zum Beispiel „Urlaub 2026“ ein. Die Summe steht unter *Auswertung* bei *Schlagwörter*.",
      "Bei *Steuer* markierst du, was in die Steuererklärung gehört, bei Bedarf nur einen Teil des Betrags. Unter *Auswertung* bei *Steuer* entsteht daraus eine Jahresliste zum Drucken oder als CSV.",
      { list: [
        "Mehrere Umsätze auf einmal: links ankreuzen, dann *Schlagwörter und Steuer*.",
        "Automatisch für die Zukunft: eine Regel unter *Kategorien & Regeln*.",
        "Der Merker sammelt nur. Ob etwas absetzbar ist, prüft Finanzen nicht.",
      ] },
    ], to: [["auswertung", "Zur Auswertung"], ["umsaetze", "Zu den Umsätzen"]], see: ["belege", "wohin", "kategorien"] },

  { id: "belege", group: "Im Alltag", title: "Belege anhängen", pages: [], words: "rechnung quittung pdf foto garantie anhang",
    text: [
      { steps: ["Den Umsatz öffnen.", "Bei *Belege* auf *Beleg anhängen* klicken oder PDF und Fotos hineinziehen.", "Ein Klick auf den Beleg zeigt ihn an."] },
      "Belege liegen verschlüsselt in der Datenbank und sind in jeder Sicherung enthalten. Die ursprüngliche Datei brauchst du dafür nicht mehr. Unter *Umsätze* filterst du mit *Mit Beleg* und *Ohne Beleg*.",
    ], to: [["umsaetze", "Zu den Umsätzen"]], see: ["schlagwoerter-steuer", "sicherung"] },

  // --- Auswerten und planen ---------------------------------------------------------------------------
  { id: "auswertung", group: "Auswerten und planen", title: "Die Auswertung verstehen", pages: ["auswertung"], words: "monate jahresvergleich tabelle vorjahr sparquote überschuss durchschnitt",
    text: [
      { list: [
        "*Monate*: alle Kategorien über die Zeit. Ein Klick auf eine Zeile zeigt ihren Verlauf, ein Klick auf einen Betrag die Umsätze dahinter.",
        "*Jahresvergleich*: ein Jahr gegen das Vorjahr, mit den größten Veränderungen. Im laufenden Jahr werden nur gleiche Zeiträume verglichen.",
        "*Schlagwörter*: was ein Urlaub oder Projekt insgesamt gekostet hat.",
        "*Steuer*: die Jahresliste für die Steuererklärung.",
      ] },
      "Der Überschuss ist, was von den Einnahmen nach allen Ausgaben übrig bleibt, auch wenn du es gespart hast. Die Sparquote drückt ihn als Anteil der Einnahmen aus: 300 € Überschuss bei 3.000 € Einnahmen sind 10 %.",
      "Sieht eine Zahl seltsam aus, liegt es meist an einer Umbuchung, die als Einnahme oder Ausgabe zählt. Klicke auf den Betrag und sieh nach.",
    ], to: [["auswertung", "Zur Auswertung"]], see: ["umbuchungen", "schlagwoerter-steuer"] },

  { id: "mein-plan", group: "Auswerten und planen", title: "Mein Plan", pages: ["plan"], words: "berater strategie notgroschen rücklage schulden kredit zuerst sondertilgung topf woche dauerauftrag vermögen zehn jahre rente ruhestand entscheidung",
    text: [
      "Mein Plan sieht sich deinen ganzen Haushalt auf einmal an, wie es ein Finanzberater tun würde: Wie sicher stehst du da, was ist als Nächstes dran, und was wird daraus? Er braucht sechs volle Monate mit Einnahmen und Ausgaben.",
      { steps: [
        "Beantworte die Fragen am Anfang. Wie viel Geld nur für Notfälle da ist, kann Finanzen nicht wissen. *Antworten ändern* findest du später bei der Rücklage.",
        "Sieh dir die fünf Punkte an. Ein Klick zeigt bei jedem die Rechnung dahinter.",
        "Entscheide der Reihe nach. *So machen* nimmt einen Vorschlag an, daneben steht, wie du ihn ablehnst. Beides lässt sich zurücknehmen.",
        "Richte ein, was bei deiner Bank zu tun ist, zum Beispiel den Dauerauftrag. Finanzen überweist nichts, sieht aber an den Umsätzen, ob es läuft.",
      ] },
      { head: "In welcher Reihenfolge" },
      "Zuerst ein Minus auf dem Konto ausgleichen, dann die Rücklage füllen, dann Ziele der nächsten zwölf Monate, dann Kredite, deren Zinsen mehr kosten, als Gespartes bringt, dann die übrigen Ziele und zuletzt das Depot. Kredite mit Zinsbindung bleiben außen vor, weil die Bank für vorzeitiges Tilgen viel verlangen kann. Was du schon regelmäßig ins Depot zahlst, läuft weiter.",
      { head: "Der Topf für freie Wünsche" },
      "Statt vieler Budgets gibt es eine Zahl für alles, was unter Sparpotenzial als verzichtbar gilt. Vorgeschlagen wird der Schnitt deiner sechs ruhigeren Monate, den hast du also schon geschafft. Die Übersicht zeigt, was *Diese Woche frei* ist. Bezahlst du etwas aus einem Sparziel, etwa die Reise, nimm es mit *Zählt nicht* heraus.",
      { head: "Woher der Wert in zehn Jahren kommt" },
      "Finanzen rechnet mit deinen heutigen Einnahmen und Preisen Monat für Monat weiter, einmal wie bisher und einmal mit deinen Entscheidungen. Offene Vorschläge sind eingerechnet, abgelehnte nicht. Den Wertzuwachs im Depot kennt niemand, du stellst ihn mit *Annahmen ändern* selbst ein. Sehr große Beträge, die nur einmal vorkamen, etwa ein Autokauf oder ein Erbe, zählen nicht zum typischen Monat. Es ist eine Rechnung, keine Vorhersage und keine Anlageberatung.",
      "Einmal im Vierteljahr erinnert dich die Übersicht an einen kurzen Blick auf den Plan.",
    ], to: [["plan", "Zu meinem Plan"], ["sparziele", "Zu den Sparzielen"]], see: ["sparpotenzial", "sparziele", "kredit"] },

  { id: "sparpotenzial", group: "Auswerten und planen", title: "Sparpotenzial nutzen", pages: ["sparpotenzial"], words: "sparen verschwenden trend mehr weniger teurer häufiger verzichtbar nötig abos kündigen vormerken",
    text: [
      "Oben steht, was dir im Monat bleibt und warum es mehr oder weniger ist als vor einem Jahr. Blaue Balken sind gut für dich, orange kosten dich mehr. Ein Klick auf eine Zeile zeigt den Verlauf und woran es liegt: an einem neuen Empfänger, an mehr Einkäufen oder an höheren Preisen.",
      { steps: [
        "Unter *Was kannst du tun?* stehen höchstens drei Vorschläge, das Wichtigste zuerst. Vormerken genügt, den Betrag kannst du ändern.",
        "Was so bleiben soll, blendest du mit *Passt so* aus, bis sich daran etwas ändert.",
        "Unter *Dranbleiben* siehst du jeden Monat, ob es geklappt hat und was es gebracht hat.",
      ] },
      { head: "Wann etwas ein Trend ist" },
      "Ausgaben schwanken immer. Finanzen spricht erst von einem Trend, wenn die Veränderung größer ist als dein übliches Auf und Ab und auch gegenüber denselben Monaten im Vorjahr besteht. Dafür braucht es mindestens neun volle Monate. Ein einzelner teurer Einkauf ist kein Trend, er steht als *einmalig* dabei. Eine kleine Unsicherheit bleibt: Der Beginn ist geschätzt, und ab und zu ist es doch nur Zufall.",
      { head: "Woher die Vorschläge kommen" },
      "Aus deinen eigenen Zahlen, nicht aus Empfehlungen anderer. Bei gestiegenen Ausgaben ist es der halbe Weg zurück, bei Verzichtbarem der Schnitt deiner sechs günstigeren Monate. Was verzichtbar ist, legst du unter *Nötig oder verzichtbar?* fest. Kündigen musst du selbst beim Anbieter. Finanzen merkt, wenn nichts mehr abgebucht wird.",
    ], to: [["sparpotenzial", "Zum Sparpotenzial"]], see: ["mein-plan", "vertraege", "forecast"] },

  { id: "forecast", group: "Auswerten und planen", title: "Den Forecast verstehen", pages: ["forecast"], words: "prognose vorhersage zukunft bandbreite warnschwelle was wäre wenn saisonal geplante zahlung bergab alltagskonten",
    text: [
      "Der Forecast rechnet weiter, wie es bisher lief. Er kennt drei Zutaten:",
      { list: [
        "Verträge und Gehalt: an ihrem erwarteten Termin.",
        "Geplante und saisonale Zahlungen: was du einträgst oder bestätigst, zum Beispiel Urlaub oder Weihnachten.",
        "Alles andere: als typischer Monat, gleichmäßig verteilt. Einzelne ungewöhnlich teure Monate bleiben außen vor.",
      ] },
      { head: "Warum geht es bergab, obwohl ich Überschuss habe?" },
      "Die Ansicht *Alltagskonten* zeigt nur das Geld, von dem du lebst. Was du aufs Tagesgeld oder ins Depot überweist, fehlt dort, gehört dir aber weiter. Mit *Gesamtvermögen* siehst du alles zusammen. *So kommt die Veränderung zustande* zeigt die Rechnung dahinter.",
      { head: "Die helle Fläche" },
      "Niemand gibt jeden Monat gleich viel aus. In etwa 8 von 10 Fällen liegt der Verlauf innerhalb der Fläche. Je weiter in der Zukunft, desto breiter wird sie.",
      { head: "Ausprobieren" },
      "Unter *Was wäre, wenn …* spielst du Annahmen durch: mehr oder weniger ausgeben, eine zusätzliche Rate, steigende Kurse. Gespeichert wird davon nichts. Eine feste Absicht trägst du mit *Zahlung einplanen* ein.",
      { head: "Schon bezahlt und trotzdem noch da?" },
      "Der Forecast kennt nur, was unter *Umsätze* steht. Vorgemerkte Umsätze lässt der Import aus, weil sie sich noch ändern können. Bis zur Buchung bleibt die Zahlung deshalb als Termin stehen. Steht sie schon unter *Umsätze* und der Termin bleibt trotzdem, ging sie wahrscheinlich an einen anderen Namen oder der Betrag weicht stark ab. Bei selbst angelegten Verträgen hilft dann *Umsätze erkennen an*.",
    ], to: [["forecast", "Zum Forecast"], ["vertraege", "Zu den Verträgen"]], see: ["vertraege", "sparziele", "einstellungen"] },

  { id: "vertraege", group: "Auswerten und planen", title: "Verträge und regelmäßige Zahlungen", pages: ["vertraege"], words: "abo miete gehalt kündigungsfrist erinnerung preisänderung dauerauftrag lastschrift turnus",
    text: [
      "Finanzen erkennt, was regelmäßig kommt und geht: Miete, Gehalt, Versicherungen, Abos. Diese Zahlungen bilden das Gerüst des Forecasts.",
      { steps: [
        "Unter *Neu erkannt* bestätigen, was stimmt. *Kein Vertrag* nimmt eine Zahlung heraus, die nur zufällig regelmäßig aussieht.",
        "Was fehlt, mit *Vertrag anlegen* ergänzen, zum Beispiel eine jährliche Versicherung.",
        "Bei Verträgen mit Kündigungsfrist *Kündbar bis* eintragen. Die Übersicht erinnert dich 45 Tage vorher.",
      ] },
      "Ändert sich der Preis, erscheint auf der Übersicht ein Hinweis. Kommt länger keine Zahlung, gilt der Vertrag als beendet.",
    ], to: [["vertraege", "Zu den Verträgen"]], see: ["forecast", "sparpotenzial"] },

  { id: "budgets", group: "Auswerten und planen", title: "Budgets festlegen", pages: ["budgets"], words: "obergrenze limit monat ausgeben grenze",
    text: [
      "Ein Budget ist eine Obergrenze, die du dir für eine Kategorie im Monat setzt. Finanzen zeigt, wie viel davon verbraucht ist. Gesperrt wird nichts.",
      { steps: ["*Budget festlegen* anklicken.", "Kategorie wählen. Eine Hauptkategorie schließt ihre Unterkategorien ein.", "Den Betrag eintragen. Der bisherige Durchschnitt steht dabei."] },
      "Der senkrechte Strich im Balken zeigt, wie weit der Monat ist. Reicht der Balken darüber hinaus, bist du schneller als geplant.",
      "Fang mit ein oder zwei Kategorien an, über die du wirklich entscheiden kannst, etwa Restaurants. Für die Miete bringt ein Budget nichts.",
    ], to: [["budgets", "Zu den Budgets"]], see: ["sparpotenzial", "kategorien"] },

  { id: "sparziele", group: "Auswerten und planen", title: "Sparziele", pages: ["sparziele"], words: "notgroschen urlaub rate termin rücklage",
    text: [
      "Ein Sparziel verbindet einen Betrag mit dem Konto, auf dem das Geld liegt. Der Stand kommt direkt von dort, du musst nichts nachtragen.",
      { steps: ["*Sparziel anlegen*.", "Eintragen, wofür, wie viel und auf Wunsch bis wann.", "Das Konto wählen, am besten eines, das nur zum Sparen dient."] },
      "Mit einem Termin siehst du, wie viel du im Monat zurücklegen musst und ob es nach dem Forecast reicht. Liegen mehrere Ziele auf einem Konto, werden sie der Reihe nach gefüllt. Die Reihenfolge änderst du mit den Pfeilen.",
    ], to: [["sparziele", "Zu den Sparzielen"]], see: ["mein-plan", "forecast", "konten"] },

  { id: "depot", group: "Auswerten und planen", title: "Depot führen", pages: ["depot"], words: "aktien fonds etf wertpapiere kurs gewinn verlust kaufwert isin",
    text: [
      "Meldet deine Bank beim Abruf die einzelnen Wertpapiere, erscheinen sie hier von selbst. Sonst trägst du sie ein:",
      { steps: ["*Bestand erfassen* anklicken.", "Für einen Tag alle Positionen mit Stückzahl und Kurs eintragen. Ihre Summe wird der Depotwert.", "Auf Wunsch den *Kaufwert* ergänzen, also was du für die Position insgesamt bezahlt hast. Dann siehst du Gewinn oder Verlust."] },
      "Aktuelle Kurse holt Finanzen nicht aus dem Internet, denn dabei würde nach außen sichtbar, was du besitzt. Trage den Bestand ab und zu neu ein, zum Beispiel einmal im Monat. Frühere Tage bleiben für den Verlauf erhalten.",
    ], to: [["konten", "Zu den Konten"]], see: ["wohin", "konten"] },

  { id: "kredit", group: "Auswerten und planen", title: "Kredit und Tilgungsplan", pages: ["kredit"], words: "darlehen baufinanzierung hypothek restschuld zins sondertilgung zinsbindung rate anschlussfinanzierung",
    text: [
      "Mit Restschuld, Zinssatz und Rate berechnet Finanzen, wann der Kredit abbezahlt ist und wie viel Zinsen noch anfallen.",
      { steps: ["Unter *Konten* ein Konto der Art „Kredit“ anlegen und die heutige Restschuld eintragen.", "Auf der Seite des Kredits Sollzins und Rate eintragen. Den *Sollzins im Jahr* findest du im Vertrag, der effektive Jahreszins ist etwas anderes.", "Auf Wunsch das Ende der Zinsbindung ergänzen."] },
      "Unter *Was wäre, wenn …* probierst du aus, was eine Sondertilgung bringt oder wie sich ein anderer Zins nach der Zinsbindung auswirkt.",
      "Die Rate vom Girokonto zählt als Ausgabe unter „Kreditraten & Zinsen“ oder „Baufinanzierung“. Die Restschuld sinkt nach dem Plan von selbst. Bestätige sie einmal im Jahr mit dem Kontoauszug des Kredits.",
    ], to: [["konten", "Zu den Konten"]], see: ["mein-plan", "konten", "forecast"] },

  // --- Sicherheit -------------------------------------------------------------------------------------
  { id: "sicherung", group: "Sicherheit", title: "Sichern, wiederherstellen, umziehen", pages: [], early: true, words: "backup einspielen neuer rechner umzug usb-stick wiederherstellen zurücksetzen älterer stand",
    text: [
      "Vor jedem Import und Bankabruf sichert Finanzen von selbst, aber auf demselben Rechner. Geht der kaputt, hilft nur eine Kopie an einem anderen Ort.",
      { head: "Eine Sicherung mitnehmen" },
      { steps: ["Unter *Einstellungen* bei *Sicherungen* auf *Jetzt sichern* klicken.", "Die Sicherung *Herunterladen* und auf einen USB-Stick kopieren. Sie ist verschlüsselt und enthält alles, auch Belege."] },
      { head: "Einen älteren Stand zurückholen" },
      { steps: ["An derselben Stelle *Sicherung einspielen* wählen, aus der Liste oder aus einer Datei.", "Das Passwort eingeben, das damals galt. Der Wiederherstellungsschlüssel geht auch."] },
      "Der jetzige Stand wird vorher gesichert, du kannst also wieder zurück.",
      { head: "Auf einen neuen Rechner umziehen" },
      { steps: ["Auf dem alten Rechner eine Sicherung herunterladen.", "Finanzen auf dem neuen Rechner installieren.", "Beim ersten Start *Ich habe schon eine Sicherung* wählen, die Datei angeben und das bisherige Passwort eingeben."] },
      "Die Dateien haben die Endung „.sicherung“. Kopiere immer sie und nicht einzelne Dateien aus dem Programmordner.",
    ], to: [["einstellungen", "Zu den Einstellungen"]], see: ["passwort", "datenschutz"] },

  { id: "passwort", group: "Sicherheit", title: "Passwort vergessen", pages: [], early: true, words: "wiederherstellungsschlüssel anmelden zurücksetzen verloren ändern login",
    text: [
      "Mit dem Wiederherstellungsschlüssel setzt du ein neues Passwort. Du hast ihn beim Einrichten ausgedruckt oder gespeichert. Er besteht aus acht Gruppen mit je vier Zeichen.",
      { steps: ["Auf der Anmeldeseite *Passwort vergessen?* wählen.", "Den Wiederherstellungsschlüssel eintippen.", "Ein neues Passwort festlegen."] },
      "Fehlt auch der Schlüssel, kommt niemand mehr an die Daten. Dann bleibt nur ein neuer Anfang oder eine ältere Sicherung, deren Passwort du noch weißt.",
      { head: "Solange du noch angemeldet bist" },
      "Unter *Einstellungen* kannst du das Passwort ändern und einen neuen Wiederherstellungsschlüssel erzeugen, falls der alte verloren ging oder in falsche Hände geraten ist. Ältere Sicherungen behalten ihr damaliges Passwort.",
    ], to: [["einstellungen", "Zu den Einstellungen"]], see: ["sicherung"] },

  { id: "einstellungen", group: "Sicherheit", title: "Einstellungen", pages: ["einstellungen"], words: "dunkel hell darstellung warnschwelle passwort ändern demo version",
    text: [
      { list: [
        "*Darstellung*: hell, dunkel oder wie dein Rechner.",
        "*Warnschwelle im Forecast*: Fällt das Geld auf den Alltagskonten voraussichtlich unter diesen Betrag, warnt dich der Forecast. Ein guter Wert ist, was du als Puffer auf dem Girokonto haben möchtest.",
        "*Neue Kategorien*: ob Finanzen fehlende Kategorien selbst anlegt oder erst fragt.",
        "*Erste Schritte*: die Checkliste auf der Übersicht zeigen oder ausblenden.",
        "*Passwort ändern* und *Wiederherstellungsschlüssel*: Den Schlüssel kann niemand nachträglich anzeigen, nur durch einen neuen ersetzen.",
        "*Sicherungen*: herunterladen und einspielen.",
        "*Demo*: alles mit erfundenen Daten ausprobieren, getrennt von deinen eigenen.",
      ] },
    ], to: [["einstellungen", "Zu den Einstellungen"]], see: ["sicherung", "passwort", "datenschutz"] },

  { id: "datenschutz", group: "Sicherheit", title: "Wo meine Daten sind und wer sie sieht", pages: [], words: "verschlüsselung cloud internet server sicherheit festplatte claude beenden",
    text: [
      "Finanzen läuft im Browser, aber nur auf deinem Rechner. Aus dem Internet ist es nicht erreichbar, und es lädt nichts von fremden Servern nach. Die einzige Verbindung nach außen ist der Bankabruf, direkt zu deiner Bank.",
      { list: [
        "Datenbank, Belege und Sicherungen sind verschlüsselt. Nach jedem Start sind sie gesperrt, bis du dich anmeldest.",
        "Heruntergeladene Kontoauszüge und exportierte CSV-Dateien sind nicht verschlüsselt. Lösche sie, wenn du sie nicht mehr brauchst.",
        "Gegen Schadsoftware auf dem laufenden Rechner hilft die Verschlüsselung nicht. Halte ihn aktuell und melde dich ab, wenn andere ihn benutzen.",
      ] },
      "Wo die Daten liegen, steht unter *Einstellungen* bei *Über diese Anwendung*.",
    ], to: [["einstellungen", "Zu den Einstellungen"]], see: ["sicherung", "bank"] },
];

// Kurze Erklärungen für das kleine „i“ neben einem Begriff.
export const TERMS = {
  ueberschuss: ["Überschuss", "Einnahmen minus Ausgaben. Geld, das du auf ein Sparkonto oder ins Depot überweist, ist keine Ausgabe und bleibt darin enthalten."],
  sparquote: ["Sparquote", "Der Überschuss als Anteil der Einnahmen. Beispiel: Von 3.000 € bleiben 300 € übrig, das sind 10 %."],
  bandbreite: ["Bandbreite", "Niemand gibt jeden Monat gleich viel aus. In etwa 8 von 10 Fällen liegt der Verlauf in der hellen Fläche. Je weiter in der Zukunft, desto breiter wird sie."],
  alltagskonten: ["Alltagskonten", "Die Konten, von denen du laufende Ausgaben bezahlst. Was du von dort aufs Sparkonto überweist, fehlt hier, gehört dir aber weiter. Welche dazuzählen, legst du beim Konto fest."],
  warnschwelle: ["Warnschwelle", "Dein Mindestpolster. Fällt das Geld auf den Alltagskonten im Forecast unter diesen Betrag, erscheint eine Warnung mit Datum."],
  umbuchung: ["Umbuchung", "Geld, das nur zwischen deinen eigenen Konten wandert. Es zählt weder als Einnahme noch als Ausgabe."],
  frei: ["Frei verfügbar", "Regelmäßige Einnahmen minus feste Ausgaben und regelmäßiges Sparen. Davon bezahlst du alles, was schwankt: Einkäufe, Tanken, Freizeit."],
  kaufwert: ["Kaufwert", "Was du für deine Wertpapiere insgesamt bezahlt hast. Der Unterschied zum heutigen Wert ist dein Gewinn oder Verlust."],
  zinsbindung: ["Zinsbindung", "So lange gilt der vereinbarte Zinssatz. Danach verhandelst du für den Rest neu, dann kann die Rate steigen oder sinken."],
  topf: ["Freie Wünsche", "Alles, was unter „Nötig oder verzichtbar?“ als verzichtbar gilt, ohne Verträge. Was aus einem Sparziel bezahlt ist, etwa eine Reise, nimmst du mit „Zählt nicht“ heraus."],
  verzichtbar: ["Verzichtbar", "Ausgaben, über die du frei entscheiden kannst, etwa Restaurants. Das ist kein Urteil. Es hilft nur zu sehen, wo Spielraum ist."],
};

// Checkliste „Erste Schritte“: [Titel, Erklärung, Seite, Hilfethema]. Was erledigt ist, weiß services/first_steps.py.
export const FIRST_STEPS = {
  recovery: ["Wiederherstellungsschlüssel aufbewahrt", "Ausgedruckt oder im Passwortmanager, nicht nur auf diesem Rechner.", "einstellungen", "passwort"],
  account: ["Erstes Konto angelegt", "Es entsteht beim Import von selbst, oder du legst es von Hand an.", "konten", "konten"],
  transactions: ["Umsätze importiert oder abgerufen", "Am schnellsten mit einer Datei deiner Bank.", "import", "import"],
  balance: ["Kontostand geprüft", "Vergleiche jeden Betrag mit dem, was deine Bank anzeigt.", "konten", "kontostand"],
  categories: ["Kategorien durchgesehen", "Beantworte die offenen Fragen und sieh nach, ob dir Kategorien fehlen.", "pruefen", "zuordnung"],
  contracts: ["Verträge geprüft", "Bestätige, was regelmäßig kommt. Darauf baut der Forecast auf.", "vertraege", "vertraege"],
  backup: ["Sicherung heruntergeladen", "Und auf einen USB-Stick gelegt, falls der Rechner kaputtgeht.", "einstellungen", "sicherung"],
  plan: ["Budget oder Sparziel festgelegt", "Wenn du dir etwas vornehmen möchtest.", "budgets", "budgets"],
  bank: ["Bank verbunden", "Die Nummer dafür braucht zwei bis drei Wochen, beantrage sie am besten gleich.", "bank", "registrierungsnummer"],
};
