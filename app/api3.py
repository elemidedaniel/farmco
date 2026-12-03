"""Phase 2.5 routes: the cow and goat register, weigh-in, health records, herd upkeep, fish samples."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import animals as animals_svc, clock, herd as herd_svc, pricing, production
from .api import _missing
from .models import Animal, AnimalHealth, AnimalSaleFlag, Batch, Product, User
from .security import current_user, get_db, is_manager, require, require_manager

router = APIRouter(prefix="/api")


class AnimalIn(BaseModel):
    product_id: int
    sex: str
    source: str
    acquired_on: date
    tag: str | None = None
    purchase_cost_kobo: int = Field(0, ge=0)
    weight_kg: Decimal | None = None
    dob: date | None = None
    dob_estimated: bool = False
    breed: str = ""
    mother_id: int | None = None
    note: str = ""


class WeightIn(BaseModel):
    weighed_on: date
    weight_kg: Decimal = Field(gt=0)


class WeighEntry(BaseModel):
    animal_id: int
    weight_kg: Decimal | None = None


class WeighIn(BaseModel):
    weighed_on: date
    entries: list[WeighEntry]


class ForSaleIn(BaseModel):
    for_sale: bool
    reason: str = ""


class HealthIn(BaseModel):
    recorded_on: date
    problem: str
    treatment: str = ""
    cost_kobo: int = Field(0, ge=0)


class HealthCorrectIn(HealthIn):
    reason: str
    cost_kobo: int | None = Field(None, ge=0)


class PricingIn(BaseModel):
    method: str
    markup_pct: Decimal | None = Decimal(0)


class SampleIn(BaseModel):
    sampled_on: date
    sample_size: int = Field(ge=1)
    avg_weight_kg: Decimal = Field(gt=0)


# ---------------------------------------------------------------- register
@router.post("/animals")
def add_animal(data: AnimalIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    a = animals_svc.add_animal(db, user, **data.model_dump())
    db.commit()
    return animals_svc.summary(db, a, True)


@router.get("/animals")
def list_animals(status: str | None = None, sex: str | None = None, product_id: int | None = None, for_sale: bool | None = None, q: str = "",
                 user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    query = select(Animal).where(Animal.status != "deleted").order_by(Animal.status, Animal.tag)
    if status:
        query = query.where(Animal.status == status)
    if sex:
        query = query.where(Animal.sex == sex)
    if product_id:
        query = query.where(Animal.product_id == product_id)
    if for_sale is not None:
        query = query.where(Animal.for_sale == for_sale, Animal.status == "alive")
    if q.strip():
        query = query.where(Animal.tag.ilike(f"%{q.strip()}%"))
    herd = herd_svc.Herd(db)
    return [animals_svc.summary(db, a, True, herd) for a in db.scalars(query)]


@router.get("/animals/lookup")
def lookup(q: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Type a serial number. Staff get the tag card (kind, sex, age, weight, price per kg); managers also open the full profile."""
    herd = herd_svc.Herd(db)
    return [animals_svc.summary(db, a, False, herd) for a in animals_svc.search(db, q)]


@router.get("/animals/available")
def available(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Animals the counter may sell: alive and for sale (males by default, females only when a manager put them up)."""
    q = select(Animal).where(Animal.product_id == product_id, Animal.status == "alive", Animal.for_sale.is_(True)).order_by(Animal.tag)
    herd = herd_svc.Herd(db)
    return [animals_svc.summary(db, a, False, herd) for a in db.scalars(q)]


@router.get("/animals/weigh-in")
def weigh_in_list(product_id: int | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return animals_svc.weigh_in_list(db, product_id)


@router.post("/animals/weigh-in")
def weigh_in(data: WeighIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    n = animals_svc.bulk_weigh(db, user, data.weighed_on, [e.model_dump() for e in data.entries])
    db.commit()
    return {"saved": n}


@router.get("/animals/{animal_id}")
def get_animal(animal_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    a = db.get(Animal, animal_id) or _missing("Animal")
    out = animals_svc.summary(db, a, True)
    out["health"] = animals_svc.health_of(db, a)
    flags = db.scalars(select(AnimalSaleFlag).where(AnimalSaleFlag.animal_id == a.id).order_by(AnimalSaleFlag.id.desc()))
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    out["sale_log"] = [{"for_sale": f.for_sale, "by": names.get(f.changed_by, ""), "reason": f.reason, "at": f.created_at.isoformat()} for f in flags]
    return out


@router.post("/animals/{animal_id}/weights")
def add_weight(animal_id: int, data: WeightIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    a = db.get(Animal, animal_id) or _missing("Animal")
    animals_svc.add_weight(db, a, user, data.weighed_on, data.weight_kg)
    db.commit()
    return animals_svc.summary(db, a, is_manager(user))


@router.post("/animals/{animal_id}/died")
def animal_died(animal_id: int, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    a = db.get(Animal, animal_id) or _missing("Animal")
    animals_svc.mark_died(db, a)
    db.commit()
    return animals_svc.summary(db, a, True)


@router.post("/animals/{animal_id}/for-sale")
def for_sale(animal_id: int, data: ForSaleIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    a = db.get(Animal, animal_id) or _missing("Animal")
    animals_svc.set_for_sale(db, a, user, data.for_sale, data.reason)
    db.commit()
    return animals_svc.summary(db, a, True)


class DeleteIn(BaseModel):
    reason: str


@router.post("/animals/{animal_id}/delete")
def delete_animal(animal_id: int, data: DeleteIn, user: User = Depends(require("owner")), db: Session = Depends(get_db)) -> dict:
    a = db.get(Animal, animal_id) or _missing("Animal")
    animals_svc.delete_animal(db, user, a, data.reason)
    db.commit()
    return {"deleted": a.tag}


@router.get("/deleted")
def deleted_records(user: User = Depends(require("owner")), db: Session = Depends(get_db)) -> list[dict]:
    import json

    from .models import DeletedRecord

    names = {u.id: u.full_name for u in db.scalars(select(User))}
    return [{"id": r.id, "kind": r.kind, "serial": r.serial, "title": r.title, "reason": r.reason, "by": names.get(r.deleted_by, ""), "deleted_on": r.deleted_on.isoformat(),
             "snapshot": json.loads(r.snapshot)} for r in db.scalars(select(DeletedRecord).order_by(DeletedRecord.id.desc()))]


# ---------------------------------------------------------------- health
@router.post("/animals/{animal_id}/health")
def add_health(animal_id: int, data: HealthIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Any staff member records a health problem on the animal's profile. Only managers see the record and enter costs."""
    a = db.get(Animal, animal_id) or _missing("Animal")
    animals_svc.add_health(db, a, user, **data.model_dump())
    db.commit()
    return {"ok": True, "health": animals_svc.health_of(db, a) if is_manager(user) else None}


@router.post("/health/{health_id}/correct")
def correct_health(health_id: int, data: HealthCorrectIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    old = db.get(AnimalHealth, health_id) or _missing("Health entry")
    animals_svc.correct_health(db, user, old, data.recorded_on, data.problem, data.treatment, data.cost_kobo, data.reason)
    db.commit()
    return {"ok": True, "health": animals_svc.health_of(db, db.get(Animal, old.animal_id))}


# ---------------------------------------------------------------- herd costs
@router.get("/herd/kinds")
def kinds(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """The kinds of animal on the farm (cow, goat, sheep...). Any kind added as a livestock product shows up here. Pricing details: managers only."""
    out = []
    for p in db.scalars(select(Product).where(Product.category == "livestock", Product.active.is_(True)).order_by(Product.sort_order, Product.name)):
        alive = db.scalar(select(func.count(Animal.id)).where(Animal.product_id == p.id, Animal.status == "alive")) or 0
        row = {"id": p.id, "name": p.name, "alive": alive}
        if is_manager(user):
            price = pricing.price_row(db, p.id)
            row.update({"pricing_method": p.pricing_method, "markup_pct": p.markup_bp / 100, "price_per_kg_kobo": price.price_kobo if price else None})
        out.append(row)
    return out


@router.patch("/herd/kinds/{product_id}/pricing")
def set_pricing(product_id: int, data: PricingIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    p = db.get(Product, product_id) or _missing("Product")
    animals_svc.set_pricing(db, p, data.method, data.markup_pct)
    db.commit()
    return {"id": p.id, "pricing_method": p.pricing_method, "markup_pct": p.markup_bp / 100}


@router.get("/herd/costs")
def herd_costs(product_id: int | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    herd = herd_svc.Herd(db)
    tags = {a.id: a.tag for a in db.scalars(select(Animal))}
    key = f"herd:{product_id}" if product_id else None
    months = [{"month": m["month"], "pool_kobo": m["pool_kobo"], "animals": m["animals"], "weight_days": m["weight_days"], "pending_kobo": m["pending_kobo"],
               "shared_by_all": m["pool_key"] == "livestock",
               "rate_per_kg_day_kobo": round(m["rate_per_kg_day_kobo"], 2) if m["rate_per_kg_day_kobo"] else None,
               "shares": [{"tag": tags[k], "amount_kobo": v} for k, v in sorted(m["shares"].items(), key=lambda kv: -kv[1])]}
              for m in sorted(herd.months, key=lambda m: m["month"], reverse=True) if key is None or m["pool_key"] in (key, "livestock")]
    return {"overview": herd_svc.overview(db, herd, product_id), "months": months,
            "note": "Shared herd costs are split by weight-days. This is an estimate: it is only as accurate as the weekly weights and the costs recorded."}


@router.get("/herd/signals")
def herd_signals(product_id: int | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    herd = herd_svc.Herd(db)
    rows = []
    q = select(Animal).where(Animal.status == "alive").order_by(Animal.tag)
    if product_id:
        q = q.where(Animal.product_id == product_id)
    for a in db.scalars(q):
        f = herd_svc.figures(db, a, herd)
        if f.get("slow_gainer") or f.get("underwater") or (f.get("keep_month") or {}).get("verdict") == "sell soon":
            rows.append({"id": a.id, "tag": a.tag, "product": a.product.name, "slow_gainer": f.get("slow_gainer"), "underwater": f.get("underwater"), "gain_28d_kg": f.get("gain_28d_kg"),
                         "carried_cost_kobo": f["carried_cost_kobo"], "estimated_value_kobo": f.get("estimated_value_kobo"), "keep_month": f.get("keep_month")})
    return rows


# ---------------------------------------------------------------- fish and bird samples
@router.post("/batches/{batch_id}/samples")
def add_sample(batch_id: int, data: SampleIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    batch = db.get(Batch, batch_id) or _missing("Batch")
    production.add_batch_sample(db, user, batch, data.sampled_on, data.sample_size, data.avg_weight_kg)
    db.commit()
    return {"samples": production.batch_samples(db, batch)}
