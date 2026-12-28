"""Ein erfundener Haushalt mit bekannter richtiger Kategorie je Umsatz, um das Lernen zu messen.

Enthalten sind absichtlich Fallen: Filialen in vielen Orten, irreführende Wörter, Empfänger mit wechselnden Kategorien,
Zahlungsdienste ohne Händler und Privatpersonen mit Namen, die auch Läden tragen.
"""

from __future__ import annotations

import random

from conftest import tx

from finanzen.importers.base import RawTransaction

CITIES = ["Bonn", "Köln", "Siegburg", "Troisdorf", "Hamburg", "Berlin", "Leipzig", "Ulm", "Kassel", "Trier", "Mainz", "Aachen"]
# Empfänger mit Ort dahinter, je Monat zwischen null und mehreren Malen
CHAINS = [
    ("REWE Markt GmbH//{city}", "VISA Debitkartenumsatz", "groceries", 12, 90, 5),
    ("Hofladen Sonnengarten {city}", "Kartenzahlung", "groceries", 8, 40, 2),
    ("ALDI SUED {city}", "Kartenzahlung", "groceries", 10, 60, 3),
    ("Baeckerei Korngold {city}", "Kartenzahlung", "bakery", 3, 12, 4),
    ("Brotzeit am Markt {city}", "Kartenzahlung", "bakery", 3, 14, 1),
    ("dm-drogerie markt {city}", "Kartenzahlung", "drugstore", 5, 40, 2),
    ("Aral Station {city}", "Kartenzahlung", "fuel", 40, 90, 2),
    ("Tankpunkt Weber {city}", "Kartenzahlung", "fuel", 40, 85, 1),
    ("Apotheke am Rathaus {city}", "Kartenzahlung", "pharmacy", 5, 35, 1),
    ("Cafe Extrablatt {city}", "Kartenzahlung", "restaurants", 8, 35, 1),
    ("Nudelhaus Bella {city}", "Kartenzahlung", "restaurants", 15, 60, 1),
    ("Parkhaus {city} Zentrum", "Kartenzahlung", "parking", 2, 15, 1),
    ("Kino Lichtblick {city}", "Kartenzahlung", "culture", 10, 30, 1),
]
MONTHLY = [
    ("Nordlicht Software GmbH", "Gehalt {month}", "salary", 3245.80),
    ("Erika Beispiel", "Miete {month} Wohnung 3", "rent", -940.00),
    ("Stadtwerke Musterstadt", "Abschlag Strom {month}", "energy", -84.00),
    ("Muster Versicherung AG", "Kfz-Versicherung Beitrag", "insurance_car", -52.30),
    ("Muster Versicherung AG", "Hausratversicherung Beitrag", "insurance_general", -11.90),
    ("Telefonwelt Musterstadt", "Rechnung Mobilfunk {month}", "internet", -19.99),
    ("Studio Bewegung Bonn", "Mitgliedschaft {month}", "sports", -29.90),
    ("PayPal Europe S.a.r.l.", "PP.4711.PP . Tonwelle, Ihr Einkauf bei Tonwelle", "streaming", -10.99),
]
# Nur ab und zu, dafür mit irreführenden Wörtern
SOMETIMES = [
    ("Autohaus Beispiel", "Leihwagen Miete 3 Tage", "car", 60, 200),
    ("Conrad Mueller", "Geschenk für Lina", "gifts", 20, 60),
    ("Praxis Dr. Sommer", "Rechnung 4711", "doctor", 30, 150),
    ("Praxis Dr. Winter", "Behandlung Zahnreinigung", "doctor", 60, 120),
    ("Moebel Eichental", "Rechnung Regal", "furnishing", 50, 400),
    ("Gaertnerei Rosenbogen", "Kartenzahlung", "diy", 10, 70),
    ("Stadt Musterstadt", "Verwarnungsgeld Parken", "parking", 15, 40),
    ("Stadt Musterstadt", "Grundabgaben Quartal", "utilities", 150, 220),
    ("Reisebuero Fernweh", "Anzahlung Reise", "travel", 200, 900),
    ("Schuhhaus Schritt", "Kartenzahlung", "clothing", 40, 130),
    ("Hotel Seeblick", "Kartenzahlung Zimmer 12", "travel", 80, 300),
    ("Frauke Hansen", "Rueckzahlung Konzertkarten", "culture", 30, 90),
    ("Tierfutter Pfote", "Bestellung", "pets", 20, 60),
    ("PayPal Europe S.a.r.l.", "PP.4711.PP . Ihr Einkauf", "online_shopping", 10, 80),
    ("PayPal *Fadenwerk", "Kartenzahlung", "clothing", 20, 90),
    ("Zahnarztpraxis Lächeln", "Rechnung", "doctor", 40, 300),
    ("Finanzamt Musterstadt", "Einkommensteuer", "taxes", 50, 400),
    ("Buchladen Seitenweise", "Kartenzahlung", "education", 10, 50),
]
# Bei demselben Händler kauft man Verschiedenes, unterscheidbar nur am Zweck
MIXED = [
    ("Marktplatz Weltweit EU", "Bestellung Kaffeebohnen", "groceries", 12, 30),
    ("Marktplatz Weltweit EU", "Bestellung Ladekabel", "electronics", 9, 25),
    ("Marktplatz Weltweit EU", "Bestellung Laufsocken", "clothing", 12, 30),
]


def months(count: int = 24, seed: int = 7) -> list[list[tuple[RawTransaction, str]]]:
    """Je Monat die Umsätze mit der richtigen Kategorie."""
    rng = random.Random(seed)
    result = []
    for index in range(count):
        year, month = 2024 + index // 12, index % 12 + 1
        label, batch = f"{month:02}/{year}", []

        def add(euros: float, who: str, what: str, slug: str, year=year, month=month, label=label, batch=batch) -> None:
            day = f"{year}-{month:02}-{rng.randint(1, 28):02}"
            kind = "Eingang" if euros > 0 else "Ausgang"
            batch.append((tx(day, euros, who, what.format(month=label), booking_type=kind), slug))

        for who, what, slug, euros in MONTHLY:
            add(euros, who, what, slug)
        for who, what, slug, low, high, often in CHAINS:
            for _ in range(rng.randint(0, 2 * often) if often > 1 else rng.randint(0, 1)):
                add(-round(rng.uniform(low, high), 2), who.format(city=rng.choice(CITIES[:4] * 3 + CITIES)), what, slug)
        for who, what, slug, low, high in (*rng.sample(SOMETIMES, 5), *rng.sample(MIXED, 1)):
            add(-round(rng.uniform(low, high), 2), who, what, slug)
        batch.sort(key=lambda pair: pair[0].booking_date)
        result.append(batch)
    return result
