"""The day's to-do list: vaccinations by age, things that need a person, today's pick-ups and regular orders."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, production, recurring
from .models import Batch, Preorder, Recurring, Shift, StandingOrder, TodoDone

# A common starting schedule. Vets differ by area and by what is going around: confirm with yours, then tick what you really did.
SCHEDULES = {
    "broiler": [(7, "Newcastle (Hitchner B1)"), (14, "Gumboro (IBD)"), (21, "Newcastle booster (Lasota)")],
    "layer": [(7, "Newcastle (Hitchner B1)"), (14, "Gumboro (IBD)"), (21, "Gumboro booster"), (28, "Newcastle (Lasota)"), (42, "Fowl pox"),
              (56, "Newcastle booster"), (112, "Newcastle booster before laying")],
}
KIND_LINK = {"preorder_late": "preorders", "overdue_debt": "owing", "stock_negative": "stock", "stock_low": "stock", "stock_old": "stock", "eggs_not_recorded": "herd",
             "weigh_batch": "herd", "batch_ready": "herd", "mortality_spike": "herd", "lay_drop": "herd", "layer_old": "herd", "unsold_stock": "stock"}


def build(db: Session) -> dict:
    posted = recurring.run_due(db)
    today = clock.local_today()
    now = clock.utcnow()
    done = {k for (k,) in db.execute(select(TodoDone.key))}
    items = []
    for b in db.scalars(select(Batch).where(Batch.status == "open", Batch.kind.in_(tuple(SCHEDULES)))):
        age = (today - b.started_on).days
        for day, what in SCHEDULES[b.kind]:
            key = f"vac:{b.serial}:{day}"
            if key in done or age < day - 1 or age > day + 14:
                continue
            late = age - day
            items.append({"key": key, "kind": "vaccine", "level": "now", "title": f"{b.serial}: {what}",
                          "detail": f"Day {day} of the flock ({'due today' if late == 0 else 'due tomorrow' if late < 0 else f'{late} day(s) late'}). Ask your vet to confirm the vaccine, then tick it off.", "tick": True})
    for it in production.attention(db):
        items.append({"key": None, "kind": it["kind"], "level": "now" if it["kind"] not in ("animal_slow", "animal_underwater", "unsold_stock", "stock_old") else "soon", "title": it["message"], "detail": "", "link": KIND_LINK.get(it["kind"])})
    for s in db.scalars(select(Shift).where(Shift.closed_at.is_(None))):
        hrs = (now - s.opened_at).total_seconds() / 3600
        if hrs >= 14:
            items.append({"key": None, "kind": "shift_open", "level": "soon", "title": f"{s.cashier.full_name}'s till has been open for {f'{int(hrs)} hours' if hrs < 48 else f'{int(hrs // 24)} days'}.", "detail": "Count the cash and close the shift.", "link": "reports"})
    start, end = clock.day_bounds_utc(today)
    for p in db.scalars(select(Preorder).where(Preorder.status == "open", Preorder.pickup_at >= start, Preorder.pickup_at < end + timedelta(days=1))):
        when = "today" if p.pickup_at < end else "tomorrow"
        items.append({"key": None, "kind": "pickup", "level": "now" if when == "today" else "soon", "title": f"Get ready: {p.number} for {p.customer.name} is collected {when} ({clock.to_local(p.pickup_at):%H:%M}).", "detail": "", "link": "preorders"})
    from . import standing

    for so in db.scalars(select(StandingOrder).where(StandingOrder.active.is_(True))):
        v = standing.view(db, so, today)
        if v["due_today"] and not v["filled_today"]:
            items.append({"key": None, "kind": "standing", "level": "now", "title": f"Regular order today: {so.name} for {so.customer.name}.", "detail": "Load it on the Sell screen.", "link": "sell"})
    for r in db.scalars(select(Recurring).where(Recurring.active.is_(True), Recurring.next_due <= today + timedelta(days=3), Recurring.next_due > today)):
        items.append({"key": None, "kind": "bill", "level": "info", "title": f"Coming up: {r.label} ₦{r.amount_kobo / 100:,.2f} on {r.next_due:%d %b}.", "detail": "It is recorded for you on that day. Make sure the money is ready.", "link": "costs"})
    from . import suppliers

    pay = suppliers.payables(db)
    for r in pay["suppliers"]:
        if r["overdue_kobo"]:
            items.append({"key": None, "kind": "supplier_due", "level": "now", "title": f"The farm owes {r['name']} ₦{r['owing_kobo'] / 100:,.2f}; the oldest bill is {r['oldest_days']} days old (due after {pay['due_days']} days).", "detail": "Pay it, or call them to agree a date.", "link": "payables"})
    for r in suppliers.price_rises(db):
        items.append({"key": None, "kind": "supplier_price", "level": "soon", "title": f"{r['supplier']} raised the price of {r['category']} by {r['change_pct']}% (now ₦{r['per_kg_kobo'] / 100:,.2f} per kg).", "detail": "Check other suppliers before you buy again.", "link": "payables"})
    order = {"now": 0, "soon": 1, "info": 2}
    items.sort(key=lambda i: order[i["level"]])
    return {"date": today.isoformat(), "items": items, "posted": posted}


def tick(db: Session, user, key: str) -> None:
    from .errors import BusinessError

    if not key.startswith("vac:"):
        raise BusinessError("That reminder cannot be ticked off.")
    if db.scalar(select(TodoDone.id).where(TodoDone.key == key)) is None:
        db.add(TodoDone(key=key[:80], done_on=clock.local_today(), done_by=user.id))
