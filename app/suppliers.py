"""Suppliers: what the farm owes them, paying them, and how their prices move."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock
from .constants import PAYMENT_METHODS
from .errors import BusinessError
from .models import Expense, Supplier, SupplierPayment
from .pricing import get_setting

BUCKETS = (("0-7 days", 0, 7), ("8-14 days", 8, 14), ("15-30 days", 15, 30), ("Over 30 days", 31, 10**6))


def create(db: Session, name: str, phone: str = "", note: str = "") -> Supplier:
    name = name.strip()
    if not name:
        raise BusinessError("Give the supplier a name.")
    if db.scalar(select(Supplier.id).where(func.lower(Supplier.name) == name.lower())):
        raise BusinessError(f"{name} is already on the supplier list.")
    s = Supplier(name=name[:80], phone=phone.strip()[:30], note=note.strip()[:200])
    db.add(s)
    db.flush()
    return s


def open_bills(db: Session, supplier_id: int | None = None) -> list[dict]:
    q = select(Expense).where(Expense.on_credit.is_(True), Expense.voided_at.is_(None), Expense.supplier_id.is_not(None)).order_by(Expense.spent_on, Expense.id)
    if supplier_id is not None:
        q = q.where(Expense.supplier_id == supplier_id)
    paid = dict(db.execute(select(SupplierPayment.expense_id, func.sum(SupplierPayment.amount_kobo)).group_by(SupplierPayment.expense_id)).all())
    today = clock.local_today()
    out = []
    for e in db.scalars(q):
        owing = e.amount_kobo - paid.get(e.id, 0)
        if owing > 0:
            out.append({"expense": e, "owing_kobo": owing, "paid_kobo": paid.get(e.id, 0), "days": max((today - e.spent_on).days, 0)})
    return out


def pay(db: Session, user, supplier: Supplier, amount_kobo: int, method: str, reference: str = "") -> list[dict]:
    if method not in PAYMENT_METHODS:
        raise BusinessError(f"Payment method must be one of: {', '.join(PAYMENT_METHODS)}.")
    if amount_kobo <= 0:
        raise BusinessError("The payment must be more than zero.")
    bills = open_bills(db, supplier.id)
    owing = sum(b["owing_kobo"] for b in bills)
    if not bills:
        raise BusinessError(f"The farm does not owe {supplier.name} anything.")
    if amount_kobo > owing:
        raise BusinessError(f"The farm owes {supplier.name} {owing / 100:,.2f} naira. The payment is more than that.")
    left, applied = amount_kobo, []
    for b in bills:
        if left <= 0:
            break
        part = min(left, b["owing_kobo"])
        db.add(SupplierPayment(supplier_id=supplier.id, expense_id=b["expense"].id, amount_kobo=part, method=method, paid_on=clock.local_today(), reference=reference.strip()[:80], created_by=user.id))
        applied.append({"bill": b["expense"].description or b["expense"].category, "date": b["expense"].spent_on.isoformat(), "amount_kobo": part, "still_owing_kobo": b["owing_kobo"] - part})
        left -= part
    return applied


def payables(db: Session) -> dict:
    due = int(get_setting(db, "supplier_due_days") or 14)
    buckets = {b[0]: 0 for b in BUCKETS}
    rows: dict[int, dict] = {}
    for b in open_bills(db):
        e = b["expense"]
        for name, lo, hi in BUCKETS:
            if lo <= b["days"] <= hi:
                buckets[name] += b["owing_kobo"]
        sup = db.get(Supplier, e.supplier_id)
        r = rows.setdefault(sup.id, {"supplier_id": sup.id, "name": sup.name, "phone": sup.phone, "owing_kobo": 0, "overdue_kobo": 0, "oldest_days": 0, "bills": 0})
        r["owing_kobo"] += b["owing_kobo"]
        r["bills"] += 1
        r["oldest_days"] = max(r["oldest_days"], b["days"])
        if b["days"] > due:
            r["overdue_kobo"] += b["owing_kobo"]
    cust = sorted(rows.values(), key=lambda r: (-r["overdue_kobo"], -r["owing_kobo"]))
    return {"total_kobo": sum(r["owing_kobo"] for r in cust), "overdue_kobo": sum(r["overdue_kobo"] for r in cust), "due_days": due,
            "buckets": [{"label": k, "amount_kobo": v} for k, v in buckets.items()], "suppliers": cust}


def statement(db: Session, sup: Supplier) -> dict:
    bills = open_bills(db, sup.id)
    exps = db.scalars(select(Expense).where(Expense.supplier_id == sup.id, Expense.voided_at.is_(None)).order_by(Expense.spent_on.desc(), Expense.id.desc()).limit(60)).all()
    paid = dict(db.execute(select(SupplierPayment.expense_id, func.sum(SupplierPayment.amount_kobo)).where(SupplierPayment.supplier_id == sup.id).group_by(SupplierPayment.expense_id)).all())
    pays = db.scalars(select(SupplierPayment).where(SupplierPayment.supplier_id == sup.id).order_by(SupplierPayment.paid_on.desc(), SupplierPayment.id.desc()).limit(60)).all()
    return {"supplier": {"id": sup.id, "name": sup.name, "phone": sup.phone, "note": sup.note}, "owing_kobo": sum(b["owing_kobo"] for b in bills),
            "purchases": [{"date": e.spent_on.isoformat(), "what": e.description or e.category, "category": e.category, "amount_kobo": e.amount_kobo, "on_credit": e.on_credit,
                           "owing_kobo": e.amount_kobo - paid.get(e.id, 0) if e.on_credit else 0} for e in exps],
            "payments": [{"date": p.paid_on.isoformat(), "method": p.method, "amount_kobo": p.amount_kobo, "reference": p.reference} for p in pays]}


def price_history(db: Session, sup: Supplier) -> list[dict]:
    """Price per kg of each kind of purchase from this supplier, oldest to newest, with the change since the purchase before."""
    exps = db.scalars(select(Expense).where(Expense.supplier_id == sup.id, Expense.voided_at.is_(None), Expense.quantity_milli > 0).order_by(Expense.spent_on, Expense.id)).all()
    by: dict[str, list] = {}
    for e in exps:
        by.setdefault((e.description.strip().lower() or e.category, e.category), []).append({"date": e.spent_on.isoformat(), "kg": e.quantity_milli / 1000, "per_kg_kobo": round(e.amount_kobo * 1000 / e.quantity_milli)})
    out = []
    for (item, cat), pts in by.items():
        for prev, cur in zip([None] + pts[:-1], pts):
            cur["change_pct"] = round((cur["per_kg_kobo"] - prev["per_kg_kobo"]) * 100 / prev["per_kg_kobo"], 1) if prev else None
        out.append({"category": cat, "item": item.capitalize(), "points": pts})
    return out


def price_rises(db: Session) -> list[dict]:
    """The latest purchase of each kind from each supplier, if it was bought in the last 14 days at a price this much above the one before."""
    limit = float(get_setting(db, "large_price_change_pct") or 15) / 2     # supplier prices move slower than shop prices, so half the shop threshold
    today = clock.local_today()
    out = []
    for sup in db.scalars(select(Supplier).where(Supplier.active.is_(True))):
        for grp in price_history(db, sup):
            last = grp["points"][-1]
            if last["change_pct"] is not None and last["change_pct"] >= limit and (today - clock.local_today().__class__.fromisoformat(last["date"])).days <= 14:
                out.append({"supplier": sup.name, "category": grp["item"], "change_pct": last["change_pct"], "per_kg_kobo": last["per_kg_kobo"]})
    return out
