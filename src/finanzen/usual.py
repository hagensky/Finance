"""Gebräuchliche Kategorien, die erst angelegt werden, wenn passende Umsätze da sind.

Sie werden wie die Standardkategorien an einem Kürzel erkannt und bringen ihre Stichwörter mit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property

from .textnorm import normalize


def keyword_pattern(words: tuple[str, ...]) -> re.Pattern:
    # Kurze Stichwörter nur als ganzes Wort ("norma" ≠ "normal"), längere als Wortanfang.
    parts = [re.escape(w) + (r"\b" if len(w) <= 5 else "") for w in words]
    return re.compile(r"\b(?:" + "|".join(parts) + ")")


@dataclass(frozen=True)
class Usual:
    slug: str
    name: str
    parent: str  # Kürzel der Hauptkategorie
    words: tuple[str, ...]

    @cached_property
    def pattern(self) -> re.Pattern:
        return keyword_pattern(self.words)


USUAL = [Usual(f"usual_{slug}", name, parent, words) for slug, name, parent, words in (
    ("housekeeping", "Haushaltshilfe", "housing", (
        "haushaltshilfe", "putzhilfe", "reinigungskraft", "reinigungsservice", "gebaeudereinigung", "minijob zentrale", "fensterputzer")),
    ("craftsmen", "Handwerker & Reparaturen", "housing", (
        "handwerker", "sanitaer", "klempner", "installateur", "elektriker", "elektrotechnik", "elektro meister", "dachdecker",
        "malerbetrieb", "malermeister", "heizungsbau", "schluesseldienst", "tischlerei", "schreinerei", "rohrreinigung")),
    ("chimney", "Schornsteinfeger", "housing", ("schornsteinfeger", "kaminkehrer", "bezirksschornsteinfeger")),
    ("waste", "Müllabfuhr", "housing", ("abfallwirtschaft", "muellabfuhr", "abfallentsorgung", "abfallgebuehr", "entsorgungsbetriebe")),
    ("moving", "Umzug", "housing", ("umzug", "umzuege", "umzugsunternehmen", "moebelspedition")),
    ("car_tax", "Kfz-Steuer", "mobility", ("kfz steuer", "kraftfahrzeugsteuer", "kraftfahrzeug steuer")),
    ("bicycle", "Fahrrad", "mobility", ("fahrrad", "fahrraeder", "zweirad", "radhaus", "radladen", "e bike")),
    ("driving_school", "Führerschein", "mobility", ("fahrschule", "fuehrerschein")),
    ("tutoring", "Nachhilfe", "family", ("nachhilfe", "schuelerhilfe", "studienkreis", "lernhilfe")),
    ("music_lessons", "Musikunterricht", "family", ("musikschule", "musikunterricht", "klavierunterricht", "gitarrenunterricht", "gesangsunterricht")),
    ("pocket_money", "Taschengeld", "family", ("taschengeld",)),
    ("alimony", "Unterhalt", "family", ("unterhalt", "unterhaltszahlung", "kindesunterhalt")),
    ("care", "Pflege", "health", ("pflegedienst", "pflegeheim", "seniorenheim", "seniorenresidenz", "tagespflege")),
    ("clubs", "Vereinsbeiträge", "leisure", (
        "vereinsbeitrag", "vereinsbeitraege", "schuetzenverein", "musikverein", "kleingartenverein", "gartenverein", "foerderverein", "heimatverein")),
    ("press", "Zeitungen & Zeitschriften", "leisure", ("zeitung", "zeitschrift", "tageblatt", "anzeiger", "zeitungsverlag", "pressevertrieb")),
    ("lottery", "Lotto", "leisure", ("lotto", "toto lotto", "westlotto", "eurojackpot", "lotterie")),
    ("games", "Spiele & Konsolen", "leisure", ("nintendo", "playstation", "xbox", "steam", "steampowered", "epic games")),
    ("flowers", "Blumen", "shopping", ("blumen", "blumenhaus", "florist", "floristik")),
    ("laundry", "Reinigung & Schneiderei", "shopping", ("waescherei", "textilreinigung", "schneiderei", "aenderungsschneiderei", "schuhmacher")),
    ("tobacco", "Tabakwaren", "shopping", ("tabak", "tabakwaren", "zigaretten")),
    ("tax_advice", "Steuerberatung", "finance", ("steuerberat", "lohnsteuerhilfe", "steuerkanzlei")),
    ("legal", "Rechtsberatung & Notar", "finance", ("rechtsanwalt", "rechtsanwaelt", "anwaltskanzlei", "notar", "notariat")),
    ("authorities", "Ämter & Gebühren", "finance", ("buergeramt", "standesamt", "zulassungsstelle", "auslaenderbehoerde", "amtsgericht", "bussgeld", "verwarnungsgeld")),
)]

# Andere Wörter für die mitgelieferten Kategorien. So entsteht neben „Weiterbildung & Bücher“ keine „Fortbildung“.
SYNONYMS = {
    "rent": ("kaltmiete", "warmmiete", "wohnungsmiete"),
    "energy": ("strom", "gas", "wasser", "heizung", "energie"),
    "internet": ("handy", "mobilfunk", "telefon", "festnetz", "internet"),
    "furnishing": ("moebel", "einrichtung", "haushaltswaren"),
    "diy": ("garten", "baumarkt", "heimwerken", "pflanzen"),
    "groceries": ("lebensmittel", "supermarkt", "essen", "wocheneinkauf"),
    "bakery": ("baecker", "metzger", "fleischer"),
    "drugstore": ("drogerie", "drogerieartikel"),
    "fuel": ("benzin", "sprit", "tanken", "diesel"),
    "car": ("auto", "werkstatt", "kfz", "pkw"),
    "public_transport": ("bahn", "bus", "oepnv", "nahverkehr", "zug"),
    "parking": ("parken", "parkgebuehren", "maut"),
    "taxi": ("taxi", "carsharing"),
    "insurance_general": ("versicherung", "versicherungen", "haftpflicht", "hausrat"),
    "pharmacy": ("medikamente", "medizin", "arznei"),
    "doctor": ("arzt", "aerzte", "zahnarzt", "therapie", "krankheitskosten"),
    "restaurants": ("restaurant", "cafe", "gastronomie", "ausgehen", "lokale"),
    "streaming": ("streaming", "apps", "abos", "software"),
    "sports": ("sport", "fitness", "fitnessstudio", "training"),
    "culture": ("kultur", "kino", "konzerte", "theater", "veranstaltungen"),
    "travel": ("urlaub", "reisen", "reise", "ferien", "hotel"),
    "clothing": ("kleidung", "bekleidung", "schuhe", "mode"),
    "electronics": ("elektronik", "technik", "computer"),
    "personal_care": ("friseur", "kosmetik", "koerperpflege"),
    "childcare": ("kita", "kindergarten", "schule", "kinderbetreuung"),
    "education": ("fortbildung", "weiterbildung", "schulung", "seminar", "kurse", "buecher", "lehrgang"),
    "pets": ("haustier", "hund", "katze", "tierarzt"),
    "gifts": ("geschenk", "geschenke", "praesente"),
    "donations": ("spende", "spenden"),
    "bank_fees": ("bankgebuehren", "kontogebuehren"),
    "loan": ("kredit", "kredite", "darlehen"),
    "taxes": ("steuern", "steuer", "abgaben"),
}


_FILLER = {"und", "sonstige", "sonstiges", "ausgaben", "kosten"}


def name_words(name: str) -> list[str]:
    words = normalize(name).split()
    return [w for w in words if w not in _FILLER] or words


def same(a: str, b: str) -> bool:
    """Praktisch derselbe Kategoriename: andere Schreibweise, Mehrzahl oder ein Tippfehler."""
    a, b = " ".join(sorted(name_words(a))), " ".join(sorted(name_words(b)))
    return a == b or min(len(a), len(b)) > 4 and SequenceMatcher(None, a, b).ratio() >= 0.88


def own_match(entry: Usual, categories: list) -> int | None:
    """Vom Benutzer angelegte Kategorie, die dasselbe meint wie eine gebräuchliche."""
    return next((c["id"] for c in categories if not c["slug"] and c["kind"] == "expense"
                 and (same(c["name"], entry.name) or entry.pattern.search(normalize(c["name"])))), None)
