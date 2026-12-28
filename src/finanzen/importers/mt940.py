"""MT940/SWIFT-Kontoauszüge – als Datei und als Rohdaten aus dem FinTS-Abruf."""

from __future__ import annotations

import re
from datetime import date

import mt940

from ..money import parse_amount, parse_date, to_cents
from .base import ParsedStatement, RawTransaction, check_euro, check_one_account

# Die Voreinstellungen von mt-940 5.x kleben die IBAN an den Namen und geben zurückgebuchten
# Gutschriften ("RC") das falsche Vorzeichen.
_OPTIONS = mt940.Options(
    applicant_iban=True, reversal_sign=True, unbounded_details=True, merge_keeps_values=True,
    strip_bom=True, gvc_leading_text=True,
)


def looks_like_mt940(text: str) -> bool:
    return bool(re.search(r"^:60[FM]:", text, re.MULTILINE)) and ":61:" in text


def parse_transactions(text: str) -> list[RawTransaction]:
    text = text.replace("@@", "\r\n").replace("-0000", "+0000")
    if not text.strip():
        return []
    result = []
    for tx in mt940.models.Transactions(options=_OPTIONS).parse(text):
        data = tx.data
        amount = data.get("amount")
        if amount is None:
            continue
        booking = data.get("entry_date") or data.get("guessed_entry_date") or data["date"]
        iban = data.get("applicant_iban") or data.get("gvc_applicant_iban") or ""
        purpose = " ".join(p for p in (data.get("purpose"), data.get("additional_purpose")) if p)
        result.append(
            RawTransaction(
                booking_date=_plain_date(booking),
                value_date=_plain_date(data["date"]),
                amount_cents=to_cents(amount.amount),
                counterparty=data.get("applicant_name") or "",
                counterparty_iban=iban if re.match(r"^[A-Z]{2}\d{2}", iban) else "",
                purpose=purpose or (data.get("transaction_details") or "" if not data.get("applicant_name") else ""),
                booking_type=data.get("posting_text") or "",
                creditor_id=data.get("applicant_creditor_id") or "",
                mandate_ref=data.get("additional_position_reference") or "",
                end_to_end_ref=data.get("end_to_end_reference") or "",
            )
        )
    return result


def _plain_date(value) -> date:
    return date(value.year, value.month, value.day)


def parse(text: str) -> ParsedStatement | None:
    if not looks_like_mt940(text):
        return None
    # Auszüge mehrerer Tage stehen oft in einer Datei, mehrere Konten ließen sich darin nicht auseinanderhalten.
    accounts = [a.strip() for a in re.findall(r"^:25:(.+)$", text, re.MULTILINE)]
    check_one_account({re.sub(r"\s", "", a).upper() for a in accounts})
    check_euro(set(re.findall(r"^:6[02][FM]:[CD]\d{6}([A-Z]{3})", text, re.MULTILINE)))
    statement = ParsedStatement(format="MT940", transactions=parse_transactions(text))
    if accounts:
        iban = re.search(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", accounts[0])
        statement.iban = iban.group(0) if iban else ""
        statement.account_name = f"Konto {accounts[0][-10:]}"
    closing = re.findall(r"^:62F:([CD])(\d{6})[A-Z]{3}([\d,]+)", text, re.MULTILINE)
    if closing:
        sign, day, amount = max(closing, key=lambda c: c[1])
        statement.balance_cents = parse_amount(amount) * (-1 if sign == "D" else 1)
        statement.balance_date = parse_date(f"20{day}")
    return statement
