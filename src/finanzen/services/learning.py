"""Kategorien aus dem lernen, was der Benutzer zugeordnet oder bestätigt hat.

Ein Umsatz liefert mehrere Hinweise auf seine Kategorie: gleicher Empfänger, ähnlicher Empfänger, ähnliche Wörter,
mitgelieferte Stichwörter. Derselbe Empfänger ist nur, wer genauso heißt. Eine Zuordnung gilt bei ihm für denselben Zweck; bei
einem anderen Zweck ist sie nur ein Vorschlag, bis sich zeigt, dass der Zweck keinen Unterschied macht. Wie zuverlässig die
übrigen Hinweise sind, misst die Anwendung selbst: Sie geht die bestätigten Umsätze der Reihe nach durch und fragt sich bei
jedem neuen Empfänger, ob sie mit dem Wissen von damals richtig gelegen hätte. Nur ein Hinweis, der sich so bewährt hat, darf
ohne Rückfrage entscheiden.

Alles entsteht bei Bedarf neu aus der Datenbank. Gespeichert ist nur, was der Benutzer entschieden hat.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlcipher3 import dbapi2 as sqlite3

from ..textnorm import full_key, normalize, words

SURE = 0.9  # ab hier ohne Rückfrage
USABLE = 0.5  # darunter lieber gar keine vorläufige Kategorie
_WORTH_SAYING = 0.2  # darunter auch kein Vorschlag

# Angenommene Trefferquote, solange wenig bekannt ist, und wie viele Fälle diese Annahme wiegt.
_PRIORS = {
    "payee": (0.97, 20),
    # verschiedene Kategorien beim selben Empfänger, aber eindeutig nach dem Zweck oder der Höhe
    "purpose": (0.95, 20),
    "amount": (0.93, 10),
    "branch": (0.94, 20),
    "account": (0.80, 10),
    "brand": (0.75, 10),
    "words": (0.70, 10),
    "keyword": (0.95, 40),
    "keyword_purpose": (0.70, 10),
    "other_way": (0.75, 10),
}
_NEW_PURPOSE = 0.8  # Ein ähnlicher Betrag sagt weniger, wenn der Zweck ein anderer ist.
_FADING = 0.85  # Jede neuere Zuordnung beim selben Empfänger mindert das Gewicht der älteren.
_OWN = {"payee", "branch", "account"}  # Eigene Zuordnungen gehen mitgelieferten Stichwörtern vor.
_KEPT = 0.25  # Eine nie geänderte Zuordnung ist ein schwächerer Beleg als eine bestätigte.

# Zahlungsdienste: Der eigentliche Händler steht hinter einem Stern oder im Verwendungszweck.
_SERVICES = ("paypal", "klarna", "sumup", "adyen", "stripe", "mollie", "payone", "unzer", "nexi", "zettle", "concardis", "first data",
             "telecash", "ratepay", "riverty", "secupay", "novalnet", "heidelpay", "giropay", "computop", "vr payment", "worldline")
# Manche Banken schreiben statt eines Empfängers nur die Art der Buchung.
_NO_NAME = {
    "kartenzahlung", "kartenumsatz", "karte", "debitkarte", "debitk", "girocard", "kreditkarte", "kreditkartenumsatz", "lastschrift",
    "basislastschrift", "folgelastschrift", "sepa", "ueberweisung", "echtzeitueberweisung", "dauerauftrag", "gutschrift", "umsatz",
    "buchung", "zahlung", "zahlungseingang", "zahlungsausgang", "empfaenger", "auftraggeber", "unbekannt", "online",
}
_BOUGHT_AT = re.compile(r"\b(?:einkauf|kauf|bestellung|zahlung) bei:? (.+?)(?:,|;| eref| mref|$)", re.IGNORECASE)
# Hinter diesen Namensanfängen steckt jedes Mal etwas anderes.
_VAGUE = {
    "stadt", "gemeinde", "landkreis", "kreis", "landeshauptstadt", "bundeskasse", "landeskasse", "landesoberkasse", "verein",
    "dr", "prof", "herr", "frau", "familie", "firma", "haus", "online", "shop", "der", "die", "das", "am", "im", "zum", "zur",
    "the", "la", "le", "el", "san", "st", "alte", "neue", "gebr", "gebrueder", "kartenzahlung", "lastschrift",
}
# Mitgelieferte Stichwörter, die eine Art von Geschäft nennen und keine Kette: Zwei Hotels sind nicht derselbe Empfänger.
_TRADES = {
    "apotheke", "arztpraxis", "autohaus", "baecker", "baeckerei", "barber", "bistro", "brauhaus", "buchhandlung", "cafe", "camping",
    "eiscafe", "familienkasse", "finanzamt", "finanzkasse", "fitness", "fleischerei", "friseur", "gasthaus", "gemeindekasse", "getraenke",
    "haarstudio", "hausverwaltung", "hostel", "hotel", "imbiss", "kindergarten", "kino", "kita", "kletterhalle", "klinik", "konzert",
    "kosmetik", "krankenkasse", "metzgerei", "museum", "optiker", "parkhaus", "pizzeria", "praxis", "restaurant", "ristorante",
    "schulverein", "schwimmbad", "spende", "sportverein", "stadtkasse", "stadtwerke", "steuerkasse", "sushi", "tankstelle", "taxi",
    "theater", "tierarzt", "tierheilpraxis", "trattoria", "turnverein", "universitaet", "verkehrsbetriebe", "versicherung",
    "volkshochschule", "waschanlage", "waschstrasse", "werkstatt", "zahnaerzt", "zahnarzt",
}
# Ortsangaben hinter einem Namen. Weitere erkennt die Anwendung daran, dass sie hinter ganz verschiedenen Namen stehen.
_PLACES = {
    "aachen", "augsburg", "berlin", "bielefeld", "bochum", "bonn", "bottrop", "braunschweig", "bremen", "bremerhaven", "chemnitz",
    "cottbus", "darmstadt", "dortmund", "dresden", "duesseldorf", "duisburg", "erfurt", "erlangen", "essen", "frankfurt", "freiburg",
    "fuerth", "gelsenkirchen", "goettingen", "hagen", "halle", "hamburg", "hamm", "hannover", "heidelberg", "heilbronn", "herne",
    "hildesheim", "ingolstadt", "jena", "karlsruhe", "kassel", "kiel", "koblenz", "koeln", "krefeld", "leipzig", "leverkusen",
    "ludwigshafen", "luebeck", "magdeburg", "mainz", "mannheim", "moenchengladbach", "moers", "muelheim", "muenchen", "muenster",
    "neuss", "nuernberg", "oberhausen", "offenbach", "oldenburg", "osnabrueck", "paderborn", "pforzheim", "potsdam", "recklinghausen",
    "regensburg", "remscheid", "reutlingen", "rostock", "saarbruecken", "salzgitter", "siegen", "solingen", "stuttgart", "trier",
    "ulm", "wiesbaden", "wolfsburg", "wuerzburg", "wuppertal", "deutschland", "germany",
    "nord", "sued", "ost", "west", "mitte", "zentrum", "city", "innenstadt", "altstadt", "bahnhof", "hbf", "hauptbahnhof",
}
_TOWN_AFTER = 3  # hinter so vielen verschiedenen Namen steht ein Wort, das als Ort gilt
_FILLER = {
    "kartenzahlung", "rechnung", "rechnungsnummer", "rg", "re", "nr", "vom", "von", "fuer", "ihr", "ihre", "ihren", "einkauf", "bei",
    "mit", "der", "die", "das", "den", "dem", "des", "im", "am", "an", "in", "zu", "zum", "zur", "auf", "aus", "ist", "www", "com",
    "sepa", "lastschrift", "folgelastschrift", "basislastschrift", "ueberweisung", "gutschrift", "dauerauftrag", "datum", "uhr",
    "eref", "mref", "cred", "svwz", "kref", "end", "ref", "kundennummer", "kunde", "vertrag", "vielen", "dank", "pp", "karte",
    "zahlung", "bestellung", "bestellnummer", "auftrag", "auftragsnummer", "beleg", "belegnummer", "kauf", "danke", "betrag", "buchung",
    "vertragsnummer", "mandat", "mandatsreferenz", "referenz", "verwendungszweck", "iban", "bic", "tan", "echtzeit", "kurs", "usd", "gbp", "chf",
    "januar", "februar", "maerz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember",
    "jan", "feb", "mrz", "apr", "jun", "jul", "aug", "sep", "sept", "okt", "nov", "dez", "monat", "quartal", "halbjahr", "jahr",
}
# Bei Kartenzahlungen im Laden nennt der Zweck nur Technisches.
_BY_CARD = re.compile(r"\b(?:kartenzahlung|kartenumsatz|debitk\w*|kreditkartenumsatz|girocard|elv\d*)\b")
_AMOUNTS = (5_00, 15_00, 50_00, 150_00, 500_00, 1500_00)


@dataclass
class Payee:
    key: str  # der ganze Name ohne Filialnummern, '' wenn unbekannt
    name: str
    vague: bool = False  # nur ein Zahlungsdienst oder die Art der Buchung, der eigentliche Empfänger ist unbekannt


def payee_of(tx: dict) -> Payee:
    """Wer wirklich hinter einem Umsatz steht, bei Zahlungsdiensten möglichst der Händler."""
    if tx.get("merchant_key"):
        return Payee(full_key(tx["merchant"]), tx["merchant"])
    name = tx["counterparty"]
    key = full_key(name)
    if normalize(name).startswith(_SERVICES):
        shop = name.partition("*")[2].strip()
        if not shop and (found := _BOUGHT_AT.search(tx["purpose"])):
            shop = found[1].strip()
        if full_key(shop):
            return Payee(full_key(shop), shop)
        return Payee(key, name, vague=True)
    return Payee(key, name, vague=_NO_NAME.issuperset(key.split()))


def signature(tx: dict, payee: Payee) -> str:
    """Worum es ging: die Artikel oder der Verwendungszweck ohne Nummern, Monate und Floskeln. '', wenn nichts davon übrig bleibt."""
    text, own = tx.get("merchant_items") or tx["purpose"], set()
    if payee.key and not payee.vague:
        if not tx.get("merchant_items") and _BY_CARD.search(normalize(f"{tx['booking_type']} {text}")):
            return ""
        own = set(payee.key.split())
    return " ".join(sorted({w for w in words(text) if len(w) > 2 and w not in _FILLER and w not in own}))


@dataclass
class Hint:
    signal: str
    category_id: int
    confidence: float
    reason: str


@dataclass
class _Vote:
    category_id: int
    amount_cents: int
    name: str
    text: str


@dataclass
class _Votes:
    """Bestätigte Zuordnungen zum selben Merkmal, die neueste zuletzt."""

    items: list[_Vote] = field(default_factory=list)

    def shares(self, items: list[_Vote] | None = None) -> list[tuple[int, float]]:
        """Anteil je Kategorie, der größte zuerst. Neuere Zuordnungen zählen mehr."""
        weights: dict[int, float] = defaultdict(float)
        for age, vote in enumerate(reversed(self.items if items is None else items)):
            weights[vote.category_id] += _FADING ** age
        total = sum(weights.values())
        return sorted(((c, w / total) for c, w in weights.items()), key=lambda s: -s[1])

    def near(self, amount_cents: int) -> list[_Vote]:
        """Zuordnungen mit ähnlichem Betrag."""
        amount = abs(amount_cents)
        return [v for v in self.items if amount * 2 <= abs(v.amount_cents) * 3 and abs(v.amount_cents) * 2 <= amount * 3]


class _Words:
    """Naive Bayes: Welche Wörter und Beträge kamen bei welcher Kategorie wie oft vor?"""

    PER_PAYEE = 5  # Ein häufiger Empfänger soll nicht alles andere überstimmen.

    def __init__(self) -> None:
        self.count: Counter[int] = Counter()
        self.seen: dict[str, Counter[int]] = defaultdict(Counter)
        self.example: dict[tuple[str, int], str] = {}
        self.backers: dict[tuple[str, int], set[str]] = defaultdict(set)  # verschiedene Empfänger mit diesem Wort
        self._payees: Counter[tuple[str, int]] = Counter()

    def add(self, text: set[str], context: set[str], category_id: int, payee: Payee) -> None:
        if self._payees[payee.key, category_id] >= self.PER_PAYEE:
            return
        self._payees[payee.key, category_id] += 1
        self.count[category_id] += 1
        for token in text | context:
            self.seen[token][category_id] += 1
        for token in text:
            self.example[token, category_id] = payee.name
            self.backers[token, category_id].add(payee.key)

    def guess(self, text: set[str], context: set[str]) -> list[tuple[int, float, str]]:
        """(Kategorie, Wahrscheinlichkeit, ausschlaggebendes Wort), das Wahrscheinlichste zuerst.

        Ein Wort, das erst bei einem oder zwei Empfängern vorkam, besagt wenig und dämpft die Wahrscheinlichkeit.
        """
        known = [t for t in text if t in self.seen]
        if not known:
            return []
        total = sum(self.count.values())
        scores = {c: math.log((n + 1) / (total + len(self.count))) for c, n in self.count.items()}
        for token in (*known, *(t for t in context if t in self.seen)):
            seen = self.seen[token]
            usual = (sum(seen.values()) + 0.5) / (total + 1)
            for category_id, n in self.count.items():
                scores[category_id] += math.log((seen[category_id] + usual) / (n + 1))
        top = max(scores.values())
        chances = {c: math.exp(s - top) for c, s in scores.items()}
        whole = sum(chances.values())
        ranked = sorted(chances, key=lambda c: -chances[c])[:3]
        result = []
        for category_id in ranked:
            telling = [t for t in known if self.seen[t][category_id]]
            if telling:
                word = max(telling, key=lambda t: (self.seen[t][category_id] / sum(self.seen[t].values()), len(t), t))
                backers = max(len(self.backers[t, category_id]) for t in telling)
                result.append((category_id, chances[category_id] / whole * backers / (backers + 1), word))
        return result


def _features(tx: dict, payee: Payee) -> tuple[set[str], set[str]]:
    text = {w for w in (*words(payee.name), *words(tx["purpose"]), *words(tx.get("merchant_items") or "")) if len(w) > 2 and w not in _FILLER}
    size = sum(abs(tx["amount_cents"]) >= limit for limit in _AMOUNTS)
    return text, {f"betrag:{size}", f"art:{normalize(tx['booking_type'])}", f"konto:{tx['account_id']}"}


class Memory:
    """Alles, was sich aus den bestätigten Umsätzen lernen lässt."""

    def __init__(self, conn: sqlite3.Connection, known_words: Iterable[str], keyword_hints) -> None:
        self._brands = frozenset(known_words) - _TRADES
        self._places = _PLACES | self._towns(conn)
        self._keyword_hints = keyword_hints
        self._votes: dict[tuple, _Votes] = defaultdict(_Votes)
        self._words = {True: _Words(), False: _Words()}
        self._cases: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # Signal: [Treffer, Fälle]
        self.choices = {(r["payee_key"], bool(r["incoming"])): r for r in conn.execute("SELECT * FROM payee_choices")}
        self._kept = {r["auto_signal"]: r["n"] for r in conn.execute(
            """SELECT auto_signal, COUNT(DISTINCT CASE WHEN merchant_key <> '' THEN merchant_key ELSE counterparty_key END) AS n
                 FROM transactions WHERE auto_signal IS NOT NULL AND category_id = auto_category_id AND category_source <> 'manual'
                GROUP BY auto_signal""")}
        for row in conn.execute(
            """SELECT account_id, amount_cents, counterparty, counterparty_key, counterparty_iban, creditor_id, purpose, booking_type,
                      merchant, merchant_key, merchant_items, category_id
                 FROM transactions WHERE category_source = 'manual' AND category_id IS NOT NULL AND learn = 1
                ORDER BY COALESCE(confirmed_at, booking_date), id"""):
            self._learn(dict(row))

    def _learn(self, tx: dict) -> None:
        payee, incoming = payee_of(tx), tx["amount_cents"] > 0
        if not payee.key and not tx["purpose"]:
            return
        if not self._exact(tx, payee, incoming):
            self._test(tx, payee, incoming)
        vote = _Vote(tx["category_id"], tx["amount_cents"], payee.name, signature(tx, payee))
        exact = self._exact_key(tx, payee)
        for key in (*([exact] if exact else []), *self._account_keys(tx, payee), *self._similar_keys(payee)):
            self._votes[(*key, incoming)].items.append(vote)
        self._words[incoming].add(*_features(tx, payee), tx["category_id"], payee)

    def _test(self, tx: dict, payee: Payee, incoming: bool) -> None:
        """Ein neuer Empfänger: Hätten die übrigen Hinweise gestimmt?"""
        for hint in (*self._relatives(tx, payee, incoming, rate=False), *self._general(tx, payee, incoming, rate=False)):
            if hint.signal != "words" or hint.confidence >= USABLE:
                self._cases[hint.signal][0] += hint.category_id == tx["category_id"]
                self._cases[hint.signal][1] += 1

    def reliability(self, signal: str) -> float:
        """Geschätzte Trefferquote eines Hinweises: Vorannahme, eigene Erfahrung und was der Benutzer stehen gelassen hat."""
        prior, weight = _PRIORS[signal]
        hits, cases = self._cases.get(signal, (0, 0))
        kept = _KEPT * self._kept.get(signal, 0)
        return (prior * weight + hits + kept) / (weight + cases + kept)

    # --- Merkmale -------------------------------------------------------------------------------------

    @staticmethod
    def _towns(conn: sqlite3.Connection) -> set[str]:
        """Letzte Wörter, die hinter ganz verschiedenen Namen stehen."""
        behind: dict[str, set[str]] = defaultdict(set)
        for (name,) in conn.execute("SELECT DISTINCT counterparty FROM transactions"):
            first, *rest = full_key(name).split() or [""]
            if rest:
                behind[rest[-1]].add(first)
        return {word for word, names in behind.items() if len(names) >= _TOWN_AFTER}

    @staticmethod
    def _exact_key(tx: dict, payee: Payee) -> tuple | None:
        if payee.vague or not payee.key:
            text = signature(tx, payee)
            return ("text", f"{payee.key}|{text}") if text else None
        return "payee", payee.key

    @staticmethod
    def _account_keys(tx: dict, payee: Payee) -> list[tuple]:
        # Bei Zahlungsdiensten gehören Gläubiger-ID und Gegenkonto dem Dienst, nicht dem Händler.
        if payee.vague or not payee.key or payee.key != full_key(tx["counterparty"]):
            return []
        return [(kind, tx[column]) for kind, column in (("creditor", "creditor_id"), ("iban", "counterparty_iban")) if tx[column]]

    def _chain(self, payee: Payee) -> str | None:
        """Name ohne Ortsangabe, sofern er dann noch etwas aussagt: „Hofladen Beispiel Bonn“ und „Hofladen Beispiel//Trier“."""
        first, *rest = payee.key.split()
        town = self._places | set(full_key(payee.name.partition("/")[2]).split())
        kept = [first, *(w for w in rest if w not in town)]
        if len(kept) == 1 and first not in self._brands and "//" not in payee.name or all(w in _VAGUE or w in _TRADES for w in kept):
            return None
        return " ".join(kept)

    def _similar_keys(self, payee: Payee) -> list[tuple]:
        """Dieselbe Kette an einem anderen Ort, sonst ein ähnlicher Name: die ersten beiden Wörter oder nur das erste."""
        parts = payee.key.split()
        if not parts or payee.vague:
            return []
        keys = [("chain", chain)] if (chain := self._chain(payee)) else []
        return keys + ([("two", " ".join(parts[:2]))] if len(parts) > 1 else []) + [("one", parts[0])]

    # --- Hinweise -------------------------------------------------------------------------------------

    def _exact(self, tx: dict, payee: Payee, incoming: bool) -> _Votes | None:
        key = self._exact_key(tx, payee)
        return self._votes.get((*key, incoming)) if key else None

    def _relatives(self, tx: dict, payee: Payee, incoming: bool, rate: bool = True) -> list[Hint]:
        """Hinweise von Empfängern, die ähnlich heißen oder dasselbe Konto benutzen."""
        hints = []
        for kind, key in self._account_keys(tx, payee):
            if votes := self._votes.get((kind, key, incoming)):
                trust = self.reliability("account") if rate else 1.0
                same = "Gleiche Gläubiger-ID wie" if kind == "creditor" else "Gleiches Gegenkonto wie"
                hints += [Hint("account", c, trust * share, f"{same} „{votes.items[-1].name}“") for c, share in votes.shares()[:3]]
                break
        for kind, key in self._similar_keys(payee):
            votes = self._votes.get((kind, key, incoming))
            if votes and not (kind == "one" and key in _VAGUE):
                # Bei bekannten Ketten genügt das erste Wort: „REWE Markt“ und „REWE City“.
                signal = "branch" if kind == "chain" or key.split()[0] in self._brands else "brand"
                trust = self.reliability(signal) if rate else 1.0
                hints += [Hint(signal, c, trust * share, f"Ähnlicher Empfänger wie „{votes.items[-1].name}“") for c, share in votes.shares()[:3]]
                break
        return hints

    def _general(self, tx: dict, payee: Payee, incoming: bool, rate: bool = True) -> list[Hint]:
        """Hinweise aus Stichwörtern, einzelnen Wörtern und der Gegenrichtung."""
        def trust(signal: str) -> float:
            return self.reliability(signal) if rate else 1.0

        hints = [Hint(signal, category_id, trust(signal), reason) for signal, category_id, reason in self._keyword_hints(tx, payee)]
        model = self._words[incoming]
        hints += [Hint("words", category_id, trust("words") * chance, f"„{word}“ wie bei „{model.example[word, category_id]}“")
                  for category_id, chance, word in model.guess(*_features(tx, payee))]
        if votes := self._votes.get(("payee", payee.key, not incoming)):
            category_id, share = votes.shares()[0]
            hints.append(Hint("other_way", category_id, trust("other_way") * share, f"Wie deine Zuordnung bei „{payee.name}“ in der Gegenrichtung"))
        return hints

    @staticmethod
    def _ranked(hints: list[Hint]) -> list[Hint]:
        """Eigene Zuordnungen zuerst. Kommt ein anderer Hinweis zum selben Schluss, zählt der sicherere von beiden."""
        hints = sorted((h for h in hints if h.confidence >= _WORTH_SAYING), key=lambda h: (h.signal not in _OWN, -h.confidence))
        if hints:
            strongest = max((h for h in hints if h.category_id == hints[0].category_id), key=lambda h: h.confidence)
            hints.remove(strongest)
            hints.insert(0, strongest)
        return hints

    def varied(self, tx: dict) -> bool:
        """Hat der Benutzer bei diesem Empfänger schon verschiedene Kategorien gewählt?"""
        votes = self._exact(tx, payee_of(tx), tx["amount_cents"] > 0)
        return votes is not None and len(votes.shares()) > 1

    def hints(self, tx: dict) -> list[Hint]:
        """Alle Hinweise, der maßgebliche zuerst. Er entscheidet, wenn seine Sicherheit reicht."""
        payee, incoming = payee_of(tx), tx["amount_cents"] > 0
        votes = self._exact(tx, payee, incoming)
        if votes is None:
            return self._ranked([*self._relatives(tx, payee, incoming), *self._general(tx, payee, incoming)])

        shares, trust, text = votes.shares(), self.reliability("payee"), signature(tx, payee)
        same = "mit demselben Verwendungszweck" if payee.vague or not payee.key else f"bei „{votes.items[-1].name}“"
        number, purposes = Counter(v.category_id for v in votes.items), {v.text for v in votes.items}
        hints = [Hint("payee", c, trust * share, f"Wie deine Zuordnung {same}" if number[c] == 1 else f"Wie {number[c]} deiner Zuordnungen {same}")
                 for c, share in shares]
        if len(shares) == 1:
            if text not in purposes:
                # Ein neuer Zweck: Sicher ist die Kategorie erst, wenn schon mehrere Zwecke zur selben geführt haben.
                known = 1 - 1 / (2 * len(purposes) + 2)
                if known < SURE:
                    hints[0].reason += ", aber anderer Zweck"
                hints[0].confidence = min(trust, known)
                return self._ranked([*hints, *self._general(tx, payee, incoming)])
            return hints
        # Verschiedene Kategorien beim selben Empfänger: Vielleicht macht der Zweck, der Betrag oder ein Wort den Unterschied.
        if text in purposes - {""}:
            alike = [v for v in votes.items if v.text == text]
            category_id, share = votes.shares(alike)[0]
            hints.append(Hint("purpose", category_id, self.reliability("purpose") * share, f"Gleicher Zweck wie bei deiner Zuordnung {same}"
                              if len(alike) == 1 else f"Gleicher Zweck wie bei {len(alike)} deiner Zuordnungen {same}"))
        near = votes.near(tx["amount_cents"])
        if len(near) >= 3:
            category_id, share = votes.shares(near)[0]
            doubt = _NEW_PURPOSE if text and text not in purposes else 1
            hints.append(Hint("amount", category_id, self.reliability("amount") * share * doubt, f"Ähnlicher Betrag wie {len(near)} deiner Zuordnungen {same}"))
        model = self._words[incoming]
        hints += [Hint("words", c, self.reliability("words") * chance, f"„{word}“ wie bei „{model.example[word, c]}“")
                  for c, chance, word in model.guess(*_features(tx, payee)) if c in number]
        return sorted((h for h in hints if h.confidence >= _WORTH_SAYING), key=lambda h: -h.confidence)
