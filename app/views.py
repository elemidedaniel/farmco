"""Turns database rows into API responses. Costs and profit are only included when show_cost is true,
and only the manager and the owner ever get show_cost."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from . import clock, pricing
from .models import Order, Preorder, Product, Shift
from .preorders import late_info


def local_iso(dt: datetime | None) -> str | None:
    return clock.to_local(dt).strftime("%Y-%m-%dT%H:%M:%S") if dt else None


def product_out(db: Session, p: Product, show_cost: bool = False) -> dict:
    price = pricing.price_row(db, p.id)
    out = {
        "id": p.id,
        "name": p.name,
        "family": p.family,
        "category": p.category,
        "sale_unit": p.sale_unit,
        "base_unit": p.base_unit,
        "base_per_sale_unit": p.base_per_sale_unit,
        "allow_fraction": p.allow_fraction,
        "active": p.active,
        "sort_order": p.sort_order,
        "price_per_base_kobo": price.price_kobo if price else None,
        "price_per_sale_unit_kobo": price.price_kobo * p.base_per_sale_unit if price else None,
    }
    if show_cost:
        cost = pricing.cost_row(db, p.id)
        out["cost_per_base_kobo"] = cost.cost_kobo if cost else None
    return out


def order_out(o: Order, show_cost: bool = False) -> dict:
    items = []
    for i in o.items:
        row = {
            "product_id": i.product_id,
            "product_name": i.product_name,
            "sale_unit": i.sale_unit,
            "quantity": i.quantity_milli / 1000,
            "unit_price_kobo": i.unit_price_kobo,
            "discount_kobo": i.discount_kobo,
            "line_total_kobo": i.line_total_kobo,
        }
        if show_cost:
            row["unit_cost_kobo"] = i.unit_cost_kobo
        items.append(row)
    return {
        "id": o.id,
        "uuid": o.uuid,
        "number": o.number,
        "created_at": local_iso(o.created_at),
        "cashier": o.cashier.full_name if o.cashier else None,
        "customer": {"name": o.customer.name, "phone": o.customer.phone} if o.customer else None,
        "channel": o.channel,
        "status": o.status,
        "subtotal_kobo": o.subtotal_kobo,
        "late_fee_kobo": o.late_fee_kobo,
        "total_kobo": o.total_kobo,
        "note": o.note,
        "items": items,
        "payments": [{"method": p.method, "amount_kobo": p.amount_kobo} for p in o.payments],
        "paid_kobo": sum(p.amount_kobo for p in o.payments),
        "owing_kobo": max(o.total_kobo - sum(p.amount_kobo for p in o.payments), 0) if o.status == "completed" else 0,
    }


def preorder_out(db: Session, pre: Preorder, now: datetime | None = None) -> dict:
    now = now or clock.utcnow()
    info = late_info(db, pre, now)
    if pre.status == "collected":
        state = "collected"
    elif pre.status == "cancelled":
        state = "cancelled"
    elif now < pre.pickup_at:
        state = "waiting"
    elif now <= info["hold_until"]:
        state = "ready"
    else:
        state = "late"
    return {
        "id": pre.id,
        "number": pre.number,
        "created_at": local_iso(pre.created_at),
        "customer": {"id": pre.customer.id, "name": pre.customer.name, "phone": pre.customer.phone},
        "cashier": pre.cashier.full_name if pre.cashier else None,
        "pickup_at": local_iso(pre.pickup_at),
        "hold_until": local_iso(info["hold_until"]),
        "status": pre.status,
        "state": state,
        "estimated_total_kobo": pre.estimated_total_kobo,
        "deposit_held_kobo": sum(d.amount_kobo for d in pre.deposits if d.status == "held"),
        "deposits": [
            {"id": d.id, "amount_kobo": d.amount_kobo, "method": d.method, "paid_at": local_iso(d.paid_at), "status": d.status}
            for d in pre.deposits
        ],
        "items": [
            {
                "id": i.id,
                "product_id": i.product_id,
                "product_name": i.product_name,
                "sale_unit": i.sale_unit,
                "quantity": i.quantity_milli / 1000,
                "agreed_unit_price_kobo": i.agreed_unit_price_kobo,
                "estimated_line_kobo": i.estimated_line_kobo,
            }
            for i in pre.items
        ],
        "late_days": info["late_days"] if pre.status == "open" else None,
        "late_fee_kobo": info["fee_kobo"] if pre.status == "open" else None,
        "order_id": pre.order_id,
        "note": pre.note,
    }


def shift_out(db: Session, shift: Shift, totals: dict | None = None) -> dict:
    from .orders import shift_totals

    totals = totals or shift_totals(db, shift)
    return {
        "id": shift.id,
        "cashier": shift.cashier.full_name,
        "opened_at": local_iso(shift.opened_at),
        "closed_at": local_iso(shift.closed_at),
        "opening_cash_kobo": shift.opening_cash_kobo,
        "counted_cash_kobo": shift.counted_cash_kobo,
        "expected_cash_kobo": shift.expected_cash_kobo if shift.closed_at else totals["expected_cash_kobo"],
        "variance_kobo": shift.variance_kobo,
        "note": shift.note,
        **{k: totals[k] for k in ("orders", "sales_kobo", "payments_kobo", "deposits_taken_kobo", "money_in_kobo")},
    }
