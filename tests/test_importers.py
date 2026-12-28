from datetime import date

import pytest
import samples

from finanzen.importers import StatementError, generic_csv, parse_file
from finanzen.money import parse_amount, parse_date


@pytest.mark.parametrize(("text", "cents"), [
    ("-1.234,56 €", -123456), ("1,234.56", 123456), ("12,5", 1250), ("−3", -300), ("2.500", 250000), ("0,01", 1),
    ("+7,00 EUR", 700), ("15,20-", -1520), ("1.234.567,89", 123456789), ("12.34", 1234), ("-0,5", -50),
])
def test_parse_amount(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "1,2,3", "--5", "€"])
def test_parse_amount_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_amount(text)


def test_parse_date():
    assert parse_date("03.02.26") == parse_date("2026-02-03") == parse_date("03.02.2026") == date(2026, 2, 3)
    with pytest.raises(ValueError):
        parse_date("31.02.2026")


def test_dkb_giro():
    s = parse_file(samples.DKB_GIRO.encode())
    assert (s.format, s.account_type, s.iban) == ("DKB Konto", "giro", "DE02120300000000202051")
    assert (s.balance_cents, s.balance_date) == (123456, date(2026, 12, 20))
    assert s.pending_skipped == 1
    rewe, salary, power = s.transactions
    assert (rewe.counterparty, rewe.amount_cents, rewe.booking_date) == ("REWE Markt GmbH", -4567, date(2026, 12, 18))
    # Beim Eingang zählt der Absender, nicht der Kontoinhaber.
    assert (salary.counterparty, salary.amount_cents) == ("Muster AG", 250000)
    assert (power.purpose, power.creditor_id, power.mandate_ref) == ('Abschlag; Strom "Dezember"', "DE11ZZZ00000000001", "SW-1001")


def test_dkb_giro_with_comma_delimiter():
    text = samples.DKB_GIRO.replace('";"', '","')
    assert len(parse_file(text.encode()).transactions) == 3


def test_dkb_visa():
    s = parse_file(samples.DKB_VISA.encode())
    assert (s.account_type, s.card_last4, s.balance_cents) == ("credit_card", "4711", -12040)
    assert s.transactions[1].original_amount == "-101,00 CHF"
    assert s.transactions[1].booking_date == date(2026, 12, 12)


def test_dkb_old_formats():
    giro = parse_file(samples.DKB_GIRO_OLD.encode("iso-8859-1"))
    assert giro.format == "DKB Konto (altes Format)"
    assert giro.transactions[0].counterparty == "Bäckerei Müller"
    assert giro.transactions[0].amount_cents == -101234
    assert (giro.iban, giro.balance_cents) == ("DE02120300000000202051", 98765)
    visa = parse_file(samples.DKB_VISA_OLD.encode("iso-8859-1"))
    assert (visa.card_last4, visa.transactions[0].amount_cents) == ("4711", -5510)


def test_dkb_savings_account_is_recognised():
    text = samples.DKB_GIRO.replace('"Girokonto"', '"Tagesgeld"')
    assert parse_file(text.encode()).account_type == "savings"


def test_generic_csv_guesses_columns():
    text = samples.OTHER_BANK
    assert parse_file(text.encode()) is None
    mapping = generic_csv.guess_mapping(text)
    assert (mapping.delimiter, mapping.header_row, mapping.booking_date, mapping.amount) == (";", 1, 0, 4)
    s = generic_csv.parse(text, mapping)
    assert [t.amount_cents for t in s.transactions] == [-2340, 1500]
    assert "1 Zeile(n)" in s.warnings[0]


def test_generic_csv_debit_credit_columns():
    text = "Datum,Beschreibung,Soll,Haben\n2026-12-01,Laden,\"12,00\",\n2026-12-02,Lohn,,\"100,00\"\n"
    s = generic_csv.parse(text, generic_csv.guess_mapping(text))
    assert [t.amount_cents for t in s.transactions] == [-1200, 10000]


def test_mt940_separates_iban_and_handles_reversal():
    s = parse_file(samples.MT940.encode())
    power, salary, reversal = s.transactions
    assert power.counterparty == "Stadtwerke Musterstadt GmbH"
    assert power.counterparty_iban == "DE21500500009876543210"
    assert (power.creditor_id, power.mandate_ref, power.purpose) == ("DE98ZZZ09999999999", "M-99", "Rechnung 4711")
    assert salary.amount_cents == 250000
    assert reversal.amount_cents == -1000
    assert (s.balance_cents, s.balance_date) == (348556, date(2026, 12, 4))


def test_camt():
    s = parse_file(samples.CAMT.encode())
    club, a, b = s.transactions
    assert (club.counterparty, club.amount_cents, club.purpose) == ("Sportverein Musterstadt", -3000, "Beitrag 2026")
    assert (club.creditor_id, club.mandate_ref, club.counterparty_iban) == ("DE11ZZZ00000000009", "M-1", "DE21500500009876543210")
    assert [(t.counterparty, t.amount_cents) for t in (a, b)] == [("A", 1000), ("B", 2000)]
    assert s.balance_cents == 50010


def test_mt940_with_several_statements():
    later = samples.MT940.replace(":61:2612", ":61:2701").replace(":60F:C2612", ":60F:C2701").replace(":62F:C2612", ":62F:C2701")
    both = parse_file(f"{samples.MT940}\r\n{later}".encode())  # zwei Zeiträume desselben Kontos
    assert len(both.transactions) == 6 and both.balance_date == date(2027, 1, 4)
    other = later.replace(":25:12030000/0000202051", ":25:12030000/0000777777")
    with pytest.raises(StatementError, match="mehrere Konten"):
        parse_file(f"{samples.MT940}\r\n{other}".encode())


def test_camt_with_several_accounts():
    report = samples.CAMT[samples.CAMT.index("<Rpt>"):samples.CAMT.index("</BkToCstmrAcctRpt>")]
    assert len(parse_file(samples.CAMT.replace(report, report * 2).encode()).transactions) == 6
    other = report.replace("DE02120300000000202051", "DE75512108001245126199")
    with pytest.raises(StatementError, match="mehrere Konten"):
        parse_file(samples.CAMT.replace(report, report + other).encode())


@pytest.mark.parametrize("data", [
    samples.CAMT.replace("EUR", "USD"),
    samples.CAMT.replace('<Ntry><Amt Ccy="EUR">30.00', '<Ntry><Amt Ccy="USD">30.00', 1),
    samples.MT940.replace("EUR", "USD"),
])
def test_foreign_currency_is_refused_not_taken_for_euros(data):
    with pytest.raises(StatementError, match="Beträge in USD"):
        parse_file(data.encode())


def test_camt_details_may_name_the_original_currency():
    paid = samples.CAMT.replace("<TxDtls><Refs>", '<TxDtls><AmtDtls><InstdAmt><Amt Ccy="USD">33.00</Amt></InstdAmt></AmtDtls><Refs>', 1)
    assert parse_file(paid.encode()).transactions[0].amount_cents == -3000


def test_xml_with_external_entity_reads_no_files(tmp_path):
    secret = tmp_path / "geheim.txt"
    secret.write_text("GEHEIM")
    xml = samples.CAMT.replace('<?xml version="1.0" encoding="UTF-8"?>',
                               f'<!DOCTYPE Document [<!ENTITY x SYSTEM "{secret.as_uri()}">]>').replace("Beitrag", "&x;")
    assert all("GEHEIM" not in t.purpose for t in parse_file(xml.encode()).transactions)


@pytest.mark.parametrize("data", [b"", b"%PDF-1.7", b"PK\x03\x04abc", b"<html></html>", b"<Document"])
def test_unusable_files_are_explained(data):
    with pytest.raises(StatementError):
        parse_file(data)


@pytest.mark.parametrize("data", [
    samples.CAMT.replace('<Ntry><Amt Ccy="EUR">30.00</Amt>', "<Ntry>", 1),  # Buchung ohne Betrag
    samples.CAMT.replace("<Dt>2026-12-03</Dt>", "<Dt>2026-13-03</Dt>"),
    samples.CAMT.replace(">500.10<", ">viel<"),
    samples.MT940.replace(":61:2612021202", ":61:2613321202"),
    samples.MT940.replace(":62F:C261204", ":62F:C269904"),
    '"Buchungstag;Betrag\n' + "x;1\n" * 40_000,  # nie geschlossenes Anführungszeichen
    "a;;\n;b;\n;;c\n",
])
def test_damaged_files_are_reported_not_raised(data):
    with pytest.raises(StatementError) as error:
        if parse_file(data.encode()) is None:
            generic_csv.parse(data, generic_csv.guess_mapping(data))
    assert str(error.value)


def test_csv_with_old_mac_line_endings():
    assert len(parse_file(samples.DKB_GIRO.replace("\n", "\r").encode()).transactions) == 3
    text = samples.OTHER_BANK.replace("\n", "\r")
    assert len(generic_csv.parse(text, generic_csv.guess_mapping(text)).transactions) == 2


@pytest.mark.parametrize("text", ["9" * 40, "1" + "0" * 16])
def test_absurd_amounts_are_rejected(text):
    with pytest.raises(ValueError):
        parse_amount(text)
