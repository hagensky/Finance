"""Standardkategorien und Schlagworte für die automatische Zuordnung."""

from __future__ import annotations

from sqlcipher3 import dbapi2 as sqlite3

# (slug, Name, [(slug, Name), …])
INCOME = [
    ("income", "Einnahmen", [
        ("salary", "Gehalt"),
        ("side_income", "Nebeneinkünfte"),
        ("benefits", "Kindergeld & Sozialleistungen"),
        ("capital_income", "Zinsen & Dividenden"),
        ("tax_refund", "Steuererstattung"),
        ("refund", "Erstattungen"),
        ("rental_income", "Mieteinnahmen"),
        ("gifts_in", "Geldgeschenke"),
        ("other_income", "Sonstige Einnahmen"),
    ]),
]
EXPENSE = [
    ("housing", "Wohnen", [
        ("rent", "Miete"),
        ("mortgage", "Baufinanzierung"),
        ("utilities", "Nebenkosten & Hausgeld"),
        ("energy", "Strom, Gas & Wasser"),
        ("internet", "Internet, Telefon & Mobilfunk"),
        ("broadcast", "Rundfunkbeitrag"),
        ("furnishing", "Einrichtung & Haushalt"),
        ("diy", "Baumarkt & Garten"),
    ]),
    ("groceries_group", "Lebensmittel & Drogerie", [
        ("groceries", "Supermarkt"),
        ("bakery", "Bäcker & Metzger"),
        ("drugstore", "Drogerie"),
    ]),
    ("mobility", "Mobilität", [
        ("fuel", "Tanken & Laden"),
        ("car", "Auto & Werkstatt"),
        ("public_transport", "Bahn & ÖPNV"),
        ("parking", "Parken & Maut"),
        ("taxi", "Taxi & Sharing"),
    ]),
    ("insurance", "Versicherungen", [
        ("insurance_general", "Haftpflicht, Hausrat & Sonstige"),
        ("insurance_car", "Kfz-Versicherung"),
        ("insurance_health", "Kranken- & Zusatzversicherung"),
        ("insurance_life", "Leben, BU & Vorsorge"),
    ]),
    ("health", "Gesundheit", [
        ("pharmacy", "Apotheke"),
        ("doctor", "Arzt & Therapie"),
    ]),
    ("leisure", "Freizeit", [
        ("restaurants", "Restaurants & Cafés"),
        ("streaming", "Streaming, Apps & Medien"),
        ("sports", "Sport & Fitness"),
        ("culture", "Kultur & Ausgehen"),
        ("travel", "Reisen & Urlaub"),
        ("hobby", "Hobby"),
    ]),
    ("shopping", "Einkaufen", [
        ("clothing", "Kleidung & Schuhe"),
        ("electronics", "Elektronik"),
        ("online_shopping", "Online-Einkäufe"),
        ("personal_care", "Friseur & Körperpflege"),
    ]),
    ("family", "Familie & Bildung", [
        ("childcare", "Kita, Schule & Betreuung"),
        ("education", "Weiterbildung & Bücher"),
        ("pets", "Haustiere"),
        ("gifts", "Geschenke"),
        ("donations", "Spenden & Beiträge"),
    ]),
    ("finance", "Finanzen & Steuern", [
        ("bank_fees", "Bankgebühren"),
        ("loan", "Kreditraten & Zinsen"),
        ("taxes", "Steuern & Abgaben"),
    ]),
    # Diese beiden ergänzt Migration 9 auch in vorhandenen Datenbanken.
    ("rental", "Vermietung", [
        ("rental_repairs", "Sanierung & Reparaturen"),
        ("rental_utilities", "Hausgeld & Nebenkosten"),
        ("rental_admin", "Verwaltung"),
        ("rental_finance", "Finanzierung"),
        ("rental_other", "Sonstiges zur Vermietung"),
    ]),
    ("business", "Selbständigkeit", [
        ("business_education", "Weiterbildung"),
        ("business_equipment", "Arbeitsmittel & Software"),
        ("business_office", "Büro & Telefon"),
        ("business_travel", "Fahrten & Reisen"),
        ("business_insurance", "Versicherungen & Beiträge"),
        ("business_other", "Sonstiges zur Selbständigkeit"),
    ]),
    ("cash", "Bargeld", []),
    ("other_expense", "Sonstige Ausgaben", []),
]
TRANSFER = [
    ("transfer", "Umbuchung", []),
    ("card_settlement", "Kreditkartenabrechnung", []),
    ("saving", "Sparen & Anlegen", []),
]

# Vorauswahl für „Nötig oder verzichtbar?“. Unterkategorien folgen ihrer Hauptkategorie, alles Übrige von hier gilt als nötig.
NEEDS = {"leisure": "optional", "shopping": "optional", "gifts": "optional", "donations": "optional",
         "cash": "open", "other_expense": "open"}

# Schlagworte werden als Wortanfänge in Empfänger und Verwendungszweck gesucht. Reihenfolge = Vorrang.
KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("salary", ("gehalt", "lohn", "bezuege", "entgelt", "verguetung")),
    ("benefits", ("kindergeld", "familienkasse", "elterngeld", "bafoeg", "wohngeld", "deutsche rentenversicherung")),
    ("tax_refund", ("finanzamt", "finanzkasse")),
    ("capital_income", ("dividende", "zinsen", "habenzins", "ertragsausschuettung")),
    ("rent", ("miete", "kaltmiete", "warmmiete", "vonovia", "deutsche wohnen", "leg wohnen", "degewo", "saga")),
    ("utilities", ("nebenkosten", "hausgeld", "hausverwaltung")),
    ("broadcast", ("rundfunk ard", "beitragsservice", "rundfunkbeitrag")),
    ("internet", ("telekom", "vodafone", "telefonica", "o2 online", "1und1", "1 1 telecom", "congstar", "freenet",
                  "drillisch", "winsim", "netcologne", "m net", "glasfaser", "deutsche glasfaser", "aldi talk", "fraenk")),
    ("energy", ("stadtwerke", "eon energie", "e on", "vattenfall", "enbw", "lichtblick", "naturstrom", "tibber",
                "octopus energy", "ewe", "rheinenergie", "mainova", "enpal", "yello", "eprimo")),
    ("fuel", ("aral", "shell", "esso", "total service", "totalenergies", "jet tankstelle", "tankstelle", "star tankst",
              "hem tankst", "ionity", "enbw mobility", "maingau", "ewe go", "allego")),
    ("groceries", ("rewe", "edeka", "e center", "aldi", "lidl", "penny", "netto", "kaufland", "norma", "tegut",
                   "alnatura", "denns", "bio company", "hit markt", "globus", "famila", "combi", "nahkauf",
                   "marktkauf", "real sb", "flink", "picnic", "hellofresh", "getraenke")),
    ("bakery", ("baecker", "baeckerei", "backwerk", "metzgerei", "fleischerei", "kamps", "merzenich")),
    ("drugstore", ("dm drogerie", "dm fil", "dm sagt", "rossmann", "mueller drogerie", "budni")),
    ("pharmacy", ("apotheke", "docmorris", "shop apotheke", "medpex")),
    ("doctor", ("arztpraxis", "zahnarzt", "zahnaerzt", "praxis", "physiotherap", "klinik", "pvs", "bfs health",
                "optiker", "fielmann", "apollo")),
    ("public_transport", ("db vertrieb", "deutsche bahn", "db fernverkehr", "bahn de", "verkehrsbetriebe", "bvg", "mvg",
                          "hvv", "vrs", "kvb", "rmv", "vbb", "deutschlandticket", "flixbus", "flixtrain", "bahncard")),
    ("parking", ("parkhaus", "parken", "easypark", "paybyphone", "parkster", "apcoa", "contipark", "maut")),
    ("taxi", ("uber", "bolt eu", "bolt operations", "freenow", "free now", "taxi", "miles mobility", "share now", "tier mobility",
              "nextbike", "lime", "stadtmobil", "cambio")),
    ("insurance_car", ("kfz versicherung", "kfz vers", "huk coburg kfz", "adac autoversicherung")),
    ("insurance_health", ("krankenversicherung", "krankenkasse", "techniker krankenk", "barmenia", "dkv", "zahnzusatz")),
    ("insurance_life", ("lebensversicherung", "berufsunfaehigkeit", "rentenversicherung", "riester", "ruerup")),
    ("insurance_general", ("versicherung", "allianz", "huk coburg", "huk24", "ergo", "axa", "devk", "getsafe",
                           "haftpflicht", "hausrat", "rechtsschutz", "gothaer", "signal iduna", "debeka", "lvm", "cosmosdirekt")),
    ("car", ("werkstatt", "atu", "tuev", "dekra", "autohaus", "reifen", "adac", "kfz steuer", "kraftfahrzeugsteuer",
             "waschanlage", "waschstrasse")),
    ("streaming", ("netflix", "spotify", "disney plus", "disneyplus", "amazon prime", "prime video", "dazn", "sky deutschland",
                   "apple com bill", "itunes", "google play", "youtube", "audible", "rtl interactive", "wow tv",
                   "microsoft", "adobe", "openai", "anthropic", "dropbox", "zeit online", "spiegel verlag")),
    ("sports", ("fitness", "mcfit", "rsg group", "urban sports", "fitx", "sportverein", "turnverein", "decathlon",
                "schwimmbad", "kletterhalle", "john reed", "wellpass", "egym")),
    ("restaurants", ("restaurant", "ristorante", "pizzeria", "mcdonald", "burger king", "kfc", "subway", "starbucks", "cafe",
                     "lieferando", "takeaway", "wolt", "uber eats", "gasthaus", "brauhaus", "imbiss", "sushi",
                     "vapiano", "nordsee", "lorenzo", "bistro", "trattoria", "eiscafe")),
    ("culture", ("kino", "cinemaxx", "cinestar", "uci kinowelt", "eventim", "ticketmaster", "theater", "museum", "konzert")),
    ("travel", ("booking com", "airbnb", "lufthansa", "eurowings", "ryanair", "easyjet", "condor", "tui", "hotel", "hostel",
                "expedia", "check24 reise", "hrs", "sixt", "europcar", "check24 mietwagen", "camping")),
    ("furnishing", ("ikea", "xxxlutz", "hoeffner", "poco", "roller", "segmueller", "moemax", "westwing", "home24")),
    ("diy", ("obi", "bauhaus", "hornbach", "toom", "hagebau", "raiffeisen markt", "dehner", "pflanzen koelle")),
    ("clothing", ("zalando", "h m", "hm com", "c a mode", "zara", "about you", "peek", "deichmann", "snipes", "uniqlo", "primark",
                  "tk maxx", "vinted", "esprit", "s oliver", "p c")),
    ("electronics", ("media markt", "mediamarkt", "saturn", "conrad", "cyberport", "notebooksbilliger", "alternate",
                     "apple store", "gravis", "expert")),
    ("online_shopping", ("amazon", "amzn", "ebay", "otto gmbh", "otto payments", "etsy", "temu", "aliexpress", "klarna", "paypal", "kleinanzeigen", "galaxus")),
    ("personal_care", ("friseur", "haarstudio", "barber", "kosmetik", "douglas")),
    ("education", ("volkshochschule", "udemy", "coursera", "thalia", "hugendubel", "buchhandlung", "mayersche", "universitaet")),
    ("childcare", ("kita", "kindergarten", "kindertages", "schulverein", "ogs", "smyths", "babymarkt", "baby walz")),
    ("pets", ("fressnapf", "zooplus", "tierarzt", "tierheilpraxis", "zooroyal")),
    ("donations", ("spende", "unicef", "rotes kreuz", "aerzte ohne grenzen", "wwf", "greenpeace", "betterplace", "mitgliedsbeitrag")),
    ("bank_fees", ("kontofuehrung", "entgelt konto", "abschluss per", "rechnungsabschluss", "fremdwaehrungsentgelt", "auslandseinsatz")),
    ("loan", ("darlehen", "kreditrate", "autokredit", "tilgung", "ratenkredit")),
    ("taxes", ("finanzamt", "finanzkasse", "steuerkasse", "stadtkasse", "gemeindekasse", "grundsteuer", "bundeskasse")),
    ("saving", ("sparplan", "wertpapier", "trade republic", "scalable", "comdirect depot", "bausparkasse", "bauspar",
                "schwaebisch hall", "tagesgeld", "sparrate")),
    ("cash", ("geldautomat", "bargeldauszahlung", "auszahlung ga", "atm", "cash withdrawal", "ga nr0")),
]

# Schlagworte, die nur für eine Buchungsrichtung gelten (z. B. "Finanzamt": Erstattung oder Zahlung).
INCOME_ONLY = {"salary", "benefits", "tax_refund", "capital_income"}

# Hier sagt der Verwendungszweck mehr als der Empfänger ("Muster Versicherung AG" – "Kfz-Versicherung").
PURPOSE_FIRST = {"rent", "insurance_car", "insurance_health", "insurance_life"}

# Bei allem anderen ist ein Stichwort, das nur im Verwendungszweck steht, bloß ein Vorschlag. Diese hier sind eindeutig.
PURPOSE_RELIABLE = {"cash", "bank_fees"}


def seed_categories(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT 1 FROM categories LIMIT 1").fetchone():
        return
    order = 0
    for kind, groups in (("income", INCOME), ("expense", EXPENSE), ("transfer", TRANSFER)):
        for slug, name, children in groups:
            order += 10
            parent = conn.execute(
                "INSERT INTO categories(slug, name, kind, sort_order) VALUES (?, ?, ?, ?)",
                (slug, name, kind, order),
            ).lastrowid
            for child_slug, child_name in children:
                order += 10
                conn.execute(
                    "INSERT INTO categories(slug, name, parent_id, kind, sort_order) VALUES (?, ?, ?, ?, ?)",
                    (child_slug, child_name, parent, kind, order),
                )
