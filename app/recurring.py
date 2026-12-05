"""Repeating costs: set once, posted as normal expenses on each due date (and caught up if the farm computer was off)."""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, production
from .errors import BusinessError
from .models import Department, Recurring, User

FREQUENCIES = ("weekly", "monthly")


def advance(d: date, frequency: str, anchor_day: int) -> date:
    if frequency == "weekly":
        return d + timedelta(days=7)
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return date(y, m, min(anchor_day, calendar.monthrange(y, m)[1]))


def create(db: Session, user: User, *, label: str, category: str, amount_kobo: int, frequency: str, first_due: date, department_id: int | None = None, supplier: str = "") -> Recurring:
    if not label.strip():
        raise BusinessError("Give the repeating cost a name.")
    if category not in production.EXPENSE_CATEGORIES:
        raise BusinessError(f"Category must be one of: {', '.join(production.EXPENSE_CATEGORIES)}.")
    if amount_kobo <= 0:
        raise BusinessError("The amount must be more than zero.")
    if frequency not in FREQUENCIES:
        raise BusinessError("It repeats weekly or monthly.")
    if department_id is not None and db.get(Department, department_id) is None:
        raise BusinessError("That department was not found.")
    if first_due < clock.local_today() - timedelta(days=400):
        raise BusinessError("The first date is too far back.")
    r = Recurring(label=label.strip()[:80], category=category, amount_kobo=amount_kobo, frequency=frequency, next_due=first_due, department_id=department_id,
                  supplier=supplier.strip()[:80], created_by=user.id)
    db.add(r)
    db.flush()
    return r


def run_due(db: Session) -> list[str]:
    """Post every cost whose date has come. Safe to call as often as you like: each date is posted once."""
    today = clock.local_today()
    posted = []
    for r in db.scalars(select(Recurring).where(Recurring.active.is_(True), Recurring.next_due <= today)):
        user = db.get(User, r.created_by)
        anchor = r.next_due.day
        for _ in range(60):
            if r.next_due > today:
                break
            production.add_expense(db, user, spent_on=r.next_due, category=r.category, amount_kobo=r.amount_kobo, department_id=r.department_id,
                                   description=f"{r.label} (repeating)", supplier=r.supplier)
            posted.append(f"{r.label} {r.next_due.isoformat()}")
            r.next_due = advance(r.next_due, r.frequency, anchor)
    if posted:
        db.commit()
    return posted


def view(r: Recurring) -> dict:
    return {"id": r.id, "label": r.label, "category": r.category, "amount_kobo": r.amount_kobo, "frequency": r.frequency, "next_due": r.next_due.isoformat(),
            "department": r.department_id, "supplier": r.supplier, "active": r.active}
