"""Texte aus Kontoumsätzen vergleichbar machen."""

from __future__ import annotations

import re
import unicodedata

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_NOISE = {
    "gmbh", "mbh", "ag", "kg", "co", "ohg", "ug", "se", "ev", "eg", "gbr", "kgaa", "inc", "ltd", "sarl", "sca",
    "bv", "sa", "llc", "und", "sagt", "danke", "zw", "fil", "filiale", "visa", "debitkartenumsatz", "de", "deu", "eur",
}


def normalize(text: str) -> str:
    """Kleinbuchstaben, ausgeschriebene Umlaute, nur Wörter und Ziffern, einfache Leerzeichen."""
    text = unicodedata.normalize("NFC", text).lower().translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def full_key(name: str) -> str:
    """Der ganze Name ohne Filialnummern und Rechtsformen. Nur damit gelten zwei Umsätze als vom selben Empfänger."""
    return " ".join(t for t in normalize(name).split() if t not in _NOISE and not any(c.isdigit() for c in t))


def counterparty_key(name: str) -> str:
    """Grober Schlüssel für ähnliche Namen: 'REWE Markt GmbH-Zw//Bonn' und 'REWE Markt 0412' → 'rewe markt …'.

    Es bleiben höchstens drei aussagekräftige Wörter. Verschiedene Empfänger können denselben haben ('H&M Bonn', 'C&A Bonn').
    """
    tokens = full_key(name).split()
    meaningful = [t for t in tokens if len(t) > 1]
    return " ".join((meaningful or tokens)[:3])


def words(text: str) -> list[str]:
    """Aussagekräftige Wörter: ohne Nummern, einzelne Buchstaben und Rechtsformen."""
    return [t for t in normalize(text).split() if len(t) > 1 and t not in _NOISE and not any(c.isdigit() for c in t)]


def token_similarity(a: str, b: str) -> float:
    """Anteil gemeinsamer Wörter, bezogen auf den kürzeren Text (0…1)."""
    ta, tb = set(normalize(a).split()), set(normalize(b).split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def normalize_iban(text: str | None) -> str:
    return re.sub(r"\s+", "", text or "").upper()
