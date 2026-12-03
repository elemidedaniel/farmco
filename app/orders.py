"""Shifts, counter orders and voids."""
from __future__ import annotations

import json
import uuid as _uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, herd as herd_svc, pricing, production
from .constants import ORDER_PAYMENT_METHODS, PAYMENT_METHODS
from .errors import BusinessError
from .models import Animal, Deposit, Order, OrderChange, OrderItem, Payment, Product, Shift, StandingOrder, User
from .money import line_total, to_milli
from .security import is_manager, verify_pin


# ---------------------------------------------------------------- shifts
def open_shift_for(db: Session, user: User) -> Shift | None:
    return db.scalar(select(Shift).where(Shift.cashier_id == user.id, Shift.closed_at.is_(None)))


def ensure_shift(db: Session, user: User) -> Shift:
    """A cashier is always inside a shift, so every sale and deposit belongs to somebody's till."""
    shift = open_shift_for(db, user)
    if shift is None:
        shift = Shift(cashier_id=user.id, opened_at=clock.utcnow())
        db.add(shift)
        db.flush()
    return shift


def shift_totals(db: Session, shift: Shift) -> dict:
    by_method = {m: 0 for m in PAYMENT_METHODS}
    rows = db.execute(
        select(Payment.method, func.coalesce(func.sum(Payment.amount_kobo), 0))
        .join(Order, Order.id == Payment.order_id)
        .where(Order.shift_id == shift.id, Order.status == "completed", Payment.method != "deposit")
        .group_by(Payment.method)
    ).all()
    for method, amount in rows:
        by_method[method] = by_method.get(method, 0) + amount
    deposits_taken = {m: 0 for m in PAYMENT_METHODS}
    for method, amount in db.execute(
        select(Deposit.method, func.coalesce(func.sum(Deposit.amount_kobo), 0))
        .where(Deposit.shift_id == shift.id)
        .group_by(Deposit.method)
    ):
        deposits_taken[method] = amount
    orders = db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.total_kobo), 0)).where(
            Order.shift_id == shift.id, Order.status == "completed"
        )
    ).one()
    money_in = {m: by_method[m] + deposits_taken[m] for m in PAYMENT_METHODS}
    return {
        "orders": orders[0],
        "sales_kobo": orders[1],
        "payments_kobo": by_method,
        "deposits_taken_kobo": deposits_taken,
        "money_in_kobo": money_in,
        "expected_cash_kobo": shift.opening_cash_kobo + money_in["cash"],
    }


def close_shift(db: Session, shift: Shift, counted_cash_kobo: int, note: str = "") -> Shift:
    if counted_cash_kobo < 0:
        raise BusinessError("The counted cash cannot be negative.")
    totals = shift_totals(db, shift)
    shift.closed_at = clock.utcnow()
    shift.expected_cash_kobo = totals["expected_cash_kobo"]
    shift.counted_cash_kobo = counted_cash_kobo
    shift.variance_kobo = counted_cash_kobo - totals["expected_cash_kobo"]
    shift.note = note.strip()[:300]
    return shift


# ---------------------------------------------------------------- order lines
@dataclass
class Line:
    product: Product
    qty_milli: int
    unit_price_kobo: int
    unit_cost_kobo: int | None
    discount_kobo: int
    total_kobo: int
    animal_id: int | None = None


def build_line(
    db: Session,
    product_id: int,
    quantity,
    discount_kobo: int = 0,
    unit_price_kobo: int | None = None,
    at: datetime | None = None,
    animal_id: int | None = None,
    tagged: bool = True,
) -> Line:
    product = db.get(Product, product_id)
    if product is None or not product.active:
        raise BusinessError("That product is not available.")
    qty = to_milli(quantity)
    if not product.allow_fraction and qty % 1000:
        raise BusinessError(f"{product.name} is sold in whole {product.sale_unit}s only.")
    by_cost = product.category == "livestock" and product.pricing_method == "cost" and animal_id is not None
    price = unit_price_kobo if unit_price_kobo is not None else (None if by_cost else pricing.sale_unit_price(db, product, at))
    if price is None and not by_cost:
        raise BusinessError(f"{product.name} has no price yet. Ask the manager to set one.")
    cost = pricing.sale_unit_cost(db, product, at)
    if product.category == "livestock" and tagged and animal_id is None:
        raise BusinessError(f"Pick the animal by its tag for this {product.name}. Cows and goats are sold one animal at a time.")
    if animal_id is not None:
        animal = db.get(Animal, animal_id)
        if animal is None or animal.product_id != product.id:
            raise BusinessError(f"That tag does not belong to a {product.name}.")
        if animal.status != "alive":
            raise BusinessError(f"Animal {animal.tag} is not available (it is {animal.status}).")
        if not animal.for_sale:
            raise BusinessError(f"{animal.tag} is not for sale. A manager or the owner must put it up for sale first.")
        if qty <= 0:
            raise BusinessError("Enter the animal's weight from the scale.")
        if qty > 1_500_000:
            raise BusinessError("That weight is more than any cow or goat. Check the number.")
        # An animal's price comes from what it has cost, or from its weight, as the manager chose for this kind.
        herd = herd_svc.Herd(db)
        carried = sum(herd_svc.carried_cost(db, animal, herd))
        ask = herd_svc.asking_price(db, animal, herd, carried, weight_kg=qty / 1000)
        if ask["price_kobo"] is None:
            raise BusinessError(f"{product.name} has no price per kg yet. Ask the manager to set one.")
        if ask["method"] == "cost":
            total = ask["price_kobo"] - discount_kobo
            return Line(product, qty, round(ask["price_kobo"] * 1000 / qty) if qty else 0, round(carried * 1000 / qty) if qty else None, discount_kobo, total, animal_id)
        return Line(product, qty, price, round(carried * 1000 / qty) if qty else None, discount_kobo, line_total(price, qty, discount_kobo), animal_id)
    return Line(product, qty, price, cost, discount_kobo, line_total(price, qty, discount_kobo), animal_id)


def check_payments(payments: list[dict], expected_total: int, allow_deposit: bool = False) -> None:
    allowed = ORDER_PAYMENT_METHODS if allow_deposit else PAYMENT_METHODS
    if expected_total > 0 and not payments:
        raise BusinessError("Add a payment. FarmCo does not sell on credit.")
    paid = 0
    for p in payments:
        if p["method"] not in allowed:
            raise BusinessError(f"Payment method must be one of: {', '.join(allowed)}.")
        if p["amount_kobo"] <= 0:
            raise BusinessError("Each payment must be more than zero.")
        paid += p["amount_kobo"]
    if paid != expected_total:
        raise BusinessError("The payments must add up exactly to the total. FarmCo does not sell on credit.")


def next_number(db: Session, prefix: str, table, now: datetime) -> str:
    local_day = clock.to_local(now).date()
    start, end = clock.day_bounds_utc(local_day)
    count = db.scalar(select(func.count()).select_from(table).where(table.created_at >= start, table.created_at < end))
    return f"{prefix}-{local_day:%y%m%d}-{(count or 0) + 1:04d}"


def persist_order(
    db: Session,
    *,
    user: User,
    shift: Shift,
    lines: list[Line],
    payments: list[dict],
    customer_id: int | None = None,
    channel: str = "counter",
    preorder_id: int | None = None,
    late_fee_kobo: int = 0,
    note: str = "",
    client_uuid: str | None = None,
    standing_order_id: int | None = None,
    now: datetime,
) -> Order:
    subtotal = sum(line.total_kobo for line in lines)
    order = Order(
        uuid=client_uuid or str(_uuid.uuid4()),
        number=next_number(db, "FC", Order, now),
        created_at=now,
        cashier_id=user.id,
        shift_id=shift.id,
        customer_id=customer_id,
        channel=channel,
        preorder_id=preorder_id,
        standing_order_id=standing_order_id,
        status="completed",
        subtotal_kobo=subtotal,
        late_fee_kobo=late_fee_kobo,
        total_kobo=subtotal + late_fee_kobo,
        note=note.strip()[:300],
    )
    order.items = [
        OrderItem(
            product_id=l.product.id,
            product_name=l.product.name,
            family=l.product.family,
            sale_unit=l.product.sale_unit,
            quantity_milli=l.qty_milli,
            unit_price_kobo=l.unit_price_kobo,
            unit_cost_kobo=l.unit_cost_kobo,
            discount_kobo=l.discount_kobo,
            line_total_kobo=l.total_kobo,
            animal_id=l.animal_id,
        )
        for l in lines
    ]
    order.payments = [
        Payment(
            method=p["method"],
            amount_kobo=p["amount_kobo"],
            paid_at=now,
            reference=p.get("reference", "")[:80],
            deposit_id=p.get("deposit_id"),
        )
        for p in payments
    ]
    db.add(order)
    db.flush()
    production.add_sale_movements(db, order)
    for l in lines:
        if l.animal_id is not None:
            db.get(Animal, l.animal_id).status = "sold"
    return order


def create_counter_order(db: Session, user: User, data: dict) -> tuple[Order, bool]:
    """Returns (order, created). A repeated client uuid returns the earlier order: a double click never sells twice."""
    client_uuid = data.get("uuid")
    if client_uuid:
        existing = db.scalar(select(Order).where(Order.uuid == client_uuid))
        if existing:
            return existing, False
    if not data["items"]:
        raise BusinessError("Add at least one item to the order.")
    now = clock.utcnow()
    tags = [i.get("animal_id") for i in data["items"] if i.get("animal_id") is not None]
    if len(tags) != len(set(tags)):
        raise BusinessError("The same animal is on this order twice.")
    standing_id = data.get("standing_order_id")
    if standing_id is not None and db.get(StandingOrder, standing_id) is None:
        raise BusinessError("That standing order was not found.")
    lines = [build_line(db, i["product_id"], i["quantity"], i.get("discount_kobo", 0), None, now, i.get("animal_id")) for i in data["items"]]
    total = sum(l.total_kobo for l in lines)
    if total <= 0:
        raise BusinessError("The order total must be more than zero.")
    check_payments(data["payments"], total)
    shift = ensure_shift(db, user)
    order = persist_order(
        db,
        user=user,
        shift=shift,
        lines=lines,
        payments=data["payments"],
        customer_id=data.get("customer_id"),
        note=data.get("note", ""),
        client_uuid=client_uuid,
        standing_order_id=standing_id,
        now=now,
    )
    db.commit()
    return order, True


# ---------------------------------------------------------------- voids
def void_order(db: Session, order: Order, user: User, reason: str, approver: User | None = None) -> Order:
    if order.status == "void":
        raise BusinessError("This order is already void.")
    reason = reason.strip()
    if len(reason) < 3:
        raise BusinessError("Give a reason for the void.")
    if order.channel == "preorder":
        raise BusinessError(
            "A collected pre-order cannot be voided, because pre-orders cannot be cancelled. Ask the owner to record a correction."
        )
    if not is_manager(user):
        if approver is None or not is_manager(approver):
            raise BusinessError("A manager or the owner must approve a void. Enter their username and PIN.", 403)
    before = json.dumps({"status": order.status, "total_kobo": order.total_kobo})
    order.status = "void"
    production.reverse_sale_movements(db, order)
    for item in order.items:
        if item.animal_id is not None:
            animal = db.get(Animal, item.animal_id)
            if animal and animal.status == "sold":
                animal.status = "alive"
    db.add(
        OrderChange(
            order_id=order.id,
            kind="void",
            changed_by=user.id,
            approved_by=approver.id if approver else (user.id if is_manager(user) else None),
            reason=reason[:300],
            before=before,
            after=json.dumps({"status": "void"}),
            created_at=clock.utcnow(),
        )
    )
    return order


def check_approver(db: Session, username: str | None, pin: str | None) -> User | None:
    if not username or not pin:
        return None
    user = db.scalar(select(User).where(User.username == username.strip().lower()))
    if not user or not user.active or not verify_pin(pin, user.pin_hash):
        raise BusinessError("The approver's username or PIN is wrong.", 403)
    return user
