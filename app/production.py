"""Expenses, batches, stock, losses, dressing and freshness.

Stock is never typed in as a number that overwrites history. It is the SUM of stock_movements, in base units
(eggs, kg) x 1000. Sales add a 'sold' movement automatically; a void adds a 'void_return'. A stock count adds
a 'count_adjust' for the difference, so the history of what happened is always kept.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, pricing
from .errors import BusinessError
from .models import Animal, Batch, Conversion, Expense, Order, OrderItem, Product, StockMovement, User
from .money import to_milli

EXPENSE_CATEGORIES = ("feed", "labour", "vet", "transport", "utilities", "packaging", "sorting", "equipment", "structure", "chicks", "purchase_stock", "other")
# kinds a person can record by hand, and their direction
RECORD_KINDS = {"produced": 1, "loss_died": -1, "loss_broken": -1, "loss_spoiled": -1, "gift": -1, "home_use": -1}
LOSS_KINDS = ("loss_died", "loss_broken", "loss_spoiled")
POSITIVE_KINDS = ("produced", "count_adjust", "convert_in", "void_return")


# ---------------------------------------------------------------- batches and expenses
def add_expense(db: Session, user: User, *, spent_on: date, category: str, amount_kobo: int, description: str = "", supplier: str = "",
                batch_id: int | None = None, animal_id: int | None = None, department_id: int | None = None, quantity_kg=None, covers_days: int | None = None,
                supplier_id: int | None = None, paid_kobo: int | None = None) -> Expense:
    """Money spent. With no batch, animal or department it is a GENERAL farm cost (wages, electricity, structures) shared across the farm."""
    from .models import Animal, Department

    if sum(x is not None for x in (batch_id, animal_id, department_id)) > 1:
        raise BusinessError("A cost belongs to one batch, one animal or one department, or to the whole farm. Choose one.")
    if category not in EXPENSE_CATEGORIES:
        raise BusinessError(f"Category must be one of: {', '.join(EXPENSE_CATEGORIES)}.")
    if amount_kobo <= 0:
        raise BusinessError("An expense must be more than zero.")
    if spent_on > clock.local_today():
        raise BusinessError("An expense cannot be dated in the future.")
    if batch_id is not None and db.get(Batch, batch_id) is None:
        raise BusinessError("That batch was not found.")
    if animal_id is not None and db.get(Animal, animal_id) is None:
        raise BusinessError("That animal was not found.")
    if department_id is not None and db.get(Department, department_id) is None:
        raise BusinessError("That department was not found.")
    if covers_days in (0, ""):
        covers_days = None
    if covers_days is not None:
        batch_row = db.get(Batch, batch_id) if batch_id is not None else None
        if animal_id is not None or (batch_id is not None and (batch_row is None or batch_row.kind != "layer")):
            raise BusinessError("A cost for one animal, broiler or fish batch is counted when it is spent. Only farm, department and laying-flock costs can be spread over days.")
        if not 1 <= int(covers_days) <= 3660:
            raise BusinessError("The period must be between 1 day and 10 years.")
        covers_days = int(covers_days) if int(covers_days) > 1 else None
    qty = None
    if quantity_kg not in (None, "", 0):
        qty = to_milli(quantity_kg)
        if qty <= 0:
            raise BusinessError("The quantity must be more than zero.")
    on_credit = False
    if supplier_id is not None:
        from .models import Supplier

        sup = db.get(Supplier, supplier_id)
        if sup is None:
            raise BusinessError("That supplier was not found.")
        supplier = sup.name
        if paid_kobo is not None and not 0 <= paid_kobo <= amount_kobo:
            raise BusinessError("The amount paid cannot be more than the cost.")
        on_credit = paid_kobo is not None and paid_kobo < amount_kobo
    elif paid_kobo is not None and paid_kobo < amount_kobo:
        raise BusinessError("Choose the supplier you owe the rest to. Without a supplier, a cost is paid in full.")
    exp = Expense(spent_on=spent_on, category=category, amount_kobo=amount_kobo, description=description.strip()[:200], supplier=supplier.strip()[:80],
                  batch_id=batch_id, animal_id=animal_id, department_id=department_id, quantity_milli=qty, covers_days=covers_days, created_by=user.id, supplier_id=supplier_id, on_credit=on_credit)
    db.add(exp)
    db.flush()
    if on_credit and paid_kobo:
        from .models import SupplierPayment

        db.add(SupplierPayment(supplier_id=supplier_id, expense_id=exp.id, amount_kobo=paid_kobo, method="cash", paid_on=spent_on, reference="paid when bought", created_by=user.id))
    return exp


def set_period(db: Session, expense: Expense, covers_days: int | None) -> Expense:
    """Change the number of days an existing farm or department cost covers (the money does not change, only the months it is counted in)."""
    if expense.voided_at:
        raise BusinessError("This expense is voided.")
    batch = db.get(Batch, expense.batch_id) if expense.batch_id else None
    if expense.animal_id or (expense.batch_id and (batch is None or batch.kind != "layer")):
        raise BusinessError("Costs of one animal, broiler or fish batch are counted when spent. Only farm, department and laying-flock costs can be spread.")
    if covers_days is not None and not 1 <= covers_days <= 3660:
        raise BusinessError("The period must be between 1 day and 10 years.")
    expense.covers_days = covers_days if covers_days and covers_days > 1 else None
    return expense


def void_expense(db: Session, user: User, expense: Expense, reason: str) -> Expense:
    if expense.voided_at:
        raise BusinessError("This expense is already voided.")
    if len(reason.strip()) < 3:
        raise BusinessError("Give a reason for voiding the expense.")
    expense.voided_at, expense.voided_by, expense.void_reason = clock.utcnow(), user.id, reason.strip()[:300]
    return expense


def expense_total(db: Session, **filters) -> int:
    q = select(func.coalesce(func.sum(Expense.amount_kobo), 0)).where(Expense.voided_at.is_(None))
    for column, value in filters.items():
        q = q.where(getattr(Expense, column) == value)
    return db.scalar(q)


def add_batch_sample(db: Session, user: User, batch: Batch, sampled_on: date, sample_size: int, avg_weight_kg) -> None:
    from .models import BatchSample

    if sampled_on > clock.local_today():
        raise BusinessError("A sample cannot be dated in the future.")
    if sample_size < 1:
        raise BusinessError("Weigh at least one fish or bird.")
    milli = to_milli(avg_weight_kg)
    if milli <= 0:
        raise BusinessError("The average weight must be more than zero.")
    db.add(BatchSample(batch_id=batch.id, sampled_on=sampled_on, sample_size=sample_size, avg_weight_milli=milli, recorded_by=user.id))
    db.flush()


def batch_samples(db: Session, batch: Batch) -> list[dict]:
    from .models import BatchSample

    rows = db.scalars(select(BatchSample).where(BatchSample.batch_id == batch.id).order_by(BatchSample.sampled_on, BatchSample.id))
    return [{"on": r.sampled_on.isoformat(), "sample_size": r.sample_size, "avg_weight_kg": r.avg_weight_milli / 1000} for r in rows]


# ---------------------------------------------------------------- stock movements
def on_hand_milli(db: Session, product_id: int) -> int:
    return db.scalar(select(func.coalesce(func.sum(StockMovement.quantity_milli), 0)).where(StockMovement.product_id == product_id))


def _product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise BusinessError("That product was not found.")
    return product


def record_movement(db: Session, user: User, product_id: int, kind: str, quantity, *, batch_id: int | None = None,
                    lot_date: date | None = None, note: str = "", head_count: int | None = None) -> StockMovement:
    if kind not in RECORD_KINDS:
        raise BusinessError(f"Kind must be one of: {', '.join(RECORD_KINDS)}.")
    product = _product(db, product_id)
    milli = to_milli(quantity) * RECORD_KINDS[kind]
    if batch_id is not None:
        batch = db.get(Batch, batch_id)
        if batch is None:
            raise BusinessError("That batch was not found.")
        if batch.family != product.family:
            raise BusinessError(f"That batch is for {batch.family}, but {product.name} belongs to {product.family}.")
    if head_count is not None and head_count < 0:
        raise BusinessError("The head count cannot be negative.")
    today = clock.local_today()
    if lot_date and lot_date > today:
        raise BusinessError("A collection date cannot be in the future.")
    move = StockMovement(product_id=product.id, batch_id=batch_id, kind=kind, quantity_milli=milli, head_count=head_count,
                         occurred_at=clock.utcnow(), lot_date=(lot_date or today) if kind == "produced" else None,
                         note=note.strip()[:200], created_by=user.id)
    db.add(move)
    db.flush()
    return move


def count_stock(db: Session, user: User, product_id: int, counted) -> StockMovement | None:
    """A stock take: set what is really there. Records the difference as a movement, so nothing is overwritten."""
    product = _product(db, product_id)
    try:
        q = Decimal(str(counted))
    except (InvalidOperation, ValueError):
        raise BusinessError("Enter the counted quantity as a number.")
    if q < 0:
        raise BusinessError("A counted quantity cannot be negative.")
    milli = 0 if q == 0 else to_milli(q)
    diff = milli - on_hand_milli(db, product.id)
    if diff == 0:
        return None
    today = clock.local_today()
    move = StockMovement(product_id=product.id, kind="count_adjust", quantity_milli=diff, occurred_at=clock.utcnow(),
                         lot_date=today if diff > 0 else None, note=f"Stock count: {milli / 1000:g} {product.base_unit}", created_by=user.id)
    db.add(move)
    db.flush()
    return move


def dress(db: Session, user: User, from_product_id: int, to_product_id: int, from_qty, to_qty, note: str = "",
          batch_id: int | None = None) -> Conversion:
    """Dress live birds: live kg out, dressed kg in. The weight lost is recorded, which the yield report uses."""
    src, dst = _product(db, from_product_id), _product(db, to_product_id)
    if src.id == dst.id or src.family != dst.family:
        raise BusinessError("Choose two different products of the same family, for example Chicken - Live and Chicken - Dressed.")
    if src.base_unit != dst.base_unit:
        raise BusinessError("Both products must be counted in the same unit.")
    f, t = to_milli(from_qty), to_milli(to_qty)
    if t > f:
        raise BusinessError("Dressed weight cannot be more than the live weight.")
    now = clock.utcnow()
    conv = Conversion(from_product_id=src.id, to_product_id=dst.id, from_qty_milli=f, to_qty_milli=t, occurred_at=now,
                      batch_id=batch_id, note=note.strip()[:200], created_by=user.id)
    db.add(conv)
    db.flush()
    db.add_all([
        StockMovement(product_id=src.id, kind="convert_out", quantity_milli=-f, occurred_at=now, conversion_id=conv.id, batch_id=batch_id, created_by=user.id),
        StockMovement(product_id=dst.id, kind="convert_in", quantity_milli=t, occurred_at=now, lot_date=clock.to_local(now).date(),
                      conversion_id=conv.id, batch_id=batch_id, created_by=user.id),
    ])
    return conv


# ---------------------------------------------------------------- hooks used by sales
def add_sale_movements(db: Session, order: Order) -> None:
    for item in order.items:
        product = db.get(Product, item.product_id)
        if product.category == "livestock":
            continue        # animals are counted in heads from the herd register, not in kg
        db.add(StockMovement(product_id=item.product_id, kind="sold", quantity_milli=-(item.quantity_milli * product.base_per_sale_unit),
                             occurred_at=order.created_at, order_item_id=item.id, note=order.number, created_by=order.cashier_id))


def reverse_sale_movements(db: Session, order: Order) -> None:
    now = clock.utcnow()
    for item in order.items:
        product = db.get(Product, item.product_id)
        if product.category == "livestock":
            continue
        db.add(StockMovement(product_id=item.product_id, kind="void_return", quantity_milli=item.quantity_milli * product.base_per_sale_unit,
                             occurred_at=now, order_item_id=item.id, note=f"Void of {order.number}"))


# ---------------------------------------------------------------- reading stock
def _lot_date(m: StockMovement) -> date:
    return m.lot_date or clock.to_local(m.occurred_at).date()


def freshness(db: Session, product: Product) -> list[dict]:
    """Remaining stock by collection date, oldest first. Everything that leaves stock is taken from the oldest lot first."""
    moves = db.scalars(select(StockMovement).where(StockMovement.product_id == product.id).order_by(StockMovement.occurred_at, StockMovement.id))
    lots: list[list] = []
    for m in moves:
        if m.quantity_milli > 0:
            lots.append([_lot_date(m), m.quantity_milli])
        else:
            need = -m.quantity_milli
            for lot in sorted(lots, key=lambda x: x[0]):
                if need <= 0:
                    break
                take = min(lot[1], need)
                lot[1] -= take
                need -= take
    today = clock.local_today()
    merged: dict[date, int] = {}
    for d, q in lots:
        if q > 0:
            merged[d] = merged.get(d, 0) + q
    out = []
    for d in sorted(merged):
        age = (today - d).days
        out.append({"lot_date": d.isoformat(), "quantity": merged[d] / 1000, "age_days": age,
                    "expired": bool(product.shelf_life_days is not None and age > product.shelf_life_days)})
    return out


def stock_levels(db: Session) -> list[dict]:
    rows = []
    last_counts = dict(db.execute(select(StockMovement.product_id, func.max(StockMovement.occurred_at)).where(StockMovement.kind == "count_adjust").group_by(StockMovement.product_id)).all())
    for p in db.scalars(select(Product).where(Product.active.is_(True), Product.track_stock.is_(True)).order_by(Product.sort_order, Product.name)):
        if p.category == "livestock":
            # live animals are counted in heads: the ones that are for sale, out of everything alive on the farm
            alive = db.scalar(select(func.count(Animal.id)).where(Animal.product_id == p.id, Animal.status == "alive")) or 0
            for_sale = db.scalar(select(func.count(Animal.id)).where(Animal.product_id == p.id, Animal.status == "alive", Animal.for_sale.is_(True))) or 0
            rows.append({"product_id": p.id, "name": p.name, "base_unit": "head", "sale_unit": "head", "base_per_sale_unit": 1, "on_hand": for_sale, "on_hand_sale_units": for_sale,
                         "heads": True, "on_farm": alive, "low_stock_level": None, "low": False, "negative": False, "shelf_life_days": None, "lots": [],
                         "has_expired": False, "last_count": None})
            continue
        have = on_hand_milli(db, p.id)
        lots = freshness(db, p) if p.shelf_life_days is not None else []
        rows.append({
            "product_id": p.id, "name": p.name, "base_unit": p.base_unit, "sale_unit": p.sale_unit, "base_per_sale_unit": p.base_per_sale_unit,
            "on_hand": have / 1000, "on_hand_sale_units": round(have / 1000 / p.base_per_sale_unit, 3),
            "low_stock_level": p.low_stock_milli / 1000 if p.low_stock_milli is not None else None,
            "low": p.low_stock_milli is not None and have < p.low_stock_milli, "negative": have < 0,
            "shelf_life_days": p.shelf_life_days, "lots": lots, "has_expired": any(l["expired"] for l in lots),
            "last_count": clock.to_local(last_counts[p.id]).strftime("%Y-%m-%d") if p.id in last_counts else None,
        })
    return rows


def movement_log(db: Session, product_id: int | None = None, limit: int = 60) -> list[dict]:
    q = select(StockMovement, Product.name, Product.base_unit).join(Product, Product.id == StockMovement.product_id).order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc()).limit(min(limit, 300))
    if product_id:
        q = q.where(StockMovement.product_id == product_id)
    from .views import local_iso

    return [{"id": m.id, "at": local_iso(m.occurred_at), "product": name, "base_unit": unit, "kind": m.kind, "quantity": m.quantity_milli / 1000,
             "head_count": m.head_count, "note": m.note, "batch_id": m.batch_id} for m, name, unit in db.execute(q)]


def loss_summary(db: Session, start: datetime, end: datetime) -> list[dict]:
    """Produced vs sold vs lost per product in a period."""
    out = []
    for p in db.scalars(select(Product).where(Product.track_stock.is_(True)).order_by(Product.sort_order)):
        def total(*kinds):
            return db.scalar(select(func.coalesce(func.sum(StockMovement.quantity_milli), 0)).where(
                StockMovement.product_id == p.id, StockMovement.kind.in_(kinds), StockMovement.occurred_at >= start, StockMovement.occurred_at < end))
        produced, sold, voided = total("produced", "convert_in"), -total("sold"), total("void_return")
        lost = {k: -total(k) for k in LOSS_KINDS}
        other = {k: -total(k) for k in ("gift", "home_use")}
        if not (produced or sold or any(lost.values()) or any(other.values())):
            continue
        out.append({"product": p.name, "base_unit": p.base_unit, "produced": produced / 1000, "sold": (sold - voided) / 1000,
                    "lost": {k: v / 1000 for k, v in lost.items()}, "lost_total": sum(lost.values()) / 1000,
                    "gift_home": sum(other.values()) / 1000, "converted_out": -total("convert_out") / 1000})
    return out


def attention(db: Session) -> list[dict]:
    """Things that need a person today: negative or low stock, old eggs, overdue pre-orders."""
    items = []
    for row in stock_levels(db):
        if row["negative"]:
            items.append({"kind": "stock_negative", "message": f"{row['name']}: the system shows less than zero in stock. Do a stock count."})
        elif row["low"]:
            items.append({"kind": "stock_low", "message": f"{row['name']}: only {row['on_hand']:g} {row['base_unit']} left (alert level {row['low_stock_level']:g})."})
        for lot in row["lots"]:
            if lot["expired"]:
                items.append({"kind": "stock_old", "message": f"{row['name']}: {lot['quantity']:g} {row['base_unit']} collected on {lot['lot_date']} are {lot['age_days']} days old (limit {row['shelf_life_days']}). Sell these first."})
    from . import herd as herd_svc
    from .models import Animal
    h = herd_svc.Herd(db)
    for a in db.scalars(select(Animal).where(Animal.status == "alive")):
        f = herd_svc.figures(db, a, h)
        series = h.series.get(a.id) or []
        if not series:
            items.append({"kind": "animal_unweighed", "message": f"{a.tag} has never been weighed."})
        elif (h.today - series[-1][0]).days >= herd_svc.OVERDUE_WEIGH_DAYS:
            items.append({"kind": "animal_overdue", "message": f"{a.tag} was last weighed {(h.today - series[-1][0]).days} days ago."})
        if f.get("slow_gainer"):
            items.append({"kind": "animal_slow", "message": f"{a.tag} has barely gained weight in 4 weeks (+{f['gain_28d_kg']} kg) while upkeep keeps adding up."})
        if f.get("underwater"):
            items.append({"kind": "animal_underwater", "message": f"{a.tag} has cost more to keep than it would sell for today."})
    from . import farm

    items.extend(farm.attention(db))
    from .models import Preorder
    from .preorders import late_info

    now = clock.utcnow()
    for pre in db.scalars(select(Preorder).where(Preorder.status == "open")):
        info = late_info(db, pre, now)
        if info["late_days"] > 0:
            items.append({"kind": "preorder_late", "message": f"Pre-order {pre.number} ({pre.customer.name}) is {info['late_days']} day(s) past its hold. Late fee so far: {info['fee_kobo'] / 100:,.2f} naira."})
    return items
