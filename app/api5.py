"""Credit sales routes: who owes, receiving a payment, credit limits."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import credit, orders as orders_svc
from .api import _missing
from .models import Customer, User
from .security import current_user, get_db, require_manager

router = APIRouter(prefix="/api")


class LimitIn(BaseModel):
    credit_limit_kobo: int = Field(ge=0, le=10_000_000_000)


class ReceiveIn(BaseModel):
    amount_kobo: int
    method: str
    reference: str = ""


@router.get("/credit/owing")
def owing(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return credit.ageing(db)


@router.get("/customers/{cid}/statement")
def statement(cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return credit.statement(db, db.get(Customer, cid) or _missing("Customer"))


@router.put("/customers/{cid}/credit")
def set_limit(cid: int, data: LimitIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    c = db.get(Customer, cid) or _missing("Customer")
    c.credit_limit_kobo = data.credit_limit_kobo
    db.commit()
    return credit.statement(db, c)


@router.post("/customers/{cid}/payments")
def receive(cid: int, data: ReceiveIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = db.get(Customer, cid) or _missing("Customer")
    shift = orders_svc.ensure_shift(db, user)
    applied = credit.receive_payment(db, user, c, data.amount_kobo, data.method, data.reference, shift)
    db.commit()
    return {"applied": applied, **credit.statement(db, c)}
