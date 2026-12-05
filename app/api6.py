"""Repeating costs and the daily to-do list."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import recurring, todo
from .api import _missing
from .models import Recurring, User
from .security import get_db, require_manager

router = APIRouter(prefix="/api")


class RecurringIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    category: str
    amount_kobo: int
    frequency: str
    first_due: date
    department_id: int | None = None
    supplier: str = ""


class TickIn(BaseModel):
    key: str


@router.get("/todo")
def get_todo(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return todo.build(db)


@router.post("/todo/done")
def tick(data: TickIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    todo.tick(db, user, data.key)
    db.commit()
    return {"ok": True}


@router.get("/recurring")
def list_recurring(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    recurring.run_due(db)
    return [recurring.view(r) for r in db.scalars(select(Recurring).order_by(Recurring.active.desc(), Recurring.next_due))]


@router.post("/recurring")
def add_recurring(data: RecurringIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    r = recurring.create(db, user, label=data.label, category=data.category, amount_kobo=data.amount_kobo, frequency=data.frequency, first_due=data.first_due,
                         department_id=data.department_id, supplier=data.supplier)
    db.commit()
    recurring.run_due(db)
    return recurring.view(r)


@router.post("/recurring/{rid}/stop")
def stop_recurring(rid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    r = db.get(Recurring, rid) or _missing("Repeating cost")
    r.active = False
    db.commit()
    return recurring.view(r)
