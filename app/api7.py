"""Supplier routes: the list, what the farm owes, paying, price history."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import suppliers
from .api import _missing
from .models import Supplier, User
from .security import get_db, require_manager

router = APIRouter(prefix="/api")


class SupplierIn(BaseModel):
    name: str
    phone: str = ""
    note: str = ""


class PayIn(BaseModel):
    amount_kobo: int
    method: str
    reference: str = ""


@router.get("/suppliers")
def list_suppliers(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    owed = {r["supplier_id"]: r for r in suppliers.payables(db)["suppliers"]}
    return [{"id": s.id, "name": s.name, "phone": s.phone, "note": s.note, "owing_kobo": owed.get(s.id, {}).get("owing_kobo", 0)}
            for s in db.scalars(select(Supplier).where(Supplier.active.is_(True)).order_by(Supplier.name))]


@router.post("/suppliers")
def add_supplier(data: SupplierIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    s = suppliers.create(db, data.name, data.phone, data.note)
    db.commit()
    return {"id": s.id, "name": s.name, "phone": s.phone, "note": s.note, "owing_kobo": 0}


@router.get("/payables")
def payables(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return suppliers.payables(db)


@router.get("/suppliers/{sid}/statement")
def statement(sid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return suppliers.statement(db, db.get(Supplier, sid) or _missing("Supplier"))


@router.get("/suppliers/{sid}/prices")
def prices(sid: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return suppliers.price_history(db, db.get(Supplier, sid) or _missing("Supplier"))


@router.post("/suppliers/{sid}/payments")
def pay(sid: int, data: PayIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    sup = db.get(Supplier, sid) or _missing("Supplier")
    applied = suppliers.pay(db, user, sup, data.amount_kobo, data.method, data.reference)
    db.commit()
    return {"applied": applied, **suppliers.statement(db, sup)}
