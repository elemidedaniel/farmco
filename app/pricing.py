"""Prices, costs, settings and the product catalogue."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock
from .constants import CATEGORIES, DEFAULT_SETTINGS
from .errors import BusinessError
from .models import Alert, Cost, Price, Product, Setting, User
from .money import naira


def get_setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    return row.value if row else DEFAULT_SETTINGS[key]


def get_int_setting(db: Session, key: str) -> int:
    return int(get_setting(db, key))


def set_setting(db: Session, key: str, value: str) -> None:
    if key not in DEFAULT_SETTINGS:
        raise BusinessError(f"Unknown setting: {key}")
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))


def price_row(db: Session, product_id: int, at: datetime | None = None) -> Price | None:
    at = at or clock.utcnow()
    return db.scalar(
        select(Price)
        .where(Price.product_id == product_id, Price.effective_from <= at)
        .order_by(Price.effective_from.desc(), Price.id.desc())
        .limit(1)
    )


def cost_row(db: Session, product_id: int, at: datetime | None = None) -> Cost | None:
    at = at or clock.utcnow()
    return db.scalar(
        select(Cost)
        .where(Cost.product_id == product_id, Cost.effective_from <= at)
        .order_by(Cost.effective_from.desc(), Cost.id.desc())
        .limit(1)
    )


def sale_unit_price(db: Session, product: Product, at: datetime | None = None) -> int | None:
    """Price of ONE SALE UNIT (a whole crate, one kg), in kobo."""
    row = price_row(db, product.id, at)
    return row.price_kobo * product.base_per_sale_unit if row else None


def sale_unit_cost(db: Session, product: Product, at: datetime | None = None) -> int | None:
    row = cost_row(db, product.id, at)
    return row.cost_kobo * product.base_per_sale_unit if row else None


def set_price(db: Session, product: Product, price_kobo: int, user: User, reason: str = "") -> Price | None:
    if price_kobo <= 0:
        raise BusinessError("A price must be more than zero.")
    now = clock.utcnow()
    prev = price_row(db, product.id, now)
    if prev and prev.price_kobo == price_kobo:
        return None
    large = False
    if prev:
        threshold = get_int_setting(db, "large_price_change_pct")
        large = abs(price_kobo - prev.price_kobo) * 100 >= threshold * prev.price_kobo
    row = Price(
        product_id=product.id,
        price_kobo=price_kobo,
        prev_price_kobo=prev.price_kobo if prev else None,
        effective_from=now,
        set_by=user.id,
        reason=reason.strip()[:200],
        large_change=large,
    )
    db.add(row)
    if large and prev:
        db.add(
            Alert(
                kind="large_price_change",
                message=(
                    f"{user.full_name} changed {product.name} from {naira(prev.price_kobo)} "
                    f"to {naira(price_kobo)} per {product.base_unit}."
                ),
            )
        )
    return row


def set_cost(db: Session, product: Product, cost_kobo: int, user: User) -> Cost | None:
    if cost_kobo < 0:
        raise BusinessError("A cost cannot be negative.")
    prev = cost_row(db, product.id)
    if prev and prev.cost_kobo == cost_kobo:
        return None
    row = Cost(product_id=product.id, cost_kobo=cost_kobo, effective_from=clock.utcnow(), set_by=user.id)
    db.add(row)
    return row


def create_product(
    db: Session,
    name: str,
    family: str | None,
    category: str,
    sale_unit: str,
    base_unit: str | None = None,
    base_per_sale_unit: int = 1,
    allow_fraction: bool = True,
) -> Product:
    name = name.strip()
    if not name:
        raise BusinessError("Give the product a name.")
    if category not in CATEGORIES:
        raise BusinessError(f"Category must be one of: {', '.join(CATEGORIES)}.")
    if base_per_sale_unit < 1:
        raise BusinessError("Units per pack must be at least 1.")
    if db.scalar(select(Product).where(Product.name == name)):
        raise BusinessError(f"A product named {name} already exists.")
    product = Product(
        pricing_method="cost" if category == "livestock" else "weight",
        name=name,
        family=(family or name).strip(),
        category=category,
        sale_unit=sale_unit.strip() or "piece",
        base_unit=(base_unit or sale_unit).strip() or "piece",
        base_per_sale_unit=base_per_sale_unit,
        allow_fraction=allow_fraction,
    )
    db.add(product)
    db.flush()
    if category == "livestock":
        from . import farm

        farm.ensure_departments(db)
    return product


# What the farm sells today. Everything else is added from the Products screen.
SEED_PRODUCTS = [
    # name, family, category, sale unit, base unit, base per sale unit, allow fraction, price per base unit (kobo) or None
    ("Chicken - Dressed", "Chicken", "poultry", "kg", "kg", 1, True, None),
    ("Cow", "Cow", "livestock", "kg", "kg", 1, True, None),
    ("Goat", "Goat", "livestock", "kg", "kg", 1, True, None),
    ("Ram", "Ram", "livestock", "kg", "kg", 1, True, None),
    ("Pig", "Pig", "livestock", "kg", "kg", 1, True, None),
    ("Layer - Dressed", "Layer", "poultry", "kg", "kg", 1, True, None),
    ("Catfish", "Catfish", "fish", "kg", "kg", 1, True, None),
    ("Eggs - Min", "Eggs", "eggs", "crate", "egg", 30, False, 15000),  # N150 per egg
    ("Eggs - Max", "Eggs", "eggs", "crate", "egg", 30, False, 20000),  # N200 per egg
]


def seed_catalogue(db: Session, owner: User) -> None:
    for i, (name, family, cat, unit, base, per, frac, price) in enumerate(SEED_PRODUCTS):
        if db.scalar(select(Product).where(Product.name == name)):
            continue
        product = create_product(db, name, family, cat, unit, base, per, frac)
        product.sort_order = (i + 1) * 10
        if price:
            set_price(db, product, price, owner, "Starting price")
    from . import farm

    farm.ensure_departments(db)
