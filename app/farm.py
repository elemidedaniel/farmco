"""Departments, broiler / fish / layer batches, daily eggs, and automatic product costs.

A batch is one group of birds or fish with its own serial number (BRL-0001, LYR-0001, FSH-0001). Broilers and fish are
stocked, fed, and closed with an overall weight: that closing weight is what goes into stock. Layers lay eggs every day;
the daily record adds eggs to stock. Costs: money spent on a batch goes straight to it; shared department costs and the
farm's general costs reach it through herd.Herd (weight-days). Deaths are never hidden: the batch's whole cost is spread
over the kilos that survived, so mortality shows up in the cost per kg.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, herd as herd_svc, pricing, production, spread, trace as trace_svc
from .errors import BusinessError
from .models import Animal as Animal_, Batch, BatchDeath, DeletedRecord, Department, Expense, LayerDaily, Product, StockMovement, User
from .money import to_milli

KINDS = {
    # kind: (serial prefix, department name, output product, department type)
    "broiler": ("BRL", "Broilers", "Chicken - Dressed", "broilers"),
    "layer": ("LYR", "Layers", None, "layers"),
    "fish": ("FSH", "Fish", "Catfish", "fish"),
}
EGG_PRODUCTS = ("Eggs - Min", "Eggs - Max")
LAYER_MEAT_PRODUCT = "Layer - Dressed"
MEAT_COST_SHARE_FALLBACK = 0.10      # share of a layer flock's cost given to its meat when no meat price is set yet
PLURALS = {"Cow": "Cows", "Goat": "Goats", "Ram": "Rams", "Pig": "Pigs"}


# ---------------------------------------------------------------- departments
def ensure_departments(db: Session) -> None:
    """Every kind of animal sold live gets a department; birds and fish get theirs. Safe to call any time."""
    order = db.scalar(select(func.coalesce(func.max(Department.sort_order), 0))) or 0
    have = {d.product_id for d in db.scalars(select(Department)) if d.product_id}
    for p in db.scalars(select(Product).where(Product.category == "livestock").order_by(Product.sort_order, Product.name)):
        if p.id not in have:
            order += 10
            name = PLURALS.get(p.name, p.name if p.name.endswith("s") else p.name + "s")
            if db.scalar(select(Department.id).where(Department.name == name)):
                name = p.name
            db.add(Department(name=name, type="animals", product_id=p.id, sort_order=order))
    for kind, (_, name, _, typ) in KINDS.items():
        if not db.scalar(select(Department.id).where(Department.type == typ)):
            order += 10
            db.add(Department(name=name, type=typ, sort_order=order + 100))
    db.flush()


def department_of(db: Session, kind: str) -> Department:
    typ = KINDS[kind][3]
    d = db.scalar(select(Department).where(Department.type == typ))
    if d is None:
        ensure_departments(db)
        d = db.scalar(select(Department).where(Department.type == typ))
    return d


def departments(db: Session) -> list[dict]:
    herd = herd_svc.Herd(db)
    out = []
    rank = {"animals": 0, "broilers": 1, "layers": 2, "fish": 3}
    prod_order = {p.id: p.sort_order for p in db.scalars(select(Product))}
    ordered = sorted(db.scalars(select(Department).where(Department.active.is_(True))), key=lambda d: (rank.get(d.type, 9), prod_order.get(d.product_id, 0), d.id))
    for d in ordered:
        row = {"id": d.id, "name": d.name, "type": d.type, "product_id": d.product_id}
        if d.type == "animals":
            row["alive"] = db.scalar(select(func.count(Animal_.id)).where(Animal_.product_id == d.product_id, Animal_.status == "alive"))
            row["for_sale"] = db.scalar(select(func.count(Animal_.id)).where(Animal_.product_id == d.product_id, Animal_.status == "alive", Animal_.for_sale.is_(True)))
        else:
            row["open_batches"] = db.scalar(select(func.count(Batch.id)).where(Batch.department_id == d.id, Batch.status == "open"))
            row["birds"] = sum(batch_alive(db, b) for b in db.scalars(select(Batch).where(Batch.department_id == d.id, Batch.status == "open")))
        out.append(row)
    return out



# ---------------------------------------------------------------- batches
def _next_serial(db: Session, prefix: str) -> str:
    top = 0
    for (s,) in db.execute(select(Batch.serial).where(Batch.serial.like(f"{prefix}-%"))):
        m = re.fullmatch(rf"{prefix}-(\d+)", s or "")
        if m:
            top = max(top, int(m.group(1)))
    return f"{prefix}-{top + 1:04d}"


def _product_named(db: Session, name: str) -> Product:
    p = db.scalar(select(Product).where(Product.name == name))
    if p is None:
        raise BusinessError(f"The product {name} is missing. Add it on the Products screen first.")
    return p


def create_batch(db: Session, user: User, *, kind: str, started_on: date, start_count: int, name: str = "", expected_days: int | None = None,
                 laying_months: int | None = None, chicks_cost_kobo: int = 0, note: str = "") -> Batch:
    if kind not in KINDS:
        raise BusinessError("A batch is for broilers, layers or fish.")
    if start_count < 1:
        raise BusinessError("Enter how many birds or fish came in.")
    if started_on > clock.local_today():
        raise BusinessError("A batch cannot start in the future.")
    if chicks_cost_kobo < 0:
        raise BusinessError("The cost of the chicks cannot be negative.")
    prefix, _, out_name, _ = KINDS[kind]
    serial = _next_serial(db, prefix)
    name = (name.strip() or serial)[:80]
    if db.scalar(select(Batch.id).where(Batch.name == name)):
        raise BusinessError(f"A batch named {name} already exists.")
    out = _product_named(db, out_name) if out_name else _product_named(db, EGG_PRODUCTS[0])
    dept = department_of(db, kind)
    batch = Batch(name=name, serial=serial, kind=kind, family=out.family, started_on=started_on, start_count=start_count, department_id=dept.id,
                  expected_days=(expected_days if expected_days is not None else (45 if kind == "broiler" else 0)),
                  laying_months=laying_months or 18, output_product_id=None if kind == "layer" else out.id, note=note.strip()[:300])
    db.add(batch)
    db.flush()
    if chicks_cost_kobo:
        production.add_expense(db, user, spent_on=started_on, category="chicks", amount_kobo=chicks_cost_kobo,
                               description=f"{serial}: {'chicks' if kind != 'fish' else 'fingerlings'}", batch_id=batch.id)
    return batch


def deaths_of(db: Session, batch: Batch) -> int:
    return db.scalar(select(func.coalesce(func.sum(BatchDeath.count), 0)).where(BatchDeath.batch_id == batch.id)) or 0


def batch_alive(db: Session, batch: Batch) -> int:
    if batch.status == "closed":
        return 0
    return max(0, batch.start_count - deaths_of(db, batch))


def record_deaths(db: Session, user: User, batch: Batch, day: date, count: int, cause: str = "") -> BatchDeath:
    if batch.status != "open":
        raise BusinessError("This batch is closed.")
    if count < 1:
        raise BusinessError("Enter how many died.")
    if day < batch.started_on or day > clock.local_today():
        raise BusinessError("Choose a day between the batch's start and today.")
    if count > batch_alive(db, batch):
        raise BusinessError(f"Only {batch_alive(db, batch)} are still alive in {batch.serial}.")
    row = BatchDeath(batch_id=batch.id, day=day, count=count, cause=cause.strip()[:120], recorded_by=user.id)
    db.add(row)
    db.flush()
    return row


def set_for_sale(db: Session, batch: Batch, flag: bool) -> Batch:
    """Layers are only sold off as meat when the owner or manager puts the flock up for sale."""
    if batch.kind != "layer":
        raise BusinessError("Only layer flocks are put up for sale this way. Broilers and fish are closed when they are ready.")
    if batch.status != "open":
        raise BusinessError("This batch is closed.")
    batch.for_sale = bool(flag)
    return batch


def close_batch(db: Session, user: User, batch: Batch, *, closed_on: date | None, weight_kg, count: int | None = None,
                weight_basis: str = "dressed", yield_pct=None) -> Batch:
    """Close a batch with the overall weight of what was packed (or the live weight, with the dressing yield), and add it to stock."""
    if batch.status != "open":
        raise BusinessError("This batch is already closed.")
    closed_on = closed_on or clock.local_today()
    if closed_on < batch.started_on or closed_on > clock.local_today():
        raise BusinessError("Choose a closing date between the start of the batch and today.")
    if batch.kind == "layer" and not batch.for_sale:
        raise BusinessError("A layer flock is only sold off when the owner or manager has put it up for sale. Put it up for sale first.")
    alive = batch_alive(db, batch)
    count = alive if count is None else count
    if count < 1 or count > alive:
        raise BusinessError(f"{alive} are still alive in {batch.serial}. Enter how many were packed (1 to {alive}).")
    milli = to_milli(weight_kg)
    if milli <= 0:
        raise BusinessError("Enter the overall weight of the batch. It is used to work out the average weight and the cost per kg.")
    if weight_basis == "live":
        if yield_pct is None or not (30 <= float(yield_pct) <= 95):
            raise BusinessError("Enter the dressing yield (usually 65 to 80 percent) to turn live weight into packed weight.")
        milli = round(milli * float(yield_pct) / 100)
    elif weight_basis != "dressed":
        raise BusinessError("Weight basis must be dressed or live.")
    if (milli / count) > 15000 and batch.kind != "fish":
        raise BusinessError(f"{milli / count / 1000:.1f} kg per bird is too heavy. Check the weight and the count.")
    lost = alive - count
    if lost:
        db.add(BatchDeath(batch_id=batch.id, day=closed_on, count=lost, cause="not packed at closing", recorded_by=user.id))
    out = db.get(Product, batch.output_product_id) if batch.output_product_id else _product_named(db, LAYER_MEAT_PRODUCT)
    batch.output_product_id = out.id
    batch.status, batch.closed_on, batch.closed_count, batch.closed_weight_milli = "closed", closed_on, count, milli
    db.add(StockMovement(product_id=out.id, batch_id=batch.id, kind="produced", quantity_milli=milli, lot_date=closed_on, occurred_at=clock.utcnow(),
                         note=f"{batch.serial} closed: {count} birds" if batch.kind != "fish" else f"{batch.serial} closed: {count} fish", created_by=user.id))
    db.flush()
    return batch


# ---------------------------------------------------------------- layers: daily eggs
def _egg_products(db: Session) -> tuple[Product, Product]:
    return _product_named(db, EGG_PRODUCTS[0]), _product_named(db, EGG_PRODUCTS[1])


def record_daily(db: Session, user: User, batch: Batch, day: date, eggs_min: int, eggs_max: int, broken: int = 0, deaths: int = 0) -> LayerDaily:
    """One day's eggs for a layer batch. Entering the same day again corrects it: stock changes by the difference only."""
    if batch.kind != "layer":
        raise BusinessError("Daily eggs are recorded for layer batches.")
    if batch.status != "open":
        raise BusinessError("This layer batch is closed.")
    if min(eggs_min, eggs_max, broken, deaths) < 0:
        raise BusinessError("Numbers cannot be negative.")
    if day < batch.started_on or day > clock.local_today():
        raise BusinessError("Choose a day between the start of the batch and today.")
    hens = batch.start_count - deaths_of(db, batch)
    row = db.scalar(select(LayerDaily).where(LayerDaily.batch_id == batch.id, LayerDaily.day == day))
    old = (row.eggs_min, row.eggs_max, row.deaths) if row else (0, 0, 0)
    if deaths - old[2] > hens:
        raise BusinessError(f"Only {hens} hens are left in {batch.serial}.")
    if eggs_min + eggs_max > (hens + old[2]) * 2 and eggs_min + eggs_max > 0:
        raise BusinessError(f"{eggs_min + eggs_max} eggs is more than two per hen. Check the numbers.")
    now = clock.utcnow()
    if row is None:
        row = LayerDaily(batch_id=batch.id, day=day, recorded_by=user.id)
        db.add(row)
    else:
        row.updated_by, row.updated_at = user.id, now
    row.eggs_min, row.eggs_max, row.broken, row.deaths = eggs_min, eggs_max, broken, deaths
    db.flush()
    pmin, pmax = _egg_products(db)
    for product, new, was in ((pmin, eggs_min, old[0]), (pmax, eggs_max, old[1])):
        diff = new - was
        if diff:
            db.add(StockMovement(product_id=product.id, batch_id=batch.id, kind="produced" if diff > 0 else "count_adjust", quantity_milli=diff * 1000,
                                 lot_date=day, occurred_at=now, layer_daily_id=row.id, note=f"{batch.serial} eggs {day.isoformat()}" + ("" if was == 0 else " (corrected)"),
                                 created_by=user.id))
    death_row = db.scalar(select(BatchDeath).where(BatchDeath.layer_daily_id == row.id))
    if deaths and death_row is None:
        db.add(BatchDeath(batch_id=batch.id, day=day, count=deaths, cause="daily record", recorded_by=user.id, layer_daily_id=row.id))
    elif death_row is not None:
        if deaths:
            death_row.count = deaths
        else:
            db.delete(death_row)
    db.flush()
    return row


def layer_days(db: Session, batch: Batch, limit: int = 30) -> list[dict]:
    rows = db.scalars(select(LayerDaily).where(LayerDaily.batch_id == batch.id).order_by(LayerDaily.day.desc()).limit(limit)).all()
    return [{"id": r.id, "day": r.day.isoformat(), "eggs_min": r.eggs_min, "eggs_max": r.eggs_max, "total": r.eggs_min + r.eggs_max, "broken": r.broken, "deaths": r.deaths} for r in rows]


def eggs_total(db: Session, batch: Batch) -> int:
    return db.scalar(select(func.coalesce(func.sum(LayerDaily.eggs_min + LayerDaily.eggs_max), 0)).where(LayerDaily.batch_id == batch.id)) or 0


# ---------------------------------------------------------------- batch costs and summary
def _batch_money(db: Session, batch: Batch):
    """(expense, amount that counts so far). A flock's feed bought for 30 days counts day by day, so a lump purchase does not spike the cost of the eggs."""
    end = batch.closed_on or clock.local_today()
    for e in db.scalars(select(Expense).where(Expense.batch_id == batch.id, Expense.voided_at.is_(None))):
        yield e, (spread.cum(e.amount_kobo, e.spent_on, e.covers_days, end) if e.covers_days else e.amount_kobo)


def direct_costs(db: Session, batch: Batch) -> dict:
    by_cat: dict[str, int] = defaultdict(int)
    feed_milli = 0
    for e, part in _batch_money(db, batch):
        by_cat[e.category] += part
        if e.category == "feed" and e.quantity_milli:
            feed_milli += round(e.quantity_milli * part / e.amount_kobo) if e.amount_kobo else 0
    return {"by_category": dict(by_cat), "total": sum(by_cat.values()), "feed_kg": feed_milli / 1000}


def total_cost(db: Session, batch: Batch, herd: herd_svc.Herd) -> tuple[int, int, int]:
    """(money spent on the batch itself, its share of department and general costs so far, total)."""
    direct = direct_costs(db, batch)["total"]
    shared = herd.batch_share.get(batch.id, 0)
    return direct, shared, direct + shared


def _meat_share(db: Session, batch: Batch) -> float:
    """What part of a sold-off layer flock's cost belongs to its meat: by value of the meat against the value of the eggs it laid."""
    if batch.closed_weight_milli is None:
        return 0.0
    meat = db.get(Product, batch.output_product_id) if batch.output_product_id else None
    row = pricing.price_row(db, meat.id) if meat else None
    if not row:
        return MEAT_COST_SHARE_FALLBACK
    meat_value = batch.closed_weight_milli / 1000 * row.price_kobo
    egg_value = 0.0
    for p in _egg_products(db):
        qty = db.scalar(select(func.coalesce(func.sum(StockMovement.quantity_milli), 0)).where(StockMovement.batch_id == batch.id, StockMovement.product_id == p.id, StockMovement.kind.in_(("produced", "count_adjust")))) / 1000
        pr = pricing.price_row(db, p.id)
        egg_value += qty * (pr.price_kobo if pr else 0)
    return meat_value / (meat_value + egg_value) if meat_value + egg_value > 0 else MEAT_COST_SHARE_FALLBACK


def layer_costing(db: Session, batch: Batch, herd: herd_svc.Herd) -> dict:
    """What a laying flock really costs per egg. The hens themselves are bought once and wear out over their laying life, so only the
    part of their price used up so far goes on the eggs; what is left is the flock's book value, which comes back as meat when it is sold.
    Hens that die take their remaining value with them (written off)."""
    direct_by_cat = direct_costs(db, batch)["by_category"]
    hens_price = direct_by_cat.get("chicks", 0)
    first_egg = db.scalar(select(func.min(LayerDaily.day)).where(LayerDaily.batch_id == batch.id))
    # feed, medicine and labour spent before the first egg is rearing: it is part of what the hens cost, not a cost of the eggs
    rearing = sum(part for e, part in _batch_money(db, batch) if e.category != "chicks" and (first_egg is None or e.spent_on < first_egg))
    running = max(0, sum(direct_by_cat.values()) - hens_price - rearing)
    shared = herd.batch_share.get(batch.id, 0)
    if first_egg is None:
        rearing, shared = rearing + shared, 0
    running += shared
    capital = hens_price + rearing
    end = batch.closed_on or clock.local_today()
    life = max(1, round((batch.laying_months or 18) * 30.4))
    used = 0.0 if first_egg is None else min(1.0, max(0, (end - first_egg).days) / life)      # wear starts with the first egg
    dead = deaths_of(db, batch) / batch.start_count if batch.start_count else 0
    wear = round(capital * used)
    written_off = round(capital * (1 - used) * min(1.0, dead))
    book = max(0, capital - wear - written_off)
    return {"hens_price_kobo": capital, "bought_price_kobo": hens_price, "rearing_kobo": rearing, "running_kobo": running, "wear_kobo": wear, "written_off_kobo": written_off,
            "book_value_kobo": book, "egg_pool_kobo": running + wear + written_off, "total_kobo": running + capital}


def unit_cost(db: Session, batch: Batch, product: Product, herd: herd_svc.Herd) -> int | None:
    """What one base unit (kg, egg) of this product from this batch cost, in kobo, or None if it cannot be known yet."""
    total = total_cost(db, batch, herd)[2]
    if batch.kind in ("broiler", "fish"):
        if not batch.closed_weight_milli:
            return None
        return round(total * 1000 / batch.closed_weight_milli)
    if batch.kind == "layer":
        lc = layer_costing(db, batch, herd)
        if lc["hens_price_kobo"] <= 0:                 # the hens' price was never entered: fall back to sharing by value
            if product.name == LAYER_MEAT_PRODUCT:
                if not batch.closed_weight_milli:
                    return None
                return round(total * _meat_share(db, batch) * 1000 / batch.closed_weight_milli)
            eggs = eggs_total(db, batch)
            if eggs <= 0:
                return None
            return round(total * (1 - (_meat_share(db, batch) if batch.status == "closed" else 0.0)) / eggs)
        if product.name == LAYER_MEAT_PRODUCT:
            if not batch.closed_weight_milli:
                return None
            return round(lc["book_value_kobo"] * 1000 / batch.closed_weight_milli)       # the hens' unused value is what the meat cost
        eggs = eggs_total(db, batch)
        return round(lc["egg_pool_kobo"] / eggs) if eggs > 0 else None
    return None


def refresh_auto_costs(db: Session, user: User, herd: herd_svc.Herd | None = None) -> list[dict]:
    """Set each product's cost from what the batches that made its stock really cost. Runs after every cost, closing and egg entry.
    The cost is the average over the newest batches that cover the stock on hand (or the latest batch if nothing is on hand)."""
    herd = herd or herd_svc.Herd(db)
    changed = []
    batches: dict[int, Batch] = {}
    for p in db.scalars(select(Product).where(Product.auto_cost.is_(True), Product.category != "livestock", Product.track_stock.is_(True))):
        lots = db.execute(select(StockMovement.batch_id, StockMovement.quantity_milli).where(
            StockMovement.product_id == p.id, StockMovement.batch_id.is_not(None), StockMovement.kind.in_(("produced", "count_adjust")),
            StockMovement.quantity_milli > 0).order_by(StockMovement.lot_date.desc(), StockMovement.id.desc())).all()
        if not lots:
            continue
        need = max(production.on_hand_milli(db, p.id), 0) or lots[0][1]
        weighted = taken = 0
        for bid, qty in lots:
            batch = batches.get(bid) or batches.setdefault(bid, db.get(Batch, bid))
            unit = unit_cost(db, batch, p, herd)
            if unit is None:
                continue
            take = min(qty, need - taken)
            if take <= 0:
                break
            weighted += unit * take
            taken += take
        if taken <= 0:
            continue
        cost = round(weighted / taken)
        row = pricing.set_cost(db, p, cost, user)
        if row:
            changed.append({"product": p.name, "cost_per_base_kobo": cost})
    db.flush()
    return changed


def sales_block(db: Session, batch: Batch, herd: herd_svc.Herd, tr: dict) -> dict:
    """Everything that happened to what this batch made: sold, lost, used at home, still in stock; money in, cost out, profit and margin."""
    per = tr.get(batch.id, {})
    rows, revenue, cost_sold, cost_lost, stock_cost, if_sold = [], 0, 0, 0, 0, 0
    sold_q = made_q = 0
    for pid, rec in sorted(per.items()):
        p = db.get(Product, pid)
        unit = unit_cost(db, batch, p, herd) or 0
        stock = rec["made"] - rec["sold"] - rec["lost"] - rec["own"]
        price = pricing.price_row(db, pid)
        revenue += rec["revenue_kobo"]
        cost_sold += round(unit * rec["sold"] / 1000)
        cost_lost += round(unit * (rec["lost"] + rec["own"]) / 1000)
        stock_cost += round(unit * max(stock, 0) / 1000)
        if price and stock > 0:
            if_sold += round(price.price_kobo * stock / 1000)
        is_egg = p.name in EGG_PRODUCTS
        if not (batch.kind == "layer" and not is_egg):
            sold_q, made_q = sold_q + rec["sold"], made_q + rec["made"]
        rows.append({"product": p.name, "unit": "egg" if is_egg else "kg", "made": rec["made"] / 1000, "sold": rec["sold"] / 1000, "lost": rec["lost"] / 1000, "own_use": rec["own"] / 1000,
                     "in_stock": max(stock, 0) / 1000, "revenue_kobo": rec["revenue_kobo"], "avg_price_kobo": round(rec["revenue_kobo"] * 1000 / rec["sold"]) if rec["sold"] else None,
                     "cost_per_unit_kobo": unit, "sold_pct": round(rec["sold"] * 100 / rec["made"], 1) if rec["made"] else None})
    out = {"rows": rows, "if_rest_sold_kobo": if_sold, "revenue_kobo": revenue, "cost_of_sold_kobo": cost_sold, "cost_of_lost_kobo": cost_lost, "stock_at_cost_kobo": stock_cost,
           "profit_on_sold_kobo": revenue - cost_sold - cost_lost,
           "margin_pct": round((revenue - cost_sold - cost_lost) * 100 / revenue, 1) if revenue else None,
           "sold_pct": round(sold_q * 100 / made_q, 1) if made_q else None}
    all_gone = bool(rows) and all(r["in_stock"] <= 0.0005 for r in rows)
    out["sold_out"] = bool(batch.status == "closed" and all_gone)
    out["stage"] = ("sold out" if out["sold_out"] else "selling" if revenue else "laying" if batch.status == "open" and batch.kind == "layer" else "in stock" if stock_cost else "growing" if batch.status == "open" else "closed")
    return out


def summary(db: Session, batch: Batch, herd: herd_svc.Herd, show_money: bool = True, tr: dict | None = None) -> dict:
    today = clock.local_today()
    deaths = deaths_of(db, batch)
    end = batch.closed_on or today
    age = (end - batch.started_on).days
    alive = batch_alive(db, batch)
    out = {
        "id": batch.id, "serial": batch.serial, "name": batch.name, "kind": batch.kind, "status": batch.status, "department_id": batch.department_id,
        "started_on": batch.started_on.isoformat(), "closed_on": batch.closed_on.isoformat() if batch.closed_on else None, "age_days": age,
        "start_count": batch.start_count, "deaths": deaths, "alive": alive, "note": batch.note, "for_sale": batch.for_sale,
        "mortality_pct": round(deaths * 100 / batch.start_count, 1) if batch.start_count else 0.0,
        "closed_count": batch.closed_count, "closed_weight_kg": batch.closed_weight_milli / 1000 if batch.closed_weight_milli else None,
        "avg_weight_kg": round(batch.closed_weight_milli / 1000 / batch.closed_count, 3) if batch.closed_weight_milli and batch.closed_count else None,
        "samples": production.batch_samples(db, batch), "expected_days": batch.expected_days,
    }
    if batch.kind == "broiler" and batch.expected_days:
        out["days_left"] = max(0, batch.expected_days - age) if batch.status == "open" else 0
        out["ready_on"] = (batch.started_on + timedelta(days=batch.expected_days)).isoformat()
    if batch.kind == "layer":
        eggs = eggs_total(db, batch)
        days = layer_days(db, batch, 30)
        recent = days[:7]
        hens = alive
        rate = None
        if recent and hens:
            rate = round(sum(d["total"] for d in recent) * 100 / (len(recent) * hens), 1)
        out.update({"eggs_total": eggs, "eggs_recent": days, "lay_rate_pct": rate, "laying_months": batch.laying_months,
                    "lay_until": (batch.started_on + timedelta(days=round(batch.laying_months * 30.4))).isoformat(),
                    "today_recorded": any(d["day"] == today.isoformat() for d in days)})
    if show_money:
        direct, shared, total = total_cost(db, batch, herd)
        d = direct_costs(db, batch)
        out.update({"direct_kobo": direct, "shared_kobo": shared, "total_cost_kobo": total, "by_category_kobo": d["by_category"], "feed_kg": d["feed_kg"]})
        if batch.kind in ("broiler", "fish") and batch.closed_weight_milli:
            out["cost_per_kg_kobo"] = round(total * 1000 / batch.closed_weight_milli)
            out["mortality_cost_kobo"] = round(total * deaths / batch.start_count) if batch.start_count else 0      # about: dead birds' share of the whole cost
            kg_if_none_died = batch.closed_weight_milli / 1000 * batch.start_count / max(batch.closed_count, 1)
            out["cost_per_kg_if_none_died_kobo"] = round(total / kg_if_none_died) if kg_if_none_died else None
            if d["feed_kg"]:
                out["fcr"] = round(d["feed_kg"] / (batch.closed_weight_milli / 1000), 2)       # kg of feed per kg of meat
            row = pricing.price_row(db, batch.output_product_id)
            if row:
                out["price_per_kg_kobo"] = row.price_kobo
                out["profit_per_kg_kobo"] = row.price_kobo - out["cost_per_kg_kobo"]
                out["expected_profit_kobo"] = round(row.price_kobo * batch.closed_weight_milli / 1000) - total
        if batch.kind == "layer":
            eggs = out["eggs_total"]
            lc = layer_costing(db, batch, herd)
            out["layer_cost"] = lc
            if eggs:
                out["cost_per_egg_kobo"] = round((lc["egg_pool_kobo"] if lc["hens_price_kobo"] else total) / eggs)
                out["running_cost_per_egg_kobo"] = round(lc["running_kobo"] / eggs)
        sales = sales_block(db, batch, herd, tr if tr is not None else trace_svc.trace(db))
        book = out.get("layer_cost", {}).get("book_value_kobo", 0) if batch.status == "open" else 0
        sales["net_so_far_kobo"] = sales["revenue_kobo"] + sales["stock_at_cost_kobo"] + book - total       # profit counting what you still own at cost
        sales["total_cost_kobo"] = total
        if batch.status == "closed":
            sales["if_all_sold_profit_kobo"] = sales["revenue_kobo"] + sales["if_rest_sold_kobo"] - total
        out["sales"] = sales
        # how sure are the weights behind the cost? guessed until someone weighs a sample
        if batch.kind in ("broiler", "fish") and batch.status == "open":
            last = max((x["on"] for x in out["samples"]), default=None) if out["samples"] else None
            out["weights_guessed"] = last is None
            out["days_since_weighed"] = (today - date.fromisoformat(last)).days if last else None
    return out


def delete_batch(db: Session, user: User, batch: Batch, reason: str) -> DeletedRecord:
    """Owner only. Only a batch that has not put anything into stock can be deleted. Its own costs are cancelled; a record is kept."""
    import json

    if batch.status == "deleted":
        raise BusinessError("This batch is already deleted.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason for deleting the batch.")
    if batch.status == "closed" or db.scalar(select(StockMovement.id).where(StockMovement.batch_id == batch.id)):
        raise BusinessError("This batch has put stock on the shelf, so it is part of your history. Closed batches and flocks with egg records cannot be deleted.")
    snap = summary(db, batch, herd_svc.Herd(db))
    rec = DeletedRecord(kind="batch", serial=batch.serial or batch.name, title=f"{batch.kind} batch, {batch.start_count} at start", snapshot=json.dumps(snap, default=str),
                        reason=reason.strip()[:300], deleted_by=user.id, deleted_on=clock.local_today())
    db.add(rec)
    now = clock.utcnow()
    for e in db.scalars(select(Expense).where(Expense.batch_id == batch.id, Expense.voided_at.is_(None))):
        e.voided_at, e.voided_by, e.void_reason = now, user.id, f"Batch {batch.serial} deleted"
    batch.status, batch.closed_on = "deleted", clock.local_today()
    db.flush()
    return rec


def list_batches(db: Session, herd: herd_svc.Herd, kind: str | None = None, show_money: bool = True) -> list[dict]:
    tr = trace_svc.trace(db) if show_money else None
    q = select(Batch).where(Batch.status != "deleted").order_by(Batch.status.desc(), Batch.started_on.desc(), Batch.id.desc())
    if kind:
        q = q.where(Batch.kind == kind)
    return [summary(db, b, herd, show_money, tr) for b in db.scalars(q)]


def compare_closed(db: Session, herd: herd_svc.Herd, kind: str) -> dict:
    """Best and worst closed batch of a kind, by profit per kg (broilers, fish)."""
    rows = [s for s in list_batches(db, herd, kind) if s["status"] == "closed" and s.get("profit_per_kg_kobo") is not None]
    if len(rows) < 2:
        return {"best": rows[0] if rows else None, "worst": None}
    rows.sort(key=lambda r: r["profit_per_kg_kobo"])
    return {"best": rows[-1], "worst": rows[0]}


def attention(db: Session) -> list[dict]:
    """Batch things that need a person today."""
    items = []
    today = clock.local_today()
    from . import credit

    ag = credit.ageing(db)
    for c in ag["customers"]:
        if c["overdue_kobo"]:
            items.append({"kind": "overdue_debt", "message": f"{c['name']} owes ₦{c['owing_kobo'] / 100:,.2f} and the oldest part is {c['oldest_days']} days old (payment is due after {ag['due_days']} days). Collect it, and sell no more on credit until then."})
    tr = trace_svc.trace(db)
    for b in db.scalars(select(Batch).where(Batch.status == "closed", Batch.kind.in_(("broiler", "fish")))):
        left = sum(r["made"] - r["sold"] - r["lost"] - r["own"] for r in tr.get(b.id, {}).values()) / 1000
        if left > 0.05 and b.closed_on and (today - b.closed_on).days >= 5:
            items.append({"kind": "unsold_stock", "message": f"{b.serial} still has {left:.1f} kg unsold, {(today - b.closed_on).days} days after packing. Sell it, or it may spoil."})
    for b in db.scalars(select(Batch).where(Batch.status == "open")):
        alive = batch_alive(db, b)
        if b.kind == "broiler" and b.expected_days:
            left = (b.started_on + timedelta(days=b.expected_days) - today).days
            if left <= 0:
                items.append({"kind": "batch_ready", "message": f"{b.serial} is {-left} day(s) past its expected packing day. Weigh and close it."})
            elif left <= 3:
                items.append({"kind": "batch_ready", "message": f"{b.serial} will be ready to pack in {left} day(s)."})
        if b.kind in ("broiler", "fish") and (today - b.started_on).days >= 7:
            from .models import BatchSample

            last = db.scalar(select(func.max(BatchSample.sampled_on)).where(BatchSample.batch_id == b.id))
            if last is None or (today - last).days >= 7:
                items.append({"kind": "weigh_batch", "message": f"{b.serial}: no sample weighing for {'ever' if last is None else str((today - last).days) + ' days'}. Its cost is based on a guessed weight until you weigh about 10 birds or fish."})
        recent = db.scalar(select(func.coalesce(func.sum(BatchDeath.count), 0)).where(BatchDeath.batch_id == b.id, BatchDeath.day >= today - timedelta(days=2)))
        if alive and recent and recent * 100 / max(alive + recent, 1) >= 1.0:
            items.append({"kind": "mortality_spike", "message": f"{b.serial}: {recent} died in the last 3 days ({recent * 100 / (alive + recent):.1f}% of the flock)."})
        if b.kind == "layer":
            if not db.scalar(select(LayerDaily.id).where(LayerDaily.batch_id == b.id, LayerDaily.day == today)):
                items.append({"kind": "eggs_not_recorded", "message": f"{b.serial}: today's eggs have not been recorded."})
            rows = db.execute(select(LayerDaily.eggs_min + LayerDaily.eggs_max).where(LayerDaily.batch_id == b.id).order_by(LayerDaily.day.desc()).limit(10)).scalars().all()
            if len(rows) >= 8 and alive:
                last3, before = sum(rows[:3]) / 3, sum(rows[3:8]) / 5
                if before > 0 and last3 < before * 0.85:
                    items.append({"kind": "lay_drop", "message": f"{b.serial}: egg count dropped {round((1 - last3 / before) * 100)}% over the last 3 days. Check feed, water and health."})
            end = b.started_on + timedelta(days=round(b.laying_months * 30.4))
            if today >= end and not b.for_sale:
                items.append({"kind": "layer_old", "message": f"{b.serial} has reached its {b.laying_months} months of laying. Consider putting the flock up for sale."})
    return items
