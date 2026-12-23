"""Terminrechnung für wiederkehrende Zahlungen."""

from __future__ import annotations

import calendar
from collections.abc import Iterator
from datetime import date, timedelta

# Intervall → (Tage, Monate); genau eines ist gesetzt.
INTERVALS: dict[str, tuple[int, int]] = {
    "weekly": (7, 0),
    "biweekly": (14, 0),
    "monthly": (0, 1),
    "bimonthly": (0, 2),
    "quarterly": (0, 3),
    "halfyearly": (0, 6),
    "yearly": (0, 12),
}
APPROX_DAYS = {name: days or months * 30.44 for name, (days, months) in INTERVALS.items()}
PER_MONTH = {name: 30.44 / days for name, days in APPROX_DAYS.items()}


def add_months(day: date, months: int, preferred_day: int | None = None) -> date:
    """Monate addieren; der 31. wird in kurzen Monaten zum Monatsletzten."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    wanted = preferred_day or day.day
    return date(year, month + 1, min(wanted, calendar.monthrange(year, month + 1)[1]))


def occurrences(anchor: date, interval: str, start: date, end: date) -> Iterator[date]:
    """Alle Termine zwischen start und end (einschließlich), vom Ankertermin aus vor- und zurückgerechnet."""
    if interval == "once":
        if start <= anchor <= end:
            yield anchor
        return
    days, months = INTERVALS[interval]
    if days:
        step = (start - anchor).days // days
        current = anchor + timedelta(days=step * days)
        while current <= end:
            if current >= start:
                yield current
            current += timedelta(days=days)
        return
    step = ((start.year - anchor.year) * 12 + start.month - anchor.month) // months - 1
    while True:
        current = add_months(anchor, step * months, anchor.day)
        if current > end:
            return
        if current >= start:
            yield current
        step += 1


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])
