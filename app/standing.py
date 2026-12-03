"""Standing orders: repeat orders such as "10 crates every Friday". They load into the order screen in one tap.
The sale itself still goes through the normal order screen, so it is paid for and counted like any other."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, pricing
from .errors import BusinessError
from .models import Customer, Order, Product, StandingOrder, StandingOrderItem
from .money import line_total, to_milli


def create_standing_order(db: Session, name: str, customer_id: int, weekday: int, items: list[dict], note: str = "") -> StandingOrder:
    if not name.strip():
        raise BusinessError("Give the standing order a name.")
    if weekday not in range(7):
        raise BusinessError("Weekday must be 0 (Monday) to 6 (Sunday).")
    if db.get(Customer, customer_id) is None:
        raise BusinessError("That customer was not found.")
    if not items:
        raise BusinessError("Add at least one item.")
    so = StandingOrder(name=name.strip()[:80], customer_id=customer_id, weekday=weekday, note=note.strip()[:200])
    for item in items:
        product = db.get(Product, item["product_id"])
        if product is None:
            raise BusinessError("One of the products was not found.")
        if product.category == "livestock":
            raise BusinessError("Cows and goats cannot be on a standing order. They are sold one animal at a time.")
        milli = to_milli(item["quantity"])
        if not product.allow_fraction and milli % 1000:
            raise BusinessError(f"{product.name} is sold in whole {product.sale_unit}s only.")
        so.items.append(StandingOrderItem(product_id=product.id, quantity_milli=milli))
    db.add(so)
    db.flush()
    return so


def view(db: Session, so: StandingOrder, today: date | None = None) -> dict:
    today = today or clock.local_today()
    start, end = clock.day_bounds_utc(today)
    filled = db.scalar(select(Order.id).where(Order.standing_order_id == so.id, Order.status == "completed", Order.created_at >= start, Order.created_at < end)) is not None
    lines, total = [], 0
    for i in so.items:
        price = pricing.sale_unit_price(db, i.product)
        value = line_total(price, i.quantity_milli) if price is not None else None
        total += value or 0
        lines.append({"product_id": i.product_id, "product": i.product.name, "sale_unit": i.product.sale_unit, "quantity": i.quantity_milli / 1000, "line_total_kobo": value})
    return {"id": so.id, "name": so.name, "weekday": so.weekday, "active": so.active, "note": so.note,
            "customer": {"id": so.customer.id, "name": so.customer.name, "phone": so.customer.phone},
            "items": lines, "estimated_total_kobo": total, "due_today": so.active and so.weekday == today.weekday(), "filled_today": filled}
