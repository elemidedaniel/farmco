"""Phase 2 routes: expenses and batches, stock and losses, animals, events, standing orders, insights."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import analysis, clock, farm, pricing, production, reports, standing
from .api import _missing, _range
from .errors import BusinessError
from .models import Animal, Batch, Department, Event, Expense, Product, StandingOrder, User
from .security import current_user, get_db, is_manager, require_manager
from .views import local_iso, product_out

router = APIRouter(prefix="/api")
FROM = Query(None, alias="from")


# ================================================================ expenses and batches
class ExpenseIn(BaseModel):
    spent_on: date
    category: str
    amount_kobo: int = Field(gt=0)
    description: str = ""
    supplier: str = ""
    batch_id: int | None = None
    animal_id: int | None = None
    department_id: int | None = None
    quantity_kg: Decimal | None = None
    covers_days: int | None = Field(default=None, ge=1, le=3660)
    supplier_id: int | None = None
    paid_kobo: int | None = Field(default=None, ge=0)


class ReasonIn(BaseModel):
    reason: str


def expense_out(db: Session, e: Expense, names: dict[int, str]) -> dict:
    dept_names = {d.id: d.name for d in db.scalars(select(Department))}
    batch = db.get(Batch, e.batch_id) if e.batch_id else None
    animal = db.get(Animal, e.animal_id) if e.animal_id else None
    return {"id": e.id, "spent_on": e.spent_on.isoformat(), "category": e.category, "amount_kobo": e.amount_kobo, "description": e.description,
            "supplier": e.supplier, "batch": batch.name if batch else None, "batch_id": e.batch_id, "animal": animal.tag if animal else None,
            "department_id": e.department_id, "department": dept_names.get(e.department_id), "quantity_kg": e.quantity_milli / 1000 if e.quantity_milli else None,
            "scope": "batch" if e.batch_id else "animal" if e.animal_id else "department" if e.department_id else "general",
            "covers_days": e.covers_days, "supplier_id": e.supplier_id, "on_credit": e.on_credit, "by": names.get(e.created_by, ""), "voided": e.voided_at is not None, "void_reason": e.void_reason}


class PeriodIn(BaseModel):
    covers_days: int | None = Field(default=None, ge=1, le=3660)


@router.post("/expenses/{expense_id}/period")
def expense_period(expense_id: int, data: PeriodIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    """Spread an existing lump cost (a bulk feed purchase, a new pen) over the days it covers."""
    exp = db.get(Expense, expense_id) or _missing("Expense")
    production.set_period(db, exp, data.covers_days)
    farm.refresh_auto_costs(db, user)
    db.commit()
    return expense_out(db, exp, {user.id: user.full_name})


@router.post("/expenses")
def add_expense(data: ExpenseIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    exp = production.add_expense(db, user, **data.model_dump())
    farm.refresh_auto_costs(db, user)
    db.commit()
    return expense_out(db, exp, {user.id: user.full_name})


@router.get("/expenses")
def list_expenses(from_: date | None = FROM, to: date | None = None, category: str | None = None, batch_id: int | None = None, limit: int = 200,
                  user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    d1, d2 = _range(from_, to, 30)
    q = select(Expense).where(Expense.spent_on >= d1, Expense.spent_on <= d2).order_by(Expense.spent_on.desc(), Expense.id.desc()).limit(min(limit, 500))
    if category:
        q = q.where(Expense.category == category)
    if batch_id:
        q = q.where(Expense.batch_id == batch_id)
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    rows = [expense_out(db, e, names) for e in db.scalars(q)]
    live = [r for r in rows if not r["voided"]]
    by_cat: dict[str, int] = {}
    for r in live:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount_kobo"]
    return {"from": d1.isoformat(), "to": d2.isoformat(), "total_kobo": sum(r["amount_kobo"] for r in live), "by_category_kobo": by_cat, "expenses": rows}


@router.post("/expenses/{expense_id}/void")
def void_expense(expense_id: int, data: ReasonIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    exp = db.get(Expense, expense_id) or _missing("Expense")
    production.void_expense(db, user, exp, data.reason)
    farm.refresh_auto_costs(db, user)
    db.commit()
    return expense_out(db, exp, {user.id: user.full_name})




# ================================================================ stock
class MovementIn(BaseModel):
    product_id: int
    kind: str
    quantity: Decimal = Field(gt=0)
    batch_id: int | None = None
    lot_date: date | None = None
    note: str = ""
    head_count: int | None = Field(None, ge=0)


class CountIn(BaseModel):
    product_id: int
    counted: Decimal = Field(ge=0)


class DressIn(BaseModel):
    from_product_id: int
    to_product_id: int
    from_qty: Decimal = Field(gt=0)
    to_qty: Decimal = Field(gt=0)
    batch_id: int | None = None
    note: str = ""


class StockSettingsIn(BaseModel):
    track_stock: bool | None = None
    low_stock: Decimal | None = Field(None, ge=0)
    shelf_life_days: int | None = Field(None, ge=0)
    clear_low_stock: bool = False
    clear_shelf_life: bool = False


@router.get("/stock")
def stock(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return production.stock_levels(db)


@router.post("/stock/movements")
def add_movement(data: MovementIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    production.record_movement(db, user, data.product_id, data.kind, data.quantity, batch_id=data.batch_id, lot_date=data.lot_date, note=data.note, head_count=data.head_count)
    db.commit()
    return {"on_hand": production.on_hand_milli(db, data.product_id) / 1000}


@router.post("/stock/count")
def count(data: CountIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    move = production.count_stock(db, user, data.product_id, data.counted)
    db.commit()
    return {"adjusted": move is not None, "difference": move.quantity_milli / 1000 if move else 0, "on_hand": production.on_hand_milli(db, data.product_id) / 1000}


@router.post("/stock/dress")
def dress(data: DressIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    conv = production.dress(db, user, data.from_product_id, data.to_product_id, data.from_qty, data.to_qty, data.note, data.batch_id)
    db.commit()
    return {"id": conv.id, "yield_pct": round(conv.to_qty_milli * 100 / conv.from_qty_milli, 1), "lost": (conv.from_qty_milli - conv.to_qty_milli) / 1000}


@router.get("/stock/movements")
def movements(product_id: int | None = None, limit: int = 60, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return production.movement_log(db, product_id, limit)


@router.get("/stock/losses")
def losses(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    d1, d2 = _range(from_, to, 30)
    start, end = reports._span(d1, d2)
    return {"from": d1.isoformat(), "to": d2.isoformat(), "rows": production.loss_summary(db, start, end)}


@router.patch("/products/{product_id}/stock-settings")
def stock_settings(product_id: int, data: StockSettingsIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    p = db.get(Product, product_id) or _missing("Product")
    if data.track_stock is not None:
        p.track_stock = data.track_stock
    if data.clear_low_stock:
        p.low_stock_milli = None
    elif data.low_stock is not None:
        p.low_stock_milli = round(data.low_stock * 1000)
    if data.clear_shelf_life:
        p.shelf_life_days = None
    elif data.shelf_life_days is not None:
        p.shelf_life_days = data.shelf_life_days
    db.commit()
    return {"ok": True}


@router.get("/attention")
def attention(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return production.attention(db)


# ================================================================ events
class EventIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    kind: str = "festival"
    start_date: date
    end_date: date
    note: str = ""


@router.post("/events")
def add_event(data: EventIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    if data.end_date < data.start_date:
        raise BusinessError("The end date cannot be before the start date.")
    if data.kind not in ("festival", "promotion", "closure", "other"):
        raise BusinessError("Kind must be festival, promotion, closure or other.")
    e = Event(**data.model_dump())
    db.add(e)
    db.commit()
    return {"id": e.id}


@router.get("/events")
def list_events(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    d1 = from_ or date(2000, 1, 1)
    d2 = to or date(2100, 1, 1)
    return analysis.events_between(db, d1, d2)


@router.delete("/events/{event_id}")
def delete_event(event_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    e = db.get(Event, event_id) or _missing("Event")
    db.delete(e)  # events are notes, not money records, so they can be removed
    db.commit()
    return {"ok": True}


# ================================================================ standing orders
class StandingItemIn(BaseModel):
    product_id: int
    quantity: Decimal = Field(gt=0)


class StandingIn(BaseModel):
    name: str
    customer_id: int
    weekday: int = Field(ge=0, le=6)
    items: list[StandingItemIn]
    note: str = ""


class StandingPatch(BaseModel):
    active: bool


@router.post("/standing-orders")
def add_standing(data: StandingIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    so = standing.create_standing_order(db, data.name, data.customer_id, data.weekday, [i.model_dump() for i in data.items], data.note)
    db.commit()
    return standing.view(db, so)


@router.get("/standing-orders")
def list_standing(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return [standing.view(db, s) for s in db.scalars(select(StandingOrder).order_by(StandingOrder.weekday, StandingOrder.name))]


@router.get("/standing-orders/due")
def due_standing(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    today = clock.local_today()
    rows = [standing.view(db, s, today) for s in db.scalars(select(StandingOrder).where(StandingOrder.active.is_(True), StandingOrder.weekday == today.weekday()))]
    return [r for r in rows if not r["filled_today"]]


@router.patch("/standing-orders/{so_id}")
def patch_standing(so_id: int, data: StandingPatch, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    so = db.get(StandingOrder, so_id) or _missing("Standing order")
    so.active = data.active
    db.commit()
    return standing.view(db, so)


# ================================================================ insights
@router.get("/insights/price-impact")
def i_price(window: int = 14, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return analysis.price_impact(db, max(3, min(window, 60)))


@router.get("/insights/yield")
def i_yield(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return analysis.yield_report(db, *_range(from_, to, 90))


@router.get("/insights/variant-mix")
def i_mix(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return analysis.variant_mix(db, *_range(from_, to, 180))


@router.get("/insights/preorders")
def i_pre(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return analysis.preorder_outcomes(db, *_range(from_, to, 90))


@router.get("/insights/segments")
def i_seg(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return analysis.segments(db, *_range(from_, to, 90))


@router.get("/insights/pnl")
def i_pnl(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return analysis.pnl(db, *_range(from_, to, 30))
