"""Phase 3 routes: departments, broiler / fish / layer batches, daily eggs, general farm costs."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import farm, herd as herd_svc
from .api import _missing, _range
from .models import Batch, Department, Expense, Product, User
from .security import current_user, get_db, is_manager, require, require_manager

router = APIRouter(prefix="/api")
FROM = Query(None, alias="from")


class BatchIn(BaseModel):
    kind: str
    started_on: date
    start_count: int = Field(ge=1)
    name: str = ""
    expected_days: int | None = Field(None, ge=0, le=400)
    laying_months: int | None = Field(None, ge=1, le=60)
    chicks_cost_kobo: int = Field(0, ge=0)
    note: str = ""


class DeathIn(BaseModel):
    day: date
    count: int = Field(ge=1)
    cause: str = ""


class CloseIn(BaseModel):
    closed_on: date | None = None
    weight_kg: Decimal = Field(gt=0)
    count: int | None = Field(None, ge=1)
    weight_basis: str = "dressed"
    yield_pct: Decimal | None = None


class SaleFlagIn(BaseModel):
    for_sale: bool


class DailyIn(BaseModel):
    day: date
    eggs_min: int = Field(0, ge=0)
    eggs_max: int = Field(0, ge=0)
    broken: int = Field(0, ge=0)
    deaths: int = Field(0, ge=0)


@router.get("/departments")
def list_departments(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    farm.ensure_departments(db)
    db.commit()
    return farm.departments(db)


@router.post("/batches")
def add_batch(data: BatchIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    b = farm.create_batch(db, user, **data.model_dump())
    db.commit()
    return farm.summary(db, b, herd_svc.Herd(db))


@router.get("/batches")
def list_batches(kind: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return farm.list_batches(db, herd_svc.Herd(db), kind, is_manager(user))


@router.get("/batches/compare")
def compare(kind: str, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return farm.compare_closed(db, herd_svc.Herd(db), kind)


@router.get("/batches/{batch_id}")
def get_batch(batch_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    b = db.get(Batch, batch_id) or _missing("Batch")
    return farm.summary(db, b, herd_svc.Herd(db), is_manager(user))


@router.post("/batches/{batch_id}/deaths")
def add_deaths(batch_id: int, data: DeathIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    b = db.get(Batch, batch_id) or _missing("Batch")
    farm.record_deaths(db, user, b, data.day, data.count, data.cause)
    db.commit()
    return farm.summary(db, b, herd_svc.Herd(db), is_manager(user))


@router.post("/batches/{batch_id}/close")
def close(batch_id: int, data: CloseIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    b = db.get(Batch, batch_id) or _missing("Batch")
    farm.close_batch(db, user, b, closed_on=data.closed_on, weight_kg=data.weight_kg, count=data.count, weight_basis=data.weight_basis, yield_pct=data.yield_pct)
    herd = herd_svc.Herd(db)
    farm.refresh_auto_costs(db, user, herd)
    db.commit()
    return farm.summary(db, b, herd)


@router.post("/batches/{batch_id}/for-sale")
def for_sale(batch_id: int, data: SaleFlagIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    b = db.get(Batch, batch_id) or _missing("Batch")
    farm.set_for_sale(db, b, data.for_sale)
    db.commit()
    return farm.summary(db, b, herd_svc.Herd(db))


class DeleteIn(BaseModel):
    reason: str


@router.post("/batches/{batch_id}/delete")
def delete_batch(batch_id: int, data: DeleteIn, user: User = Depends(require("owner")), db: Session = Depends(get_db)) -> dict:
    b = db.get(Batch, batch_id) or _missing("Batch")
    farm.delete_batch(db, user, b, data.reason)
    db.commit()
    return {"deleted": b.serial}


@router.get("/batches/{batch_id}/daily")
def daily_list(batch_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return farm.layer_days(db, db.get(Batch, batch_id) or _missing("Batch"), 60)


@router.post("/batches/{batch_id}/daily")
def daily_save(batch_id: int, data: DailyIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Any staff member records the day's eggs; stock goes up by what was collected."""
    b = db.get(Batch, batch_id) or _missing("Batch")
    farm.record_daily(db, user, b, data.day, data.eggs_min, data.eggs_max, data.broken, data.deaths)
    herd = herd_svc.Herd(db)
    farm.refresh_auto_costs(db, user, herd)
    db.commit()
    return farm.summary(db, b, herd, is_manager(user))


@router.get("/costs/overview")
def costs_overview(from_: date | None = FROM, to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    """General farm costs in a period, how they were shared across the departments, and each department's own costs."""
    d1, d2 = _range(from_, to, 30)
    herd = herd_svc.Herd(db)
    live = (Expense.voided_at.is_(None), Expense.spent_on >= d1, Expense.spent_on <= d2)
    general = dict(db.execute(select(Expense.category, func.sum(Expense.amount_kobo)).where(*live, Expense.batch_id.is_(None), Expense.animal_id.is_(None), Expense.department_id.is_(None)).group_by(Expense.category)).all())
    months = sorted({f"{d.year}-{d.month:02d}" for d in (d1, d2)} | {f"{d1.year}-{m:02d}" for m in range(d1.month, (d2.month if d2.year == d1.year else 12) + 1)})
    depts = []
    for d in db.scalars(select(Department).where(Department.active.is_(True)).order_by(Department.sort_order)):
        own = db.scalar(select(func.coalesce(func.sum(Expense.amount_kobo), 0)).where(*live, Expense.department_id == d.id)) or 0
        if d.type == "animals":
            items = db.scalar(select(func.coalesce(func.sum(Expense.amount_kobo), 0)).where(*live, Expense.animal_id.is_not(None), Expense.animal_id.in_(select(herd_svc.Animal.id).where(herd_svc.Animal.product_id == d.product_id)))) or 0
        else:
            items = db.scalar(select(func.coalesce(func.sum(Expense.amount_kobo), 0)).where(*live, Expense.batch_id.in_(select(Batch.id).where(Batch.department_id == d.id)))) or 0
        share = sum(v for (dd, m), v in herd.general_share.items() if dd == d.id and m in months)
        depts.append({"id": d.id, "name": d.name, "type": d.type, "own_kobo": own, "items_kobo": items, "general_share_kobo": share, "total_kobo": own + items + share})
    return {"from": d1.isoformat(), "to": d2.isoformat(), "general_by_category_kobo": general, "general_total_kobo": sum(general.values()),
            "departments": depts, "general_not_shared_kobo": herd.general_unshared,
            "note": "General costs are shared across departments by the live weight each one carries, then between its animals or batches by weight-days. Months are counted whole."}


@router.post("/costs/refresh")
def refresh(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    changed = farm.refresh_auto_costs(db, user)
    db.commit()
    return {"changed": changed}
