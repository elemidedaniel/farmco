"""Selling on credit: what customers owe, receiving their payments, and the ageing of debts.

An order owes money when its payments add up to less than its total. Payments received later are added to the same order, oldest debt first."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock
from .constants import PAYMENT_METHODS
from .errors import BusinessError
from .models import Customer, Order, Payment, User
from .pricing import get_setting

BUCKETS = (("0-7 days", 0, 7), ("8-14 days", 8, 14), ("15-30 days", 15, 30), ("Over 30 days", 31, 10**6))


def _paid_by_order(db: Session) -> dict[int, int]:
    return dict(db.execute(select(Payment.order_id, func.sum(Payment.amount_kobo)).group_by(Payment.order_id)).all())


def open_debts(db: Session, customer_id: int | None = None) -> list[dict]:
    """Every completed order that still owes money, oldest first."""
    q = select(Order).where(Order.status == "completed", Order.customer_id.is_not(None)).order_by(Order.created_at)
    if customer_id is not None:
        q = q.where(Order.customer_id == customer_id)
    paid = _paid_by_order(db)
    now = clock.utcnow()
    out = []
    for o in db.scalars(q):
        owing = o.total_kobo - paid.get(o.id, 0)
        if owing > 0:
            out.append({"order": o, "owing_kobo": owing, "paid_kobo": paid.get(o.id, 0), "days": max((now - o.created_at).days, 0)})
    return out


def owing_map(db: Session) -> dict[int, dict]:
    """customer id -> {owing_kobo, oldest_days, orders}."""
    m: dict[int, dict] = {}
    for d in open_debts(db):
        row = m.setdefault(d["order"].customer_id, {"owing_kobo": 0, "oldest_days": 0, "orders": 0})
        row["owing_kobo"] += d["owing_kobo"]
        row["oldest_days"] = max(row["oldest_days"], d["days"])
        row["orders"] += 1
    return m


def owing_of(db: Session, customer_id: int) -> int:
    return sum(d["owing_kobo"] for d in open_debts(db, customer_id))


def check_credit(db: Session, customer_id: int | None, unpaid_kobo: int) -> None:
    """Called when a sale is not paid in full."""
    if unpaid_kobo <= 0:
        return
    if customer_id is None:
        raise BusinessError("Choose the customer who will pay later. Without a customer, the payments must add up to the total.")
    c = db.get(Customer, customer_id)
    if c is None:
        raise BusinessError("That customer was not found.")
    if c.credit_limit_kobo <= 0:
        raise BusinessError(f"{c.name} is not allowed to buy on credit. A manager can set a credit limit on their account.")
    due = int(get_setting(db, "credit_due_days") or 14)
    debts = open_debts(db, c.id)
    owing = sum(d["owing_kobo"] for d in debts)
    if debts and max(d["days"] for d in debts) > due:
        raise BusinessError(f"{c.name} has an overdue debt ({owing / 100:,.2f} naira owing, oldest {max(d['days'] for d in debts)} days). Collect it before selling more on credit.")
    if owing + unpaid_kobo > c.credit_limit_kobo:
        raise BusinessError(f"This would take {c.name} to {(owing + unpaid_kobo) / 100:,.2f} naira owing, above the credit limit of {c.credit_limit_kobo / 100:,.2f}.")


def receive_payment(db: Session, user: User, customer: Customer, amount_kobo: int, method: str, reference: str = "", shift=None) -> list[dict]:
    if method not in PAYMENT_METHODS:
        raise BusinessError(f"Payment method must be one of: {', '.join(PAYMENT_METHODS)}.")
    if amount_kobo <= 0:
        raise BusinessError("The payment must be more than zero.")
    debts = open_debts(db, customer.id)
    owing = sum(d["owing_kobo"] for d in debts)
    if not debts:
        raise BusinessError(f"{customer.name} does not owe anything.")
    if amount_kobo > owing:
        raise BusinessError(f"{customer.name} owes {owing / 100:,.2f} naira. The payment is more than that.")
    now = clock.utcnow()
    left = amount_kobo
    applied = []
    for d in debts:
        if left <= 0:
            break
        part = min(left, d["owing_kobo"])
        db.add(Payment(order_id=d["order"].id, method=method, amount_kobo=part, paid_at=now, reference=reference.strip()[:80], shift_id=shift.id if shift else None))
        applied.append({"order": d["order"].number, "amount_kobo": part, "still_owing_kobo": d["owing_kobo"] - part})
        left -= part
    return applied


def ageing(db: Session) -> dict:
    now = clock.utcnow()
    due = int(get_setting(db, "credit_due_days") or 14)
    buckets = {b[0]: 0 for b in BUCKETS}
    customers: dict[int, dict] = {}
    for d in open_debts(db):
        o = d["order"]
        for name, lo, hi in BUCKETS:
            if lo <= d["days"] <= hi:
                buckets[name] += d["owing_kobo"]
        c = customers.setdefault(o.customer_id, {"customer_id": o.customer_id, "name": o.customer.name, "phone": o.customer.phone, "credit_limit_kobo": o.customer.credit_limit_kobo,
                                                 "owing_kobo": 0, "overdue_kobo": 0, "oldest_days": 0, "orders": 0})
        c["owing_kobo"] += d["owing_kobo"]
        c["orders"] += 1
        c["oldest_days"] = max(c["oldest_days"], d["days"])
        if d["days"] > due:
            c["overdue_kobo"] += d["owing_kobo"]
    rows = sorted(customers.values(), key=lambda r: (-r["overdue_kobo"], -r["owing_kobo"]))
    return {"total_kobo": sum(r["owing_kobo"] for r in rows), "overdue_kobo": sum(r["overdue_kobo"] for r in rows), "due_days": due,
            "buckets": [{"label": k, "amount_kobo": v} for k, v in buckets.items()], "customers": rows}


def statement(db: Session, customer: Customer) -> dict:
    from .views import local_iso

    paid = _paid_by_order(db)
    orders = db.scalars(select(Order).where(Order.customer_id == customer.id, Order.status == "completed").order_by(Order.created_at.desc()).limit(60)).all()
    now = clock.utcnow()
    rows = [{"number": o.number, "date": local_iso(o.created_at), "total_kobo": o.total_kobo, "paid_kobo": paid.get(o.id, 0), "owing_kobo": o.total_kobo - paid.get(o.id, 0),
             "days": max((now - o.created_at).days, 0)} for o in orders]
    pays = db.execute(select(Payment, Order.number).join(Order, Order.id == Payment.order_id).where(Order.customer_id == customer.id, Order.status == "completed", Payment.method != "deposit", Payment.paid_at > Order.created_at).order_by(Payment.paid_at.desc()).limit(60)).all()
    return {"customer": {"id": customer.id, "name": customer.name, "phone": customer.phone, "credit_limit_kobo": customer.credit_limit_kobo},
            "owing_kobo": owing_of(db, customer.id), "orders": rows,
            "payments": [{"date": local_iso(p.paid_at), "order": n, "method": p.method, "amount_kobo": p.amount_kobo, "reference": p.reference} for p, n in pays]}
