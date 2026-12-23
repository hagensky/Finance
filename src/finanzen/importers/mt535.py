"""Depotaufstellungen nach MT535, wie sie Banken über FinTS liefern."""

from __future__ import annotations

import re
from decimal import Decimal

from ..money import to_cents
from ..textnorm import clean
from .base import Position

_NUMBER = r"(N?)(\d+(?:,\d*)?)"


def parse_positions(parts: list[str]) -> list[Position]:
    """Depotaufstellung auswerten. Die Bank darf sie an beliebiger Stelle in Teile trennen.

    Wirft ValueError, wenn die Aufstellung nicht verlässlich lesbar ist: lieber kein Depotwert als ein falscher.
    """
    text = ""
    for part in parts:
        if text and not text.endswith("\n") and re.match(r":\d{2}[A-Z]?:", part):
            text += "\n"  # Der Teil endet mit einer ganzen Zeile, nur der Umbruch fehlt.
        text += part
    fields = _fields(text)
    positions, block = [], None
    for tag, value in fields:
        if (tag, value) == ("16R", "FIN"):
            if block is not None:
                raise ValueError("Die Depotaufstellung ist unvollständig.")
            block = []
        elif (tag, value) == ("16S", "FIN") and block is not None:
            positions.append(_position(block))
            block = None
        elif block is not None:
            block.append((tag, value))
    if block is not None or (not positions and ("17B", ":ACTI//N") not in fields):
        raise ValueError("Die Depotaufstellung ist unvollständig.")
    return positions


def _fields(text: str) -> list[tuple[str, str]]:
    """':35B:ISIN …' samt Fortsetzungszeilen → ('35B', 'ISIN …')."""
    fields: list[tuple[str, str]] = []
    for line in text.replace("@@", "\n").splitlines():
        start = re.match(r":(\d{2}[A-Z]?):(.*)$", line)
        if start:
            fields.append((start.group(1), start.group(2).strip()))
        elif fields and line.strip() not in ("", "-"):
            fields[-1] = (fields[-1][0], f"{fields[-1][1]}\n{line.strip()}")
    return fields


def _position(block: list[tuple[str, str]]) -> Position:
    def find(tag: str, pattern: str) -> re.Match | None:
        return next((m for t, v in block if t == tag and (m := re.match(pattern, v))), None)

    def number(sign: str, digits: str) -> Decimal:
        return Decimal(digits.rstrip(",").replace(",", ".")) * (-1 if sign else 1)

    lines = next((v for t, v in block if t == "35B"), "").split("\n")
    isin = re.match(r"(?:ISIN\s+)?([A-Z]{2}[A-Z0-9]{9}\d)\b", lines[0])
    name = clean(" ".join(line for line in lines[1:] if not line.startswith("/")))
    wkn = next((line[4:] for line in lines if line.startswith("/DE/")), "")

    units = find("93B", rf":AGGR//UNIT/{_NUMBER}")
    quantity = number(*units.groups()) if units else Decimal(0)
    price = find("90B", rf":MRKT//ACTU/EUR{_NUMBER}")
    price = number(*price.groups()) if price else None
    value = find("19A", rf":HOLD//([A-Z]{{3}}){_NUMBER}")
    if value and value.group(1) != "EUR":
        raise ValueError("Der Wert einer Position steht nicht in Euro.")
    if value:
        cents = to_cents(number(*value.groups()[1:]))
    elif quantity and price is not None:
        cents = to_cents(quantity * price)
    else:
        raise ValueError("Zu einer Position fehlt der Wert.")
    # Einstandskurs je Stück, in der zweiten Zeile des Felds: "223,97+EUR"
    cost = find("70E", rf":HOLD//[^\n]*\n2{_NUMBER}\+EUR\b")

    # Anleihen kommen als Nennwert, Kurse auch in Prozent oder Fremdwährung. Maßgeblich ist der Wert der Position.
    if not quantity:
        quantity, price = Decimal(1), Decimal(cents) / 100
    elif price is None or to_cents(quantity * price) != cents:
        price = (Decimal(cents) / 100 / quantity).quantize(Decimal("1.00000000"))
    return Position(name or wkn or (isin.group(1) if isin else "") or "Unbenannte Position", isin.group(1) if isin else "",
                    quantity, price, cents, to_cents(quantity * number(*cost.groups())) if cost and units else None)
