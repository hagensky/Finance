"""CAMT.052/CAMT.053 (ISO 20022) – das XML-Auszugsformat deutscher Banken."""

from __future__ import annotations

from datetime import date

from lxml import etree

from ..money import to_cents
from .base import ParsedStatement, RawTransaction, StatementError, check_euro, check_one_account


def _root(data: bytes):
    # Keine externen Entitäten, kein Netzwerkzugriff: Dateien können aus beliebiger Quelle stammen.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise StatementError("Die XML-Datei ist beschädigt oder unvollständig.") from exc
    for element in root.iter():
        if isinstance(element.tag, str) and "}" in element.tag:
            element.tag = element.tag.split("}", 1)[1]
    return root


def _text(node, *paths: str) -> str:
    for path in paths:
        found = node.findtext(path)
        if found and found.strip():
            return found.strip()
    return ""


def _date(node, path: str) -> date | None:
    value = _text(node, f"{path}/Dt", f"{path}/DtTm")
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError as exc:
        raise StatementError(f"Die XML-Datei enthält ein ungültiges Datum: {value[:20]}") from exc


def _cents(amount_text: str, where: str) -> int:
    try:
        return to_cents(amount_text)
    except ValueError as exc:
        raise StatementError(f"In der XML-Datei fehlt ein lesbarer Betrag ({where}).") from exc


def _signed(node, amount_text: str, where: str) -> int:
    cents = _cents(amount_text, where)
    return -cents if _text(node, "CdtDbtInd") == "DBIT" else cents


def _entry(entry) -> list[RawTransaction]:
    status = _text(entry, "Sts/Cd", "Sts")
    if status and status != "BOOK":
        return []
    booking = _date(entry, "BookgDt") or _date(entry, "ValDt")
    if booking is None:
        return []
    where = f"Buchung vom {booking:%d.%m.%Y}"
    total = _signed(entry, _text(entry, "Amt"), where)
    incoming = total > 0
    details = entry.findall("NtryDtls/TxDtls")
    amounts = [_text(d, "Amt", "AmtDtls/TxAmt/Amt") for d in details]
    # Sammelbuchungen nur zerlegen, wenn die Einzelbeträge vollständig sind und aufgehen.
    split = len(details) > 1 and all(amounts) and sum(_cents(a, where) for a in amounts) == abs(total)
    if not split:
        details = details[:1] or [None]

    result = []
    for detail in details:
        amount = total
        if split:
            cents = _cents(_text(detail, "Amt", "AmtDtls/TxAmt/Amt"), where)
            amount = cents if incoming else -cents
        tx = RawTransaction(
            booking_date=booking,
            value_date=_date(entry, "ValDt"),
            amount_cents=amount,
            booking_type=_text(entry, "AddtlNtryInf"),
        )
        if detail is not None:
            party, account = ("Dbtr", "DbtrAcct") if incoming else ("Cdtr", "CdtrAcct")
            ultimate = _text(detail, f"RltdPties/Ultmt{party}/Nm", f"RltdPties/Ultmt{party}/Pty/Nm")
            tx.counterparty = _text(detail, f"RltdPties/{party}/Nm", f"RltdPties/{party}/Pty/Nm") or ultimate
            tx.counterparty_iban = _text(detail, f"RltdPties/{account}/Id/IBAN")
            tx.purpose = " ".join(
                (u.text or "").strip() for u in detail.findall("RmtInf/Ustrd")
            ) or _text(detail, "RmtInf/Strd/CdtrRefInf/Ref", "AddtlTxInf")
            tx.mandate_ref = _text(detail, "Refs/MndtId")
            tx.end_to_end_ref = _text(detail, "Refs/EndToEndId")
            if not incoming:
                tx.creditor_id = _text(
                    detail, "RltdPties/Cdtr/Id/PrvtId/Othr/Id", "RltdPties/Cdtr/Pty/Id/PrvtId/Othr/Id"
                )
            tx.__post_init__()  # Texte erneut bereinigen
        result.append(tx)
    return result


def parse_bytes(data: bytes) -> ParsedStatement:
    root = _root(data)
    reports = root.findall(".//Stmt") + root.findall(".//Rpt")
    if not reports:
        raise StatementError("Die XML-Datei enthält keinen CAMT-Kontoauszug (camt.052/camt.053).")
    check_one_account({iban for report in reports if (iban := _text(report, "Acct/Id/IBAN"))})
    # Nur der gebuchte Betrag zählt. In den Einzelheiten darf der ursprüngliche in einer anderen Währung stehen.
    check_euro({amount.get("Ccy", "") for report in reports for amount in (*report.findall("Ntry/Amt"), *report.findall("Bal/Amt"))})
    statement = ParsedStatement(format="CAMT")
    for report in reports:
        statement.iban = statement.iban or _text(report, "Acct/Id/IBAN")
        statement.institution = statement.institution or _text(report, "Acct/Svcr/FinInstnId/Nm")
        for entry in report.findall("Ntry"):
            statement.transactions.extend(_entry(entry))
        for balance in report.findall("Bal"):
            kind = _text(balance, "Tp/CdOrPrtry/Cd")
            if kind in ("CLBD", "ITBD"):
                day = _date(balance, "Dt")
                if day and (statement.balance_date is None or day >= statement.balance_date):
                    statement.balance_date = day
                    statement.balance_intraday = kind == "ITBD"
                    statement.balance_cents = _signed(balance, _text(balance, "Amt"), f"Kontostand vom {day:%d.%m.%Y}")
    statement.account_name = f"{statement.institution or 'Konto'} …{statement.iban[-4:]}" if statement.iban else ""
    return statement
