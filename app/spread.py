"""Spreading a big purchase over the days it covers, so one month does not carry what several months used.

A bag of feed bought for two months, a pen built to last five years: the expense says how many days it covers, and every
report counts only the part that belongs to the days being looked at. Money spent for a single batch or animal is counted
when it is spent (it belongs to that batch or animal whatever the date).
"""
from __future__ import annotations

from datetime import date, timedelta

PRESETS = {"day": 1, "week": 7, "month": 30, "2 months": 61, "3 months": 91, "6 months": 182, "year": 365, "3 years": 1096, "5 years": 1826}


def cum(amount: int, spent_on: date, covers: int | None, day: date) -> int:
    """How much of the expense belongs to days up to and including `day`."""
    n = covers or 1
    if day < spent_on:
        return 0
    if n <= 1 or day >= spent_on + timedelta(days=n - 1):
        return amount
    return amount * ((day - spent_on).days + 1) // n


def recognised(amount: int, spent_on: date, covers: int | None, d1: date, d2: date) -> int:
    """The part of an expense that belongs to the days d1..d2."""
    return cum(amount, spent_on, covers, d2) - cum(amount, spent_on, covers, d1 - timedelta(days=1))


def prepaid(amount: int, spent_on: date, covers: int | None, today: date) -> int:
    """What is paid but belongs to days after today."""
    return amount - cum(amount, spent_on, covers, today)


def months_of(spent_on: date, covers: int | None):
    """(first day, last day) of each calendar month an expense reaches."""
    from calendar import monthrange

    last = spent_on + timedelta(days=(covers or 1) - 1)
    y, m = spent_on.year, spent_on.month
    while (y, m) <= (last.year, last.month):
        yield date(y, m, 1), date(y, m, monthrange(y, m)[1])
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def overlaps(spent_on: date, covers: int | None, d1: date, d2: date) -> bool:
    return spent_on <= d2 and spent_on + timedelta(days=(covers or 1) - 1) >= d1
