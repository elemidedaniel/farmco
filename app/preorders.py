"""Pre-orders, deposits and the late-pickup fee.

Rules (from the owner):
  * a customer pays an agreed deposit when the pre-order is taken
  * a pre-order CANNOT be cancelled (there is deliberately no cancel function anywhere)
  * it is held for 24 hours after the pickup time; after that 1% of the order total is added for every extra day
  * a deposit is money held, not revenue; revenue is counted when the order is collected
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock
from .constants import PAYMENT_METHODS, SEGMENTS
from .errors import BusinessError
from .models import Customer, Deposit, Order, Preorder, PreorderCharge, PreorderItem, Product, User
from .orders import build_line, check_payments, ensure_shift, next_number, open_shift_for, persist_order
from .pricing import get_int_setting, get_setting
from .security import is_manager


def find_or_create_customer(db: Session, data: dict) -> Customer:
    if data.get("customer_id"):
        customer = db.get(Customer, data["customer_id"])
        if not customer:
            raise BusinessError("That customer was not found.")
        return customer
    name, phone = (data.get("customer_name") or "").strip(), (data.get("customer_phone") or "").strip()
    if not name or len(phone) < 7:
        raise BusinessError("A pre-order needs the customer's name and phone number.")
    existing = db.scalar(select(Customer).where(Customer.phone == phone, Customer.name == name))
    if existing:
        return existing
    segment = data.get("segment") if data.get("segment") in SEGMENTS else "regular"
    customer = Customer(name=name[:80], phone=phone[:30], segment=segment)
    db.add(customer)
    db.flush()
    return customer


def late_info(db: Session, pre: Preorder, now: datetime) -> dict:
    hold_hours = get_int_setting(db, "preorder_hold_hours")
    bp = get_int_setting(db, "late_fee_bp")
    hold_until = pre.pickup_at + timedelta(hours=hold_hours)
    days = 0 if now <= hold_until else math.ceil((now - hold_until).total_seconds() / 86400)
    fee = (pre.estimated_total_kobo * bp * days + 5000) // 10000
    return {"hold_until": hold_until, "late_days": days, "rate_bp": bp, "fee_kobo": fee}


def terms_text(db: Session) -> str:
    hours = get_int_setting(db, "preorder_hold_hours")
    pct = get_int_setting(db, "late_fee_bp") / 100
    pct_text = f"{pct:g}%"
    return (
        f"Pre-orders cannot be cancelled for free: if you cancel, {get_setting(db, 'preorder_cancel_fee_pct')}% of your deposit is kept. "
        f"Your order is held for {hours} hours after the pickup time. After that, {pct_text} of the order total "
        "is added for every extra day."
    )


def cancel_preorder(db: Session, user: User, pre: Preorder, reason: str, refund_method: str = "cash") -> dict:
    """Manager or owner cancels an open pre-order. The cancellation fee (a % of the deposits held) stays with the farm; the rest is refunded."""
    if not is_manager(user):
        raise BusinessError("Only the manager or the owner can cancel a pre-order.", 403)
    if pre.status != "open":
        raise BusinessError("Only an open pre-order can be cancelled.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason for cancelling.")
    if refund_method not in PAYMENT_METHODS:
        raise BusinessError(f"The refund method must be one of: {', '.join(PAYMENT_METHODS)}.")
    held = [d for d in pre.deposits if d.status == "held"]
    held_total = sum(d.amount_kobo for d in held)
    pct = get_int_setting(db, "preorder_cancel_fee_pct")
    fee = (held_total * pct + 50) // 100
    refund = held_total - fee
    now = clock.utcnow()
    for d in held:
        d.status = "cancelled"
    if refund > 0:
        shift = open_shift_for(db, pre.cashier) or ensure_shift(db, user)       # paid out of the till that took the deposit, if that shift is still open
        db.add(Deposit(preorder_id=pre.id, amount_kobo=-refund, method=refund_method, paid_at=now, cashier_id=user.id, shift_id=shift.id, status="refund", reference="refund on cancellation"))
    if fee > 0:
        db.add(PreorderCharge(preorder_id=pre.id, kind="cancel_fee", days=0, rate_bp=pct * 100, base_kobo=held_total, amount_kobo=fee, reason=reason.strip()[:300], waived_by=None, created_at=now))
    pre.status = "cancelled"
    pre.note = (pre.note + f" | Cancelled: {reason.strip()}")[:300]
    db.commit()
    return {"deposit_held_kobo": held_total, "fee_kobo": fee, "refund_kobo": refund}


def create_preorder(db: Session, user: User, data: dict) -> Preorder:
    now = clock.utcnow()
    if not data["items"]:
        raise BusinessError("Add at least one item to the pre-order.")
    pickup_at = clock.local_to_utc(data["pickup_at"])
    if pickup_at <= now:
        raise BusinessError("The pickup time must be in the future.")
    customer = find_or_create_customer(db, data)

    lines = []
    for item in data["items"]:
        product = db.get(Product, item["product_id"])
        if product is not None and product.category == "livestock":
            raise BusinessError("Cows and goats cannot be pre-ordered. They are sold at the counter, one animal at a time.")
        lines.append(
            build_line(db, item["product_id"], item["quantity"], 0, item.get("agreed_unit_price_kobo"), now)
        )
    estimate = sum(l.total_kobo for l in lines)

    deposit = data["deposit"]
    if deposit["method"] not in PAYMENT_METHODS:
        raise BusinessError(f"Deposit method must be one of: {', '.join(PAYMENT_METHODS)}.")
    if deposit["amount_kobo"] <= 0:
        raise BusinessError("Collect a deposit before saving a pre-order.")
    if deposit["amount_kobo"] > estimate:
        raise BusinessError("The deposit is larger than the estimated order total.")

    shift = ensure_shift(db, user)
    pre = Preorder(
        number=next_number(db, "PO", Preorder, now),
        created_at=now,
        cashier_id=user.id,
        customer_id=customer.id,
        pickup_at=pickup_at,
        status="open",
        estimated_total_kobo=estimate,
        note=(data.get("note") or "").strip()[:300],
    )
    pre.items = [
        PreorderItem(
            product_id=l.product.id,
            product_name=l.product.name,
            sale_unit=l.product.sale_unit,
            quantity_milli=l.qty_milli,
            agreed_unit_price_kobo=item.get("agreed_unit_price_kobo"),
            estimated_line_kobo=l.total_kobo,
        )
        for l, item in zip(lines, data["items"])
    ]
    db.add(pre)
    db.flush()
    db.add(
        Deposit(
            preorder_id=pre.id,
            amount_kobo=deposit["amount_kobo"],
            method=deposit["method"],
            paid_at=now,
            cashier_id=user.id,
            shift_id=shift.id,
            status="held",
            reference=(deposit.get("reference") or "")[:80],
        )
    )
    db.commit()
    return pre


def add_deposit(db: Session, user: User, pre: Preorder, amount_kobo: int, method: str, reference: str = "") -> Deposit:
    if pre.status != "open":
        raise BusinessError("This pre-order has already been collected.")
    if method not in PAYMENT_METHODS:
        raise BusinessError(f"Deposit method must be one of: {', '.join(PAYMENT_METHODS)}.")
    held = sum(d.amount_kobo for d in pre.deposits if d.status == "held")
    if amount_kobo <= 0 or held + amount_kobo > pre.estimated_total_kobo:
        raise BusinessError("The deposits together cannot be more than the estimated total.")
    shift = ensure_shift(db, user)
    dep = Deposit(
        preorder_id=pre.id,
        amount_kobo=amount_kobo,
        method=method,
        paid_at=clock.utcnow(),
        cashier_id=user.id,
        shift_id=shift.id,
        reference=reference[:80],
    )
    db.add(dep)
    db.commit()
    return dep


def quote_pickup(db: Session, pre: Preorder, quantities: dict[int, object] | None, now: datetime) -> dict:
    """What collecting this pre-order would cost right now. No writes."""
    quantities = quantities or {}
    lines = []
    for item in pre.items:
        qty = quantities.get(item.id)
        qty = qty if qty is not None else item.quantity_milli / 1000
        lines.append((item, build_line(db, item.product_id, qty, 0, item.agreed_unit_price_kobo, now, tagged=False)))
    subtotal = sum(l.total_kobo for _, l in lines)
    info = late_info(db, pre, now)
    held = sum(d.amount_kobo for d in pre.deposits if d.status == "held")
    return {"lines": lines, "subtotal_kobo": subtotal, "late": info, "deposit_held_kobo": held}


def collect_preorder(db: Session, user: User, pre: Preorder, data: dict) -> Order:
    if pre.status != "open":
        raise BusinessError("This pre-order has already been collected.")
    now = clock.utcnow()
    quantities = {q["item_id"]: q["quantity"] for q in data.get("items", [])}
    for item_id in quantities:
        if item_id not in {i.id for i in pre.items}:
            raise BusinessError("One of the items does not belong to this pre-order.")
    quote = quote_pickup(db, pre, quantities, now)
    lines = [l for _, l in quote["lines"]]
    info = quote["late"]

    fee = info["fee_kobo"]
    waived = bool(data.get("waive_late_fee")) and fee > 0
    if waived:
        if not is_manager(user):
            raise BusinessError("Only the manager or the owner can waive the late fee.", 403)
        reason = (data.get("waive_reason") or "").strip()
        if len(reason) < 3:
            raise BusinessError("Give a reason for waiving the late fee.")
    charged = 0 if waived else fee

    total = quote["subtotal_kobo"] + charged
    held = [d for d in pre.deposits if d.status == "held"]
    held_total = sum(d.amount_kobo for d in held)
    if held_total > total:
        raise BusinessError("The deposit is larger than the final total. Ask the manager to adjust the items.")
    balance = total - held_total
    check_payments(data.get("payments", []), balance)

    shift = ensure_shift(db, user)
    deposit_payments = [{"method": "deposit", "amount_kobo": d.amount_kobo, "deposit_id": d.id} for d in held]
    order = persist_order(
        db,
        user=user,
        shift=shift,
        lines=lines,
        payments=deposit_payments + list(data.get("payments", [])),
        customer_id=pre.customer_id,
        channel="preorder",
        preorder_id=pre.id,
        late_fee_kobo=charged,
        note=f"Pre-order {pre.number}",
        now=now,
    )
    for d in held:
        d.status = "applied"
    pre.status = "collected"
    pre.order_id = order.id
    pre.collected_at = now
    if fee > 0:
        db.add(
            PreorderCharge(
                preorder_id=pre.id,
                kind="waived" if waived else "late_fee",
                days=info["late_days"],
                rate_bp=info["rate_bp"],
                base_kobo=pre.estimated_total_kobo,
                amount_kobo=fee,
                waived_by=user.id if waived else None,
                reason=(data.get("waive_reason") or "").strip()[:300] if waived else "",
                created_at=now,
            )
        )
    db.commit()
    return order
