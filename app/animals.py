"""The cow and goat register: one record per animal, found by its ear-tag serial number."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, herd as herd_svc, pricing, production
from .errors import BusinessError
from .models import Animal, AnimalHealth, DeletedRecord, AnimalSaleFlag, AnimalWeight, Product, User
from .money import to_milli
from .security import is_manager

MAX_WEIGHT_KG = 1500


# ---------------------------------------------------------------- helpers
def age_text(dob: date | None, today: date | None = None) -> str | None:
    if not dob:
        return None
    today = today or clock.local_today()
    months = (today.year - dob.year) * 12 + today.month - dob.month - (1 if today.day < dob.day else 0)
    if months < 1:
        return f"{max((today - dob).days, 0)} days"
    years, rem = divmod(months, 12)
    return f"{years} yr{'s' if years != 1 else ''}" + (f" {rem} mo" if rem else "") if years else f"{rem} mo"


def next_tag(db: Session, product: Product) -> str:
    """Serial numbers run COW-0001, COW-0002... per kind and are never reused, because animals are never deleted."""
    prefix = re.sub(r"[^A-Z]", "", (product.family or product.name).upper())[:3] or "ANI"
    top = 0
    for (tag,) in db.execute(select(Animal.tag).where(Animal.tag.like(f"{prefix}-%"))):
        m = re.fullmatch(rf"{prefix}-(\d+)", tag)
        if m:
            top = max(top, int(m.group(1)))
    return f"{prefix}-{top + 1:04d}"


def _check_weight(kg) -> int:
    milli = to_milli(kg)
    if milli <= 0:
        raise BusinessError("The weight must be more than zero.")
    if milli > MAX_WEIGHT_KG * 1000:
        raise BusinessError(f"{kg} kg is more than any cow or goat. Check the number.")
    return milli


# ---------------------------------------------------------------- register
def add_animal(db: Session, user: User, *, product_id: int, sex: str, source: str, acquired_on: date, tag: str | None = None, purchase_cost_kobo: int = 0,
               weight_kg=None, dob: date | None = None, dob_estimated: bool = False, breed: str = "", mother_id: int | None = None, note: str = "") -> Animal:
    product = db.get(Product, product_id)
    if product is None or product.category != "livestock":
        raise BusinessError("Animals can be registered for cows and goats only.")
    if sex not in ("male", "female"):
        raise BusinessError("Sex must be male or female.")
    if source not in ("bought", "born"):
        raise BusinessError("Say whether the animal was bought or born on the farm.")
    today = clock.local_today()
    if source == "born":
        dob = dob or acquired_on
        acquired_on = dob
    if acquired_on > today or (dob and dob > today):
        raise BusinessError("Dates cannot be in the future.")
    if dob and dob > acquired_on:
        raise BusinessError("An animal cannot be born after it arrived.")
    if purchase_cost_kobo < 0:
        raise BusinessError("The purchase cost cannot be negative.")
    milli = _check_weight(weight_kg) if weight_kg not in (None, "", 0) else None
    if source == "born" and milli is None:
        raise BusinessError("Enter the birth weight. A home-born animal's starting value is its weight times the price per kg.")
    if mother_id is not None:
        mother = db.get(Animal, mother_id)
        if mother is None or mother.sex != "female":
            raise BusinessError("The mother must be a female animal in the register.")
    tag = (tag or "").strip().upper() or next_tag(db, product)
    if db.scalar(select(Animal.id).where(func.upper(Animal.tag) == tag)):
        raise BusinessError(f"Serial number {tag} is already used.")
    if source == "bought":
        start_value = purchase_cost_kobo
    else:
        at = clock.day_bounds_utc(acquired_on)[1]
        price = pricing.price_row(db, product.id, at) or pricing.price_row(db, product.id)
        if price is None:
            raise BusinessError(f"{product.name} has no price yet. Set a price first, because a home-born animal's value is its weight times the price per kg.")
        start_value = round(price.price_kobo * milli / 1000)
    animal = Animal(tag=tag[:40], product_id=product.id, sex=sex, source=source, acquired_on=acquired_on, dob=dob, dob_estimated=dob_estimated, breed=breed.strip()[:60],
                    mother_id=mother_id, purchase_cost_kobo=purchase_cost_kobo if source == "bought" else 0, start_value_kobo=start_value,
                    for_sale=(sex == "male"), note=note.strip()[:300])
    db.add(animal)
    db.flush()
    if milli:
        db.add(AnimalWeight(animal_id=animal.id, weighed_on=acquired_on, weight_milli=milli, weighed_by=user.id, note="first weight"))
        db.flush()
    return animal


def add_weight(db: Session, animal: Animal, user: User, weighed_on: date, weight_kg) -> AnimalWeight:
    if animal.status != "alive":
        raise BusinessError(f"{animal.tag} is {animal.status}, so it cannot be weighed.")
    if weighed_on > clock.local_today():
        raise BusinessError("A weighing cannot be dated in the future.")
    if weighed_on < animal.acquired_on:
        raise BusinessError("A weighing cannot be dated before the animal arrived.")
    w = AnimalWeight(animal_id=animal.id, weighed_on=weighed_on, weight_milli=_check_weight(weight_kg), weighed_by=user.id)
    db.add(w)
    db.flush()
    return w


def bulk_weigh(db: Session, user: User, weighed_on: date, entries: list[dict]) -> int:
    """Weigh-in day: one weight per animal tag. Blank entries are skipped. All or nothing."""
    done = 0
    for e in entries:
        if e.get("weight_kg") in (None, ""):
            continue
        animal = db.get(Animal, e["animal_id"])
        if animal is None:
            raise BusinessError("One of the animals was not found.")
        add_weight(db, animal, user, weighed_on, e["weight_kg"])
        done += 1
    return done


def mark_died(db: Session, animal: Animal, died_on: date | None = None) -> Animal:
    if animal.status != "alive":
        raise BusinessError(f"Animal {animal.tag} is already {animal.status}.")
    animal.status, animal.died_on, animal.for_sale = "died", died_on or clock.local_today(), False
    return animal


def set_for_sale(db: Session, animal: Animal, user: User, for_sale: bool, reason: str) -> Animal:
    """Males start for sale and females do not. Only a manager or owner changes it, and every change is logged."""
    if animal.status != "alive":
        raise BusinessError(f"{animal.tag} is {animal.status}, so it cannot be put up for sale.")
    if animal.for_sale == for_sale:
        raise BusinessError(f"{animal.tag} is already {'for sale' if for_sale else 'not for sale'}.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason, so the record shows why.")
    animal.for_sale = for_sale
    db.add(AnimalSaleFlag(animal_id=animal.id, for_sale=for_sale, changed_by=user.id, reason=reason.strip()[:300], created_at=clock.utcnow()))
    return animal


def weigh_in_list(db: Session, product_id: int | None = None) -> list[dict]:
    """Alive animals, longest since last weighed first, so the staff member works down the list."""
    today = clock.local_today()
    rows = []
    q = select(Animal).where(Animal.status == "alive")
    if product_id:
        q = q.where(Animal.product_id == product_id)
    for a in db.scalars(q):
        s = herd_svc.weights_of(db, a.id)
        last = s[-1] if s else None
        rows.append({"id": a.id, "tag": a.tag, "product": a.product.name, "sex": a.sex, "age": age_text(a.dob, today),
                     "last_weight": last[1] / 1000 if last else None, "last_weighed_on": last[0].isoformat() if last else None,
                     "days_since": (today - last[0]).days if last else None, "due": last is None or (today - last[0]).days >= 7})
    rows.sort(key=lambda r: (r["days_since"] is not None, -(r["days_since"] or 0), r["tag"]))
    return rows


# ---------------------------------------------------------------- health records
def add_health(db: Session, animal: Animal, user: User, recorded_on: date, problem: str, treatment: str = "", cost_kobo: int = 0, corrects: AnimalHealth | None = None, reason: str = "") -> AnimalHealth:
    problem = problem.strip()
    if len(problem) < 3:
        raise BusinessError("Say what was wrong with the animal.")
    if recorded_on > clock.local_today():
        raise BusinessError("A health entry cannot be dated in the future.")
    if cost_kobo < 0:
        raise BusinessError("The cost cannot be negative.")
    if cost_kobo and not is_manager(user):
        raise BusinessError("Only a manager or the owner enters medicine costs. Record the treatment and ask them to add the cost.", 403)
    entry = AnimalHealth(animal_id=animal.id, recorded_on=recorded_on, problem=problem[:200], treatment=treatment.strip()[:300], cost_kobo=cost_kobo, recorded_by=user.id,
                         created_at=clock.utcnow(), corrects_id=corrects.id if corrects else None, correction_reason=reason.strip()[:300])
    if cost_kobo:
        exp = production.add_expense(db, user, spent_on=recorded_on, category="vet", amount_kobo=cost_kobo, description=f"{animal.tag}: {problem}"[:200], animal_id=animal.id)
        entry.expense_id = exp.id
    db.add(entry)
    db.flush()
    return entry


def correct_health(db: Session, user: User, old: AnimalHealth, recorded_on: date, problem: str, treatment: str, cost_kobo: int | None, reason: str) -> AnimalHealth:
    if old.superseded_by:
        raise BusinessError("This entry was already corrected. Correct the newer one.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason for the correction.")
    animal = db.get(Animal, old.animal_id)
    cost = old.cost_kobo if cost_kobo is None else cost_kobo
    if cost != old.cost_kobo and not is_manager(user):
        raise BusinessError("Only a manager or the owner changes a medicine cost.", 403)
    if old.expense_id:
        from .models import Expense
        production.void_expense(db, user, db.get(Expense, old.expense_id), f"Health entry corrected: {reason}")
    new = add_health(db, animal, user, recorded_on, problem, treatment, cost, corrects=old, reason=reason)
    old.superseded_by = new.id
    return new


def health_of(db: Session, animal: Animal) -> list[dict]:
    from .models import User as U
    names = {u.id: u.full_name for u in db.scalars(select(U))}
    rows = db.scalars(select(AnimalHealth).where(AnimalHealth.animal_id == animal.id).order_by(AnimalHealth.recorded_on.desc(), AnimalHealth.id.desc()))
    return [{"id": h.id, "recorded_on": h.recorded_on.isoformat(), "problem": h.problem, "treatment": h.treatment, "cost_kobo": h.cost_kobo, "by": names.get(h.recorded_by, ""),
             "corrected": h.superseded_by is not None, "is_correction": h.corrects_id is not None, "correction_reason": h.correction_reason} for h in rows]


# ---------------------------------------------------------------- views
def summary(db: Session, animal: Animal, show_money: bool, herd: herd_svc.Herd | None = None) -> dict:
    """Staff see the tag card: kind, sex, age, weight and price per kg. Managers and owners also see cost, profit, health and signals."""
    herd = herd or herd_svc.Herd(db)
    series = herd_svc.weights_of(db, animal.id)
    latest = series[-1] if series else None
    price = pricing.price_row(db, animal.product_id)
    per_kg = price.price_kobo if price else None
    ask = herd_svc.asking_price(db, animal, herd) if animal.status == "alive" else {"method": animal.product.pricing_method, "price_kobo": None}
    out = {
        "id": animal.id, "tag": animal.tag, "product_id": animal.product_id, "product": animal.product.name, "sex": animal.sex, "status": animal.status,
        "for_sale": animal.for_sale and animal.status == "alive", "age": age_text(animal.dob), "dob": animal.dob.isoformat() if animal.dob else None, "dob_estimated": animal.dob_estimated,
        "breed": animal.breed, "source": animal.source, "acquired_on": animal.acquired_on.isoformat(), "died_on": animal.died_on.isoformat() if animal.died_on else None,
        "latest_weight": latest[1] / 1000 if latest else None, "latest_weighed_on": latest[0].isoformat() if latest else None,
        "price_per_kg_kobo": per_kg, "note": animal.note,
        "estimated_price_kobo": round(per_kg * latest[1] / 1000) if per_kg and latest else None,
    }
    if not show_money:
        return out
    out["price_method"], out["asking_price_kobo"] = ask["method"], ask["price_kobo"]
    mother = db.get(Animal, animal.mother_id) if animal.mother_id else None
    out.update(herd_svc.figures(db, animal, herd))
    out.update({"mother_tag": mother.tag if mother else None, "purchase_cost_kobo": animal.purchase_cost_kobo,
                "weights": [{"on": d.isoformat(), "kg": w / 1000} for d, w in series]})
    if len(series) >= 2:
        out["weight_gain"] = (series[-1][1] - series[0][1]) / 1000
        out["weight_gain_days"] = (series[-1][0] - series[0][0]).days
    return out


def search(db: Session, q: str, limit: int = 12) -> list[Animal]:
    q = q.strip().upper()
    if not q:
        return []
    return list(db.scalars(select(Animal).where(func.upper(Animal.tag).like(f"%{q}%"), Animal.status != "deleted").order_by(Animal.tag).limit(limit)))


def set_pricing(db: Session, product: Product, method: str, markup_pct) -> Product:
    """How one kind of animal is priced: by weight (price per kg) or by cost (what the animal has cost + a profit %)."""
    if product.category != "livestock":
        raise BusinessError("Only cows, goats and other livestock are priced this way.")
    if method not in ("weight", "cost"):
        raise BusinessError("Pricing method must be 'weight' or 'cost'.")
    pct = Decimal(str(markup_pct if markup_pct is not None else 0))
    if pct < 0 or pct > 500:
        raise BusinessError("The profit percentage must be between 0 and 500.")
    product.pricing_method = method
    product.markup_bp = int(pct * 100)
    return product


def delete_animal(db: Session, user: User, animal: Animal, reason: str) -> DeletedRecord:
    """Owner only. The profile disappears from every list and report and its own costs are cancelled. Its share of shared costs
    stays where it was charged: it is not handed to the other animals or to the farm. A record of what was deleted is kept."""
    import json

    from .models import Expense, Order, OrderItem

    if animal.status == "deleted":
        raise BusinessError("This animal profile is already deleted.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason for deleting the profile.")
    sold = db.scalar(select(OrderItem.id).join(Order, Order.id == OrderItem.order_id).where(OrderItem.animal_id == animal.id, Order.status == "completed"))
    if sold:
        raise BusinessError("This animal was sold. Sold animals are part of your sales history and cannot be deleted.")
    snap = summary(db, animal, True)
    snap["health"] = health_of(db, animal)
    rec = DeletedRecord(kind="animal", serial=animal.tag, title=f"{animal.product.name}, {animal.sex}", snapshot=json.dumps(snap, default=str), reason=reason.strip()[:300],
                        deleted_by=user.id, deleted_on=clock.local_today())
    db.add(rec)
    now = clock.utcnow()
    for e in db.scalars(select(Expense).where(Expense.animal_id == animal.id, Expense.voided_at.is_(None))):
        e.voided_at, e.voided_by, e.void_reason = now, user.id, f"Profile {animal.tag} deleted"
    animal.status, animal.died_on = "deleted", clock.local_today()
    db.flush()
    return rec
