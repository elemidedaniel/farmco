"""Profit and loss for every department over a period, and for the whole farm, with nothing hidden.

Costs counted in a period: the department's own costs, money spent on its batches and animals, and its share of the general
farm costs (wages, electricity ...). Big purchases are counted only for the days they cover. General costs that no department
could carry (no stock on the farm that month) are shown on their own line, never lost.
"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import herd as herd_svc, spread
from .models import Animal, Batch, Department, Expense, Order, OrderItem, StockMovement


def recognised_expenses(db: Session, d1: date, d2: date):
    """(expense, amount that belongs to d1..d2) for every live expense that touches the period."""
    for e in db.scalars(select(Expense).where(Expense.voided_at.is_(None), Expense.spent_on <= d2)):
        if (e.batch_id or e.animal_id) and not e.covers_days:
            part = e.amount_kobo if d1 <= e.spent_on <= d2 else 0
        else:
            part = spread.recognised(e.amount_kobo, e.spent_on, e.covers_days, d1, d2)
        if part:
            yield e, part


def months_in(d1: date, d2: date) -> list[str]:
    out, y, m = [], d1.year, d1.month
    while (y, m) <= (d2.year, d2.month):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def period_unallocated(herd: herd_svc.Herd, d1: date, d2: date) -> int:
    return sum(v for k, v in herd.unalloc_month.items() if k in months_in(d1, d2))


def department_pnl(db: Session, herd: herd_svc.Herd, d1: date, d2: date) -> dict:
    from .analysis import _span

    start, end = _span(d1, d2)
    months = months_in(d1, d2)
    kind_of_product = {pid: kind for pid, kind in db.execute(select(StockMovement.product_id, Batch.kind).join(Batch, Batch.id == StockMovement.batch_id).distinct())}
    depts = list(db.scalars(select(Department).where(Department.active.is_(True)).order_by(Department.sort_order)))
    by_type = {d.type: d for d in depts if d.type != "animals"}
    animal_dept = {d.product_id: d for d in depts if d.type == "animals"}
    type_of_kind = {"broiler": "broilers", "layer": "layers", "fish": "fish"}
    rows = {d.id: {"id": d.id, "name": d.name, "type": d.type, "revenue_kobo": 0, "cost_of_sales_kobo": 0, "own_kobo": 0, "items_kobo": 0, "general_kobo": 0} for d in depts}
    for pid, total, qty, unit_cost in db.execute(
        select(OrderItem.product_id, OrderItem.line_total_kobo, OrderItem.quantity_milli, OrderItem.unit_cost_kobo).join(Order, Order.id == OrderItem.order_id)
        .where(Order.status == "completed", Order.created_at >= start, Order.created_at < end)
    ):
        d = animal_dept.get(pid) or by_type.get(type_of_kind.get(kind_of_product.get(pid), ""))
        if d is None:
            continue
        rows[d.id]["revenue_kobo"] += total
        rows[d.id]["cost_of_sales_kobo"] += round((unit_cost or 0) * qty / 1000)
    batch_dept = {b.id: b.department_id for b in db.scalars(select(Batch))}
    animal_dept_of = {a.id: animal_dept[a.product_id].id for a in db.scalars(select(Animal)) if a.product_id in animal_dept}
    general_total = 0
    for e, part in recognised_expenses(db, d1, d2):
        if e.batch_id:
            d = batch_dept.get(e.batch_id)
            if d in rows:
                rows[d]["items_kobo"] += part
        elif e.animal_id:
            d = animal_dept_of.get(e.animal_id)
            if d in rows:
                rows[d]["items_kobo"] += part
        elif e.department_id:
            if e.department_id in rows:
                rows[e.department_id]["own_kobo"] += part
        else:
            general_total += part
    for (d, month), v in herd.general_share.items():
        if month in months and d in rows:
            rows[d]["general_kobo"] += v
    held = defaultdict(int)
    for a in db.scalars(select(Animal)):
        if a.id in herd.held and a.id in animal_dept_of:
            held[animal_dept_of[a.id]] += herd.held[a.id]
    out = []
    for r in rows.values():
        r["total_costs_kobo"] = r["own_kobo"] + r["items_kobo"] + r["general_kobo"]
        r["result_kobo"] = r["revenue_kobo"] - r["total_costs_kobo"]
        r["gross_profit_kobo"] = r["revenue_kobo"] - r["cost_of_sales_kobo"]
        r["margin_pct"] = round(r["gross_profit_kobo"] * 100 / r["revenue_kobo"], 1) if r["revenue_kobo"] else None
        r["held_upkeep_kobo"] = held.get(r["id"], 0)
        out.append(r)
    unalloc = period_unallocated(herd, d1, d2)
    revenue = sum(r["revenue_kobo"] for r in out)
    costs = sum(r["total_costs_kobo"] for r in out) + unalloc
    return {"from": d1.isoformat(), "to": d2.isoformat(), "departments": out, "unallocated_kobo": unalloc, "revenue_kobo": revenue, "total_costs_kobo": costs,
            "farm_result_kobo": revenue - costs, "prepaid_kobo": herd.prepaid_kobo,
            "cost_of_sales_kobo": sum(r["cost_of_sales_kobo"] for r in out), "gross_profit_kobo": sum(r["gross_profit_kobo"] for r in out),
            "note": "Profit on sales = what was sold minus what it cost to produce (feed, chicks, medicine and shared costs already carried by each batch or animal). "
                    "Spent in the period = money the department used in these days, including its share of general farm costs (counted by whole months); a batch's chicks bought long ago are not in it. "
                    "'Not carried by any department' is general cost from months when no department had stock. Big purchases count only for the days they cover."}
