"""Kategorien lernen, Rückfragen bündeln, beantworten und zurücknehmen."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import date

import household
import pytest
from conftest import category_id, make_account, statement, tx

from finanzen import db
from finanzen.seed import INCOME_ONLY, KEYWORDS, PURPOSE_FIRST
from finanzen.services import enrich, ingest, reports, review
from finanzen.services.categorize import Categorizer, keyword_pattern, recategorize
from finanzen.textnorm import counterparty_key, normalize


def book(conn, account: int, *transactions) -> list[int]:
    return ingest.ingest(conn, account, statement(*transactions), "csv", "t").new_ids


def row(conn, tx_id: int) -> dict:
    return dict(conn.execute("SELECT t.*, c.slug FROM transactions t LEFT JOIN categories c ON c.id = t.category_id WHERE t.id = ?",
                             (tx_id,)).fetchone())


def state(conn, tx_id: int) -> tuple:
    r = row(conn, tx_id)
    return r["slug"], r["category_source"], r["review"]


def names(conn, *slugs: str) -> list[str]:
    return [conn.execute("SELECT name FROM categories WHERE slug = ?", (slug,)).fetchone()[0] for slug in slugs]


def confirm(conn, tx_id: int, slug: str, mode: str = "learn") -> None:
    review.answer(conn, [tx_id], category_id(conn, slug), mode)


# --- Messung ----------------------------------------------------------------------------------------


class _Before:
    """So ordnete Version 0.6.0 zu: Mehrheit beim genau gleichen Empfänger, sonst das erste passende Stichwort."""

    PATTERNS = [(slug, keyword_pattern(words)) for slug, words in KEYWORDS]

    def __init__(self) -> None:
        self.votes: dict[tuple, Counter] = defaultdict(Counter)

    def teach(self, item, slug: str) -> None:
        self.votes[counterparty_key(item.counterparty), item.amount_cents > 0][slug] += 1

    def guess(self, item) -> str | None:
        if known := self.votes.get((counterparty_key(item.counterparty), item.amount_cents > 0)):
            return known.most_common(1)[0][0]
        name, details = normalize(item.counterparty), normalize(f"{item.booking_type} {item.purpose}")
        tries = [(PURPOSE_FIRST, details), (None, name), (None, details)]
        if item.amount_cents > 0:
            tries = [(INCOME_ONLY, name), (INCOME_ONLY, details), *tries]
        for slugs, text in tries:
            for slug, pattern in self.PATTERNS:
                if (slug in slugs if slugs else slug not in INCOME_ONLY) and pattern.search(text):
                    return slug
        return None


@pytest.mark.parametrize("seed", [7, 11])
def test_sure_means_right_and_questions_become_fewer(conn, seed):
    """Zwei Jahre eines erfundenen Haushalts: Rückfragen werden richtig beantwortet, Fehler am Monatsende berichtigt."""
    account, before = make_account(conn), _Before()
    ids = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories")}
    sure = right = total = wrong_now = wrong_before = 0
    per_month = []
    for batch in household.months(seed=seed):
        truth = dict(zip(book(conn, account, *(item for item, _ in batch)), (slug for _, slug in batch), strict=True))
        items = dict(zip(truth, (item for item, _ in batch), strict=True))
        total += len(truth)
        for tx_id, slug in truth.items():
            decided = row(conn, tx_id)["auto_category_id"]
            sure += decided is not None
            right += decided == ids[slug]
            wrong_now += decided not in (None, ids[slug])
            wrong_before += before.guess(items[tx_id]) not in (None, slug)
        per_month.append(0)
        while (questions := review.questions(conn)["questions"]):
            question = questions[0]
            answers = {truth[i] for i in question["ids"]}
            assert len(answers) == 1  # Auf jede Frage gibt es genau eine Antwort.
            for slug in answers:
                fitting = [i for i in question["ids"] if truth[i] == slug]
                review.answer(conn, fitting, ids[slug], question["modes"][0])
            per_month[-1] += 1
        for tx_id, slug in truth.items():
            if row(conn, tx_id)["category_id"] != ids[slug]:
                review.assign(conn, [tx_id], ids[slug])
        # Dasselbe Wissen für das frühere Verfahren
        for tx_id, slug in truth.items():
            if row(conn, tx_id)["category_source"] == "manual":
                before.teach(items[tx_id], slug)
    assert total >= 500 and sure >= 0.9 * total
    assert right / sure >= 0.95
    assert wrong_now < wrong_before / 2
    assert sum(per_month[-12:]) < sum(per_month[:12]) / 2 and sum(per_month[-6:]) <= 6
    statistics = review.statistics(conn)
    assert statistics["changed"] <= 0.05 * statistics["assigned"]


def test_large_import_stays_fast(conn):
    account = make_account(conn)
    known = [pair for month in household.months(50, seed=3) for pair in month]
    slugs = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories")}
    ids = book(conn, account, *(item for item, _ in known))
    conn.executemany("UPDATE transactions SET category_id = ?, category_source = 'manual', review = 0 WHERE id = ?",
                     [(slugs[slug], i) for i, (_, slug) in zip(ids, known, strict=True)])
    new = [item for month in household.months(170, seed=4) for item, _ in month][:5000]
    start = time.perf_counter()
    assert len(book(conn, make_account(conn, "Zweites"), *new)) == 5000
    assert time.perf_counter() - start < 20  # hier etwa eine Sekunde, der Abstand ist für langsame Prüfrechner


# --- Entscheiden ------------------------------------------------------------------------------------


def test_correction_covers_branches_in_other_towns(conn):
    account = make_account(conn)
    first, other = book(conn, account, tx("2026-11-01", -20, "REWE Markt GmbH//Bonn"), tx("2026-11-02", -30, "REWE Markt GmbH//Koeln"))
    assert state(conn, first) == ("groceries", "keyword", 0)
    review.assign(conn, [first], category_id(conn, "hobby"))
    assert review.similar(conn, first) == ([other], [])
    [later] = book(conn, account, tx("2026-12-01", -25, "REWE Markt GmbH//Siegburg"))
    assert state(conn, later) == ("hobby", "learned", 0)
    assert row(conn, later)["category_reason"] == "Ähnlicher Empfänger wie „REWE Markt GmbH//Bonn“"
    assert state(conn, other) == ("groceries", "keyword", 0)  # Älteres ändert sich nicht von selbst.


def test_doubtful_words_only_suggest(conn):
    [rental_car, flat, nothing] = book(conn, make_account(conn), tx("2026-12-01", -90, "Autohaus Beispiel", "Leihwagen Miete"),
                                       tx("2026-12-02", -900, "Erika Beispiel", "Miete Dezember"), tx("2026-12-03", -9, "Xylo"))
    assert state(conn, rental_car) == ("car", "keyword", 0)  # früher: Miete
    assert state(conn, flat) == ("rent", "keyword", 1)
    assert state(conn, nothing) == (None, None, 1)
    assert [q["name"] for q in review.questions(conn)["questions"]] == ["Erika Beispiel", "Xylo"]  # größte Wirkung zuerst


def test_words_with_two_meanings_ask(conn):
    [kino] = book(conn, make_account(conn), tx("2026-12-01", -12, "Kino Lichtblick"))
    assert state(conn, kino) == ("culture", "keyword", 1)
    [question] = review.questions(conn)["questions"]
    assert [s["name"] for s in question["suggestions"]] == names(conn, "culture", "energy")


def test_varying_payee_asks_until_the_purpose_tells(conn):
    account = make_account(conn)
    coffee, cable = book(conn, account, tx("2026-10-01", -12, "Weltmarkt", "Bestellung Kaffee"), tx("2026-10-02", -13, "Weltmarkt", "Bestellung Kabel"))
    confirm(conn, coffee, "groceries")
    confirm(conn, cable, "electronics")
    known, unknown = book(conn, account, tx("2026-11-01", -12.50, "Weltmarkt", "Bestellung Kaffee"), tx("2026-11-02", -12.50, "Weltmarkt", "Bestellung Socken"))
    assert state(conn, known) == ("groceries", "learned", 0) and "Gleicher Zweck" in row(conn, known)["category_reason"]
    [question] = review.questions(conn)["questions"]
    assert question["ids"] == [unknown] and question["varied"]


def test_payment_service_does_not_speak_for_its_shops(conn):
    account = make_account(conn)
    [first] = book(conn, account, tx("2026-11-01", -20, "PayPal Europe S.a.r.l.", "PP.1.PP . Fadenwerk, Ihr Einkauf bei Fadenwerk"))
    assert review.questions(conn)["questions"][0]["name"] == "Fadenwerk"
    confirm(conn, first, "clothing", "always")
    known, unknown = book(conn, account, tx("2026-12-01", -30, "PayPal *Fadenwerk"), tx("2026-12-02", -30, "PayPal Europe S.a.r.l.", "PP.2.PP"))
    assert state(conn, known) == ("clothing", "learned", 0)
    assert state(conn, unknown)[2] == 1


def test_refund_is_suggested_where_the_purchase_was(conn):
    account = make_account(conn)
    [bought] = book(conn, account, tx("2026-11-01", -50, "Fadenwerk"))
    confirm(conn, bought, "clothing")
    [back] = book(conn, account, tx("2026-11-10", 50, "Fadenwerk", "Retoure"))
    assert state(conn, back) == ("clothing", "learned", 1)


def test_own_rules_manual_choices_and_transfers_stay(conn):
    giro, savings = make_account(conn, "Giro", iban="DE02120300000000202051"), make_account(conn, "Tagesgeld")
    [by_hand, by_rule] = book(conn, giro, tx("2026-11-01", -5, "Hof Birkental"), tx("2026-11-02", -6, "Laden Nord"))
    conn.execute("INSERT INTO rules(field, match_type, pattern, category_id, created_at) VALUES ('any', 'contains', 'laden', ?, '')",
                 (category_id(conn, "travel"),))
    enrich.rules_changed(conn)
    confirm(conn, by_hand, "gifts")
    [moved] = book(conn, savings, tx("2026-11-03", 100, "Ich", counterparty_iban="DE02120300000000202051"))
    recategorize(conn)
    assert state(conn, by_hand) == ("gifts", "manual", 0)
    assert state(conn, by_rule) == ("travel", "rule", 0)
    assert state(conn, moved) == ("transfer", "transfer", 0)


def test_rule_changes_leave_everything_else_alone(conn):
    account = make_account(conn)
    old, other = book(conn, account, tx("2026-10-01", -20, "REWE"), tx("2026-10-02", -5, "Kiosk Nord"))
    # Zugeordnet von einer früheren Version
    conn.execute("UPDATE transactions SET category_id = ?, category_source = 'learned', review = 0 WHERE id = ?", (category_id(conn, "gifts"), old))
    before = reports.summary(conn, date(2026, 10, 1), date(2026, 10, 31))
    rule = conn.execute("INSERT INTO rules(field, match_type, pattern, category_id, created_at) VALUES ('any', 'contains', 'kiosk', ?, '')",
                        (category_id(conn, "hobby"),)).lastrowid
    assert enrich.rules_changed(conn) == 1
    assert (row(conn, old)["slug"], row(conn, other)["slug"]) == ("gifts", "hobby")
    conn.execute("DELETE FROM rules WHERE id = ?", (rule,))
    enrich.rules_changed(conn)
    assert reports.summary(conn, date(2026, 10, 1), date(2026, 10, 31)) == before


# --- Fragen und Antworten ---------------------------------------------------------------------------


def asked(conn) -> list[list[str]]:
    """Je Frage, was darin steht."""
    return sorted(sorted(f"{t['counterparty']}: {t['purpose']}" for t in q["transactions"]) for q in review.questions(conn)["questions"])


@pytest.mark.parametrize(("together", "apart"), [
    # Verschiedene Namen, die mit denselben Wörtern anfangen oder sich nur in Buchstaben unterscheiden
    ([("Kasse der Gemeinde Musterdorf Musikschule", "")], [("Kasse der Gemeinde Musterdorf Friedhof", "")]),
    ([("X&Y Bonn", "")], [("Z&W Bonn", "")]),
    ([("A. Beispiel", "")], [("B. Beispiel", "")]),
    # Derselbe Name mit verschiedenen Zwecken
    ([("Erika Beispiel", "Anteil Ausflug November"), ("Erika Beispiel", "Anteil Ausflug 12/2026")], [("Erika Beispiel", "Rückgabe Fahrrad")]),
    # Zahlungsdienst: Händler bekannt, verschieden oder unbekannt
    ([("PayPal Europe S.a.r.l.", "PP.1.PP . Fadenwerk, Ihr Einkauf bei Fadenwerk"), ("PayPal *Fadenwerk", "")],
     [("PayPal Europe S.a.r.l.", "PP.2.PP . Tonwelle, Ihr Einkauf bei Tonwelle")]),
    ([("PayPal Europe S.a.r.l.", "1029 PP.1.PP")], [("PayPal Europe S.a.r.l.", "1030 PP.1.PP . , Ihr Einkauf bei")]),
    # Die Bank nennt nur die Art der Buchung
    ([("Kartenzahlung", "Hofladen Birkental")], [("Kartenzahlung", "Schirme Nord")]),
    # Filialnummern, Rechtsformen und was die Karte dazuschreibt, trennen nicht
    ([("Fadenwerk GmbH 0412", "Debitk.1 2026-11-02T18:22"), ("Fadenwerk 0815", "Kartenzahlung Kasse Nord")], [("Tonwelle", "")]),
])
def test_a_question_is_about_one_recipient_and_purpose(conn, together, apart):
    book(conn, make_account(conn), *(tx(f"2026-11-{day:02}", -10 - day, *who) for day, who in enumerate((*together, *apart), 1)))
    lines = [f"{name}: {purpose}" for name, purpose in together]
    assert asked(conn) == sorted([sorted(lines), *([f"{name}: {purpose}"] for name, purpose in apart)])
    first = next(q for q in review.questions(conn)["questions"] if len(q["ids"]) == len(together) and q["transactions"][0]["purpose"] in dict(together).values()
                 and q["transactions"][0]["counterparty"] in dict(together))
    # Die Antwort gilt nur dafür: Kein anderer Empfänger, kein anderer Zweck klärt sich still mit.
    assert review.answer(conn, first["ids"], category_id(conn, "gifts"), first["modes"][0]) == 0
    assert asked(conn) == [[f"{name}: {purpose}"] for name, purpose in apart]


def test_other_purposes_are_asked_until_they_make_no_difference(conn):
    account = make_account(conn)
    for number, purpose in enumerate(("Apfel", "Birne", "Kirsche", "Pflaume"), 1):
        [new] = book(conn, account, tx(f"2026-0{number}-01", -10, "Hof Birkental", purpose))
        assert state(conn, new)[2] == 1
        [question] = review.questions(conn)["questions"]
        assert question["modes"][0] == "learn" and question["by_purpose"]
        if number > 1:
            assert question["suggestions"][0]["reason"].endswith("aber anderer Zweck")
        confirm(conn, new, "groceries")
    [new] = book(conn, account, tx("2026-10-01", -10, "Hof Birkental", "Quitte"))
    assert state(conn, new) == ("groceries", "learned", 0)


def test_always_covers_every_purpose_and_says_so(conn):
    book(conn, make_account(conn), tx("2026-11-01", -90, "Hof Birkental", "Apfel"), tx("2026-11-02", -10, "Hof Birkental", "Birne"),
         tx("2026-11-03", -50, "Xylo"))
    first, second, third = review.questions(conn)["questions"]
    assert [q["name"] for q in (first, second, third)] == ["Hof Birkental", "Hof Birkental", "Xylo"]  # aufeinander folgend
    assert (first["others"], third["others"], first["modes"], third["modes"]) == (1, 0, ["learn", "always", "once", "ask"], ["always", "once", "ask"])
    assert review.answer(conn, first["ids"], category_id(conn, "groceries"), "always") == 1


def test_part_of_a_question_can_be_answered(conn):
    ids = book(conn, make_account(conn), *(tx(f"2026-11-0{d}", -10 * d, "Hof Birkental") for d in (1, 2, 3)))
    assert review.answer(conn, ids[:1], category_id(conn, "gifts"), "once") == 0
    [question] = review.questions(conn)["questions"]
    assert question["ids"] == [ids[2], ids[1]]


def test_list_offers_same_purpose_and_whole_payee_separately(conn):
    first, same, *others = book(conn, make_account(conn), tx("2026-11-01", -90, "Erika Beispiel", "Anteil Ausflug"), tx("2026-12-01", -80, "Erika Beispiel", "Anteil Ausflug 2"),
                             tx("2026-12-02", -70, "Erika Beispiel", "Geschenk Elvira"), tx("2026-12-03", -60, "Erika Beispiel"))
    review.assign(conn, [first], category_id(conn, "travel"))
    assert review.similar(conn, first) == ([same], others)


def test_answered_questions_and_rules_are_offered_too(conn):
    ids = book(conn, make_account(conn), *(tx(f"2026-11-0{d}", -10 * d, "Hof Birkental") for d in (1, 2, 3, 4)))
    review.answer(conn, ids, category_id(conn, "groceries"), "always")
    conn.execute("UPDATE transactions SET category_source = 'rule' WHERE id = ?", (ids[3],))
    review.assign(conn, ids[:1], category_id(conn, "gifts"))
    assert review.similar(conn, ids[0]) == (ids[1:], [])
    undo = review.copy_to(conn, ids[0], ids[1:])
    assert {state(conn, i) for i in ids} == {("gifts", "manual", 0)}
    assert review.similar(conn, ids[0]) == ([], [])
    # Übernommenes ist keine Antwort auf eine Frage: „Letzte Antwort zurücknehmen“ überspringt es.
    assert review.undo_answer(conn, undo) is not None
    assert [state(conn, i)[:2] for i in ids] == [("gifts", "manual"), ("groceries", "manual"), ("groceries", "manual"), ("groceries", "rule")]
    undo = review.copy_to(conn, ids[0], ids[1:])
    assert review.undo_answer(conn)["choices"] == []  # die Antwort von oben
    assert review.undo_answer(conn) is None
    assert {state(conn, i)[0] for i in ids} == {"gifts"}


def test_offer_leaves_split_and_transferred_ones_alone(conn):
    first, split, moved, plain = book(conn, make_account(conn), *(tx(f"2026-11-0{d}", -10 * d, "Hof Birkental") for d in (1, 2, 3, 4)))
    conn.execute("INSERT INTO transaction_splits(transaction_id, category_id, amount_cents, note) VALUES (?, NULL, -2000, '')", (split,))
    conn.execute("UPDATE transactions SET category_id = ?, category_source = 'transfer' WHERE id = ?", (category_id(conn, "transfer"), moved))
    review.assign(conn, [first], category_id(conn, "gifts"))
    assert review.similar(conn, first) == ([plain], [])
    review.assign(conn, [first], category_id(conn, "saving"))  # bleibt eine Umbuchung
    assert review.similar(conn, first) == ([moved, plain], [])


def test_unknown_shop_is_only_offered_with_the_same_purpose(conn):
    paypal = "PayPal Europe S.a.r.l."
    first, same, _, bare, _ = book(conn, make_account(conn), tx("2026-11-01", -90, paypal, "PP.1.PP Klangbude"), tx("2026-11-02", -9, paypal, "PP.1.PP Klangbude"),
                                   tx("2026-11-03", -8, paypal, "PP.1.PP Moosgarten"), tx("2026-11-04", -7, paypal, "PP.1.PP"), tx("2026-11-05", -6, paypal, "PP.1.PP"))
    review.assign(conn, [first, bare], category_id(conn, "gifts"))
    assert review.similar(conn, first) == ([same], [])
    assert review.similar(conn, bare) == ([], [])


def test_unknown_shop_can_only_be_answered_once(conn):
    book(conn, make_account(conn), tx("2026-11-01", -90, "PayPal Europe S.a.r.l.", "PP.1.PP"), tx("2026-11-02", -9, "PayPal Europe S.a.r.l.", "PP.1.PP Klangbude"))
    assert [q["modes"] for q in review.questions(conn)["questions"]] == [["once"], ["learn", "once"]]


def test_same_account_with_another_name_only_suggests(conn):
    account = make_account(conn)
    [first] = book(conn, account, tx("2026-11-01", -80, "Hof Birkental", creditor_id="DE00ZZZ00000000001"))
    confirm(conn, first, "groceries", "always")
    [other] = book(conn, account, tx("2026-12-01", -15, "Schirme Nord", creditor_id="DE00ZZZ00000000001"))
    assert state(conn, other) == ("groceries", "learned", 1)
    assert row(conn, other)["category_reason"] == "Gleiche Gläubiger-ID wie „Hof Birkental“"


def test_answers_can_be_taken_back(conn):
    account = make_account(conn)
    ids = book(conn, account, *(tx(f"2026-11-0{d}", -10, "Hof Birkental") for d in (1, 2, 3)), tx("2026-11-05", -7, "Hof Birkental Bonn"),
               tx("2026-11-06", -99, "Xylo"))
    states = [row(conn, i) for i in ids]
    [first, second, third] = review.questions(conn)["questions"]
    assert (first["name"], len(second["ids"]), third["name"]) == ("Xylo", 3, "Hof Birkental Bonn")
    assert review.answer(conn, second["ids"], category_id(conn, "groceries"), "always") == 1  # die Filiale gleich mit
    assert review.open_count(conn) == {"questions": 1, "transactions": 1}
    review.answer(conn, [ids[-1]], category_id(conn, "gifts"), "once")
    assert review.open_count(conn)["questions"] == 0 and review.questions(conn)["undo"]
    assert review.undo_answer(conn) and state(conn, ids[-1]) == (None, None, 1)
    assert review.undo_answer(conn) and [row(conn, i) for i in ids] == states
    assert conn.execute("SELECT COUNT(*) FROM payee_choices").fetchone()[0] == 0
    assert not review.undo_answer(conn)


def test_taking_back_respects_later_changes(conn):
    [first] = book(conn, make_account(conn), tx("2026-11-01", -10, "Hof Birkental"))
    confirm(conn, first, "groceries")
    review.assign(conn, [first], category_id(conn, "gifts"))
    review.undo_answer(conn)
    assert state(conn, first) == ("gifts", "manual", 0)


def test_how_an_answer_lasts(conn):
    account = make_account(conn)
    once, always, ask = book(conn, account, tx("2026-11-01", -10, "Einmal"), tx("2026-11-01", -10, "Immer"), tx("2026-11-01", -10, "Jedesmal"))
    for tx_id, mode in ((once, "once"), (always, "always"), (ask, "ask")):
        confirm(conn, tx_id, "hobby", mode)
    new = book(conn, account, tx("2026-12-01", -10, "Einmal"), tx("2026-12-01", -10, "Immer"), tx("2026-12-01", -10, "Jedesmal"),
               tx("2026-12-02", -20, "Jedesmal"))
    assert [state(conn, i) for i in new] == [(None, None, 1), ("hobby", "learned", 0), ("hobby", "learned", 1), ("hobby", "learned", 1)]
    single = [q for q in review.questions(conn)["questions"] if q["name"] == "Jedesmal"]
    assert len(single) == 2 and all(q["each_time"] and q["modes"][0] == "ask" for q in single)  # jeder Umsatz einzeln
    # Wer „immer so“ widerspricht, hebt es auf.
    review.assign(conn, [new[1]], category_id(conn, "gifts"))
    assert [r["name"] for r in conn.execute("SELECT name FROM payee_choices")] == ["Jedesmal"]


def test_existing_transactions_raise_no_questions(conn):
    """Nach der Aktualisierung: Vorhandenes bleibt, wie es ist. Zweifelhaftes gibt es nur auf Wunsch."""
    account = make_account(conn)
    ids = book(conn, account, tx("2026-01-01", -900, "Erika Beispiel", "Miete"), tx("2026-01-02", -20, "REWE"), tx("2026-01-03", -5, "Xylo"))
    conn.execute("UPDATE transactions SET review = 0, auto_signal = NULL, auto_category_id = NULL")
    before = [state(conn, i)[:2] for i in ids]
    assert review.questions(conn)["questions"] == []
    review.show_older(conn, True)
    result = review.questions(conn)
    assert [(q["name"], q["older"]) for q in result["questions"]] == [("Erika Beispiel", True), ("Xylo", True)]
    assert result["questions"][0]["suggestions"][0]["reason"] == "Bisherige Zuordnung" and result["older_count"] == 2
    assert review.open_count(conn)["questions"] == 0  # kein Hinweis auf der Übersicht
    recategorize(conn)
    assert [state(conn, i)[:2] for i in ids] == before
    review.show_older(conn, False)
    assert review.questions(conn)["questions"] == [] and [state(conn, i)[:2] for i in ids] == before


def test_learned_entries_can_be_forgotten(conn):
    account = make_account(conn)
    ids = book(conn, account, tx("2026-11-01", -10, "Hof Birkental"), tx("2026-11-02", -10, "Laden Nord"))
    confirm(conn, ids[0], "groceries", "always")
    confirm(conn, ids[1], "hobby")
    [farm, shop] = review.learned(conn)
    assert (farm["name"], farm["mode"], farm["count"], farm["categories"][0]["name"]) == ("Hof Birkental", "always", 1, "Supermarkt")
    assert shop["mode"] == "learn"
    review.forget(conn, farm["payee_key"], farm["incoming"])
    assert [e["name"] for e in review.learned(conn)] == ["Laden Nord"]
    assert state(conn, ids[0]) == ("groceries", "manual", 0)  # Die Zuordnung selbst bleibt.
    [new] = book(conn, account, tx("2026-12-01", -10, "Hof Birkental"))
    assert state(conn, new)[2] == 1


def test_only_the_user_teaches(conn):
    """Eigene Vermutungen dürfen sich nicht selbst bestätigen."""
    account = make_account(conn)
    book(conn, account, *(tx(f"2026-11-{d:02}", -10, "Erika Beispiel", "Miete") for d in range(1, 9)))
    assert review.learned(conn) == [] and Categorizer(conn).memory.reliability("keyword_purpose") < 0.9


def test_deleting_a_category_forgets_its_choices(client, vault):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_date": "2026-01-01"}).json()["id"]
    body = {"account_id": account, "booking_date": "2026-11-01", "amount_cents": -500, "counterparty": "Hof Birkental"}
    first = client.post("/api/transactions", json=body).json()["id"]
    own = client.post("/api/categories", json={"name": "Hofladen"}).json()["id"]
    answered = client.post("/api/review/answer", json={"ids": [first], "category_id": own, "mode": "always"})
    assert answered.json() == {"also_cleared": 0}
    with vault.session() as conn:
        target = category_id(conn, "groceries")
    client.delete(f"/api/categories/{own}", params={"move_to": target})
    second = client.post("/api/transactions", json={**body, "booking_date": "2026-11-02"}).json()["id"]
    item = next(t for t in client.get("/api/transactions").json()["items"] if t["id"] == second)
    assert (item["category_id"], item["review"]) == (target, 0) and "Hof Birkental" in item["category_reason"]
    client.delete(f"/api/categories/{target}")
    assert client.get("/api/learned").json()["entries"] == []
    assert client.post("/api/review/undo").status_code == 200  # Die Kategorie gibt es nicht mehr, das stört nicht.


def test_questions_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_date": "2026-01-01"}).json()["id"]
    body = {"account_id": account, "booking_date": "2026-11-01", "amount_cents": -500, "counterparty": "Hof Birkental"}
    tx_id = client.post("/api/transactions", json=body).json()["id"]
    assert client.get("/api/dashboard").json()["review"] == {"questions": 1, "transactions": 1}
    assert client.get("/api/dashboard").json()["uncategorized_count"] == 0  # nicht doppelt melden
    assert client.get("/api/transactions", params={"category": "review"}).json()["total"] == 1
    [question] = client.get("/api/review").json()["questions"]
    assert question["ids"] == [tx_id] and question["transactions"][0]["account_name"] == "Bar"
    assert client.post("/api/review/answer", json={"ids": [tx_id], "category_id": 99_999}).status_code == 404
    assert client.post("/api/review/undo").status_code == 409
    entry = {"payee_key": "hof birkental", "incoming": False}
    assert client.put("/api/learned", json={**entry, "mode": "ask"}).status_code == 404
    category = next(c["id"] for c in client.get("/api/categories").json() if c["slug"] == "groceries")
    client.post("/api/review/answer", json={"ids": [tx_id], "category_id": category, "mode": "learn"})
    assert client.put("/api/learned", json={**entry, "mode": "always"}).status_code == 200
    assert client.get("/api/learned").json()["entries"][0]["mode"] == "always"
    assert client.post("/api/learned/forget", json=entry).status_code == 200


def test_upgrade_keeps_assignments(config, monkeypatch):
    """Datenbank der Version 0.6.0: nichts verschiebt sich, nichts steht plötzlich zur Prüfung an."""
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:8])
        db.init_db(config.db_path)
    raw = db.connect(config.db_path)
    raw.executescript("""
        INSERT INTO accounts(id, name, type, created_at) VALUES (1, 'Giro', 'giro', 'x');
        INSERT INTO categories(id, slug, name, kind) VALUES (1, 'groceries', 'Lebensmittel', 'expense'), (2, NULL, 'Haushalt', 'expense');
        INSERT INTO transactions(id, account_id, booking_date, amount_cents, counterparty, counterparty_key, category_id, category_source, fingerprint, source, created_at)
            VALUES (1, 1, '2026-10-01', -1000, 'Rewe Bonn', 'rewe bonn', 2, 'manual', 'a', 'csv', 'x'),
                   (2, 1, '2026-10-02', -500, 'Rewe Köln', 'rewe koeln', 1, 'keyword', 'b', 'csv', 'x'),
                   (3, 1, '2026-10-02', -500, 'Xylo', 'xylo', NULL, NULL, 'c', 'csv', 'x');
    """)
    raw.commit()
    raw.close()
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        assert [tuple(r) for r in conn.execute("SELECT category_id, category_source, review, learn FROM transactions ORDER BY id")] == [
            (2, "manual", 0, 1), (1, "keyword", 0, 1), (None, None, 0, 1)]
        [new] = book(conn, 1, tx("2026-12-01", -9, "Rewe Ulm"))
        assert row(conn, new)["category_id"] == 2  # Aus der früheren Zuordnung von Hand gelernt


def test_upgrade_from_0_7_0_knows_whole_names(config, monkeypatch):
    """Festlegungen galten für die ersten drei Wörter eines Namens. Jetzt gelten sie nur noch für den Empfänger, bei dem sie entstanden."""
    school, graves = "Kasse der Gemeinde Musterdorf Musikschule", "Kasse der Gemeinde Musterdorf Friedhof"
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:12])
        db.init_db(config.db_path)
    raw = db.connect(config.db_path)
    raw.executescript(f"""
        INSERT INTO accounts(id, name, type, created_at) VALUES (1, 'Giro', 'giro', 'x');
        INSERT INTO categories(id, name, kind) VALUES (1, 'Musik', 'expense'), (2, 'Früher', 'expense');
        INSERT INTO transactions(id, account_id, booking_date, amount_cents, counterparty, counterparty_key, category_id, category_source, fingerprint, source, created_at)
            VALUES (1, 1, '2026-10-01', -1000, '{school}', 'kasse der gemeinde', 1, 'manual', 'a', 'csv', 'x');
        INSERT INTO payee_choices VALUES ('kasse der gemeinde', 0, '{school}', 'always', 1, 'x'), ('xylo', 0, 'Xylo', 'ask', NULL, 'x');
        INSERT INTO assignment_log(kind, changes, created_at) VALUES ('answer', '{{"transactions": [], "payees": [["kasse der gemeinde", 0]], "created": null,
            "choices": [{{"payee_key": "kasse der gemeinde", "incoming": 0, "name": "{school}", "mode": "always", "category_id": 2, "created_at": "x"}}]}}', 'x');
    """)
    raw.commit()
    raw.close()
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        def choices():
            return [tuple(r) for r in conn.execute("SELECT payee_key, category_id FROM payee_choices ORDER BY payee_key")]

        whole = "kasse der gemeinde musterdorf musikschule"
        assert choices() == [(whole, 1), ("xylo", None)]
        known, other = book(conn, 1, tx("2026-12-01", -9, school), tx("2026-12-01", -9, graves))
        assert (row(conn, known)["category_id"], row(conn, known)["review"], row(conn, other)["review"]) == (1, 0, 1)
        assert review.undo_answer(conn) and choices() == [(whole, 2), ("xylo", None)]


def test_learned_entry_leads_to_exactly_its_transactions(client):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_date": "2026-01-01"}).json()["id"]
    ids = [client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-11-01", "amount_cents": -500, "counterparty": name}).json()["id"]
           for name in ("Kasse der Gemeinde Musterdorf Musikschule", "Kasse der Gemeinde Musterdorf Friedhof")]
    category = next(c["id"] for c in client.get("/api/categories").json() if c["slug"] == "gifts")
    client.post("/api/review/answer", json={"ids": ids[:1], "category_id": category, "mode": "always"})
    [entry] = client.get("/api/learned").json()["entries"]
    shown = client.get("/api/transactions", params={"payee": entry["payee_key"]}).json()["items"]
    assert [t["id"] for t in shown] == ids[:1]
