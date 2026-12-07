"""Database schema.

Designed so later phases ADD tables (expenses, batches, stock_movements, events, animal tags...)
instead of changing these. Rules that keep it that way:
  * money is integer kobo; quantities are integer thousandths of the sale unit
  * every sale line snapshots the product name, price and cost at the time of sale
  * rows are never deleted; orders are voided through order_changes
  * every record has a system-set UTC timestamp, and the main ones carry a `uuid` for future sync
"""
from __future__ import annotations

import uuid as _uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from . import clock


class Base(DeclarativeBase):
    pass


def _uuid4() -> str:
    return str(_uuid.uuid4())


def _now() -> datetime:
    return clock.utcnow()


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    full_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(10))  # cashier | manager | owner
    pin_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change: Mapped[bool] = mapped_column(Boolean, default=False)      # a temporary PIN: the person must choose their own at first sign-in
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class SecurityEvent(Base):
    """Sign-ins, failed attempts, new accounts and PIN changes. Also what the lock-out after wrong attempts counts."""

    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    username: Mapped[str] = mapped_column(String(40), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    detail: Mapped[str] = mapped_column(String(200), default="")


class LoginSession(Base):
    __tablename__ = "login_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Product(Base):
    """One sellable item. Variants are separate products sharing a `family`
    (Chicken - Live, Chicken - Dressed), so reports can roll them up later."""

    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    family: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(20))
    sale_unit: Mapped[str] = mapped_column(String(20))   # kg, crate, piece ...
    base_unit: Mapped[str] = mapped_column(String(20))   # kg, egg, piece ...
    base_per_sale_unit: Mapped[int] = mapped_column(Integer, default=1)  # eggs per crate = 30
    allow_fraction: Mapped[bool] = mapped_column(Boolean, default=True)  # 2.5 kg yes, 2.5 crates no
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    track_stock: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    low_stock_milli: Mapped[int | None] = mapped_column(Integer, nullable=True)   # alert below this many BASE units (x1000)
    shelf_life_days: Mapped[int | None] = mapped_column(Integer, nullable=True)   # eggs: alert on lots older than this
    auto_cost: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")   # cost follows batch costs automatically
    pricing_method: Mapped[str] = mapped_column(String(6), default="weight", server_default="weight")   # livestock only: "weight" (price per kg) or "cost" (what it cost + profit %)
    markup_bp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")                       # profit added on top of cost, in basis points (1500 = 15%)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Price(Base):
    """Price history. The current price is the newest row with effective_from <= now.
    Prices are per BASE unit (per egg, per kg)."""

    __tablename__ = "prices"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    price_kobo: Mapped[int] = mapped_column(Integer)
    prev_price_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime, default=_now)
    set_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(String(200), default="")
    large_change: Mapped[bool] = mapped_column(Boolean, default=False)
    product: Mapped[Product] = relationship()
    __table_args__ = (Index("ix_prices_product_effective", "product_id", "effective_from"),)


class Cost(Base):
    """What a base unit costs the farm. Only the manager and the owner can see or set it."""

    __tablename__ = "costs"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    cost_kobo: Mapped[int] = mapped_column(Integer)
    effective_from: Mapped[datetime] = mapped_column(DateTime, default=_now)
    set_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (Index("ix_costs_product_effective", "product_id", "effective_from"),)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(30), default="")
    segment: Mapped[str] = mapped_column(String(20), default="walk-in")
    credit_limit_kobo: Mapped[int] = mapped_column(Integer, default=0)   # 0 = no credit; the most this customer may owe at once
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Shift(Base):
    __tablename__ = "shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    opening_cash_kobo: Mapped[int] = mapped_column(Integer, default=0)
    expected_cash_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    counted_cash_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    variance_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    cashier: Mapped[User] = relationship()


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)  # also stops double submits
    number: Mapped[str] = mapped_column(String(30), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("shifts.id"), nullable=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    channel: Mapped[str] = mapped_column(String(12), default="counter")  # counter | preorder
    preorder_id: Mapped[int | None] = mapped_column(ForeignKey("preorders.id"), nullable=True)
    standing_order_id: Mapped[int | None] = mapped_column(ForeignKey("standing_orders.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="completed", index=True)  # completed | void
    subtotal_kobo: Mapped[int] = mapped_column(Integer)
    late_fee_kobo: Mapped[int] = mapped_column(Integer, default=0)
    total_kobo: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(300), default="")
    items: Mapped[list[OrderItem]] = relationship(back_populates="order", cascade="all, delete-orphan")
    payments: Mapped[list[Payment]] = relationship(back_populates="order", cascade="all, delete-orphan")
    cashier: Mapped[User] = relationship()
    customer: Mapped[Customer | None] = relationship()


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    product_name: Mapped[str] = mapped_column(String(80))       # snapshot
    family: Mapped[str] = mapped_column(String(60))             # snapshot
    sale_unit: Mapped[str] = mapped_column(String(20))          # snapshot
    quantity_milli: Mapped[int] = mapped_column(Integer)
    unit_price_kobo: Mapped[int] = mapped_column(Integer)       # per SALE unit, at the time of sale
    unit_cost_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)  # per SALE unit, if known then
    discount_kobo: Mapped[int] = mapped_column(Integer, default=0)
    line_total_kobo: Mapped[int] = mapped_column(Integer)
    animal_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"), nullable=True)  # a tagged cow or goat
    order: Mapped[Order] = relationship(back_populates="items")


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    method: Mapped[str] = mapped_column(String(10))  # cash | transfer | pos | deposit
    amount_kobo: Mapped[int] = mapped_column(Integer)
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    reference: Mapped[str] = mapped_column(String(80), default="")
    deposit_id: Mapped[int | None] = mapped_column(ForeignKey("deposits.id"), nullable=True)
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("shifts.id"), nullable=True)   # the till that took the money (later payments differ from the sale's shift)
    order: Mapped[Order] = relationship(back_populates="payments")


class OrderChange(Base):
    """Audit trail. Orders are never edited or deleted silently."""

    __tablename__ = "order_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="void")
    changed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(String(300))
    before: Mapped[str] = mapped_column(Text, default="")
    after: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Preorder(Base):
    __tablename__ = "preorders"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    pickup_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | collected. There is no "cancelled".
    estimated_total_kobo: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(300), default="")
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", use_alter=True, name="fk_preorders_order_id"), nullable=True
    )
    collected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    items: Mapped[list[PreorderItem]] = relationship(back_populates="preorder", cascade="all, delete-orphan")
    deposits: Mapped[list[Deposit]] = relationship(back_populates="preorder")
    charges: Mapped[list[PreorderCharge]] = relationship(back_populates="preorder")
    customer: Mapped[Customer] = relationship()
    cashier: Mapped[User] = relationship()
    __table_args__ = (Index("ix_preorders_status_pickup", "status", "pickup_at"),)


class PreorderItem(Base):
    __tablename__ = "preorder_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    preorder_id: Mapped[int] = mapped_column(ForeignKey("preorders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str] = mapped_column(String(80))
    sale_unit: Mapped[str] = mapped_column(String(20))
    quantity_milli: Mapped[int] = mapped_column(Integer)
    agreed_unit_price_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = price on the day
    estimated_line_kobo: Mapped[int] = mapped_column(Integer)
    preorder: Mapped[Preorder] = relationship(back_populates="items")


class Deposit(Base):
    """Money held for a pre-order. It is not revenue until the order is collected."""

    __tablename__ = "deposits"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    preorder_id: Mapped[int] = mapped_column(ForeignKey("preorders.id"), index=True)
    amount_kobo: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(10))
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    shift_id: Mapped[int | None] = mapped_column(ForeignKey("shifts.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="held")  # held | applied
    reference: Mapped[str] = mapped_column(String(80), default="")
    preorder: Mapped[Preorder] = relationship(back_populates="deposits")


class PreorderCharge(Base):
    """The late-pickup fee actually charged (or waived) when a pre-order is collected."""

    __tablename__ = "preorder_charges"
    id: Mapped[int] = mapped_column(primary_key=True)
    preorder_id: Mapped[int] = mapped_column(ForeignKey("preorders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # late_fee | waived
    days: Mapped[int] = mapped_column(Integer)
    rate_bp: Mapped[int] = mapped_column(Integer)
    base_kobo: Mapped[int] = mapped_column(Integer)
    amount_kobo: Mapped[int] = mapped_column(Integer)  # what was owed by the rule
    waived_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    preorder: Mapped[Preorder] = relationship(back_populates="charges")


class Alert(Base):
    """Things the owner should see: big price changes now, anomalies and low stock in later phases."""

    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)



# ====================================================================== Phase 2
class Batch(Base):
    """A flock, a pond, a laying house, a group of animals: the unit that costs are collected against."""

    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    family: Mapped[str] = mapped_column(String(60))          # matches products.family: Chicken, Eggs, Catfish ...
    started_on: Mapped[date] = mapped_column(Date)
    start_count: Mapped[int] = mapped_column(Integer, default=0)   # birds, fingerlings or animals at the start
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed
    closed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # Phase 3: a batch belongs to a department and has its own serial number (BRL-0001, LYR-0001, FSH-0001)
    kind: Mapped[str] = mapped_column(String(8), default="other", server_default="other")        # broiler | layer | fish | other
    serial: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), nullable=True)
    expected_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")          # broilers: about 42-49 days
    laying_months: Mapped[int] = mapped_column(Integer, default=18, server_default="18")         # layers: how long the hens are expected to lay
    output_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    closed_count: Mapped[int | None] = mapped_column(Integer, nullable=True)                      # birds packed / sold off
    closed_weight_milli: Mapped[int | None] = mapped_column(Integer, nullable=True)               # their total weight, kg x 1000
    for_sale: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")           # layers: the owner or manager has put the flock up for sale as meat


class Department(Base):
    """One part of the farm: Cows, Goats, Rams, Pigs (individual animals), Broilers, Layers, Fish (batches).
    Costs and profit are reported per department."""

    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    type: Mapped[str] = mapped_column(String(10))                                   # animals | broilers | layers | fish
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True, unique=True)   # animals: the kind sold live
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BatchDeath(Base):
    __tablename__ = "batch_deaths"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    day: Mapped[date] = mapped_column(Date)
    count: Mapped[int] = mapped_column(Integer)
    cause: Mapped[str] = mapped_column(String(120), default="")
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    layer_daily_id: Mapped[int | None] = mapped_column(ForeignKey("layer_daily.id"), nullable=True)


class LayerDaily(Base):
    """One day's record for a layer batch: eggs by size, broken eggs, hens that died."""
    __tablename__ = "layer_daily"
    __table_args__ = (UniqueConstraint("batch_id", "day", name="uq_layer_daily_batch_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    day: Mapped[date] = mapped_column(Date)
    eggs_min: Mapped[int] = mapped_column(Integer, default=0)
    eggs_max: Mapped[int] = mapped_column(Integer, default=0)
    broken: Mapped[int] = mapped_column(Integer, default=0)
    deaths: Mapped[int] = mapped_column(Integer, default=0)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Animal(Base):
    """One tagged cow or goat, so profit can be worked out per animal."""

    __tablename__ = "animals"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    tag: Mapped[str] = mapped_column(String(40), unique=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True)
    acquired_on: Mapped[date] = mapped_column(Date)
    purchase_cost_kobo: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="alive")  # alive | sold | died
    sex: Mapped[str] = mapped_column(String(6), default="male", server_default="male")          # male | female
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)                                # date of birth, or an estimate
    dob_estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    breed: Mapped[str] = mapped_column(String(60), default="", server_default="")
    source: Mapped[str] = mapped_column(String(6), default="bought", server_default="bought")   # bought | born
    mother_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"), nullable=True)
    start_value_kobo: Mapped[int] = mapped_column(Integer, default=0, server_default="0")        # bought: price paid. born: birth weight x price per kg
    for_sale: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")            # males start for sale, females must be put up by a manager
    died_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    product: Mapped[Product] = relationship()


class AnimalWeight(Base):
    __tablename__ = "animal_weights"
    id: Mapped[int] = mapped_column(primary_key=True)
    animal_id: Mapped[int] = mapped_column(ForeignKey("animals.id"), index=True)
    weighed_on: Mapped[date] = mapped_column(Date)
    weight_milli: Mapped[int] = mapped_column(Integer)   # kg x 1000
    note: Mapped[str] = mapped_column(String(200), default="")
    weighed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class AnimalHealth(Base):
    """One medical entry on an animal's profile. Never deleted: a wrong entry is corrected, and the old one is kept."""

    __tablename__ = "animal_health"
    id: Mapped[int] = mapped_column(primary_key=True)
    animal_id: Mapped[int] = mapped_column(ForeignKey("animals.id"), index=True)
    recorded_on: Mapped[date] = mapped_column(Date)
    problem: Mapped[str] = mapped_column(String(200))
    treatment: Mapped[str] = mapped_column(String(300), default="")
    cost_kobo: Mapped[int] = mapped_column(Integer, default=0)
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"), nullable=True)
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    corrects_id: Mapped[int | None] = mapped_column(ForeignKey("animal_health.id"), nullable=True)
    superseded_by: Mapped[int | None] = mapped_column(ForeignKey("animal_health.id"), nullable=True)
    correction_reason: Mapped[str] = mapped_column(String(300), default="")


class AnimalSaleFlag(Base):
    """Who put an animal up for sale, or held it back, and why."""

    __tablename__ = "animal_sale_flags"
    id: Mapped[int] = mapped_column(primary_key=True)
    animal_id: Mapped[int] = mapped_column(ForeignKey("animals.id"), index=True)
    for_sale: Mapped[bool] = mapped_column(Boolean)
    changed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BatchSample(Base):
    """A sample weighing of fish (or birds) in a batch: average weight of a handful, to follow growth."""

    __tablename__ = "batch_samples"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    sampled_on: Mapped[date] = mapped_column(Date)
    sample_size: Mapped[int] = mapped_column(Integer)
    avg_weight_milli: Mapped[int] = mapped_column(Integer)
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))


class Expense(Base):
    """Money the farm spent. Never deleted: a wrong entry is voided with a reason."""

    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    spent_on: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(20))
    amount_kobo: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(200), default="")
    supplier: Mapped[str] = mapped_column(String(80), default="")
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True, index=True)
    animal_id: Mapped[int | None] = mapped_column(ForeignKey("animals.id"), nullable=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), nullable=True)   # a cost of one department (feed for the goats). None + no batch + no animal = general farm cost
    quantity_milli: Mapped[int | None] = mapped_column(Integer, nullable=True)                         # feed in kg x 1000, to work out feed conversion
    covers_days: Mapped[int | None] = mapped_column(Integer, nullable=True)                            # a lump purchase counted over this many days (feed for 60 days, a pen for 5 years)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), nullable=True, index=True)
    on_credit: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")   # bought without paying in full: tracked in payables
    pool: Mapped[str | None] = mapped_column(String(12), nullable=True)   # "herd:<product id>": shared upkeep of one kind of animal ("livestock" = older entries shared by every kind)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    voided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(300), default="")


class Conversion(Base):
    """Dressing live birds: live kg go in, dressed kg come out. The difference is the weight lost."""

    __tablename__ = "conversions"
    id: Mapped[int] = mapped_column(primary_key=True)
    from_product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    to_product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    from_qty_milli: Mapped[int] = mapped_column(Integer)   # base units x 1000
    to_qty_milli: Mapped[int] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))


class StockMovement(Base):
    """Every change to stock. On hand = the sum of these rows, in BASE units (eggs, kg) x 1000.
    kinds: produced, sold, void_return, loss_died, loss_broken, loss_spoiled, gift, home_use,
           convert_out, convert_in, count_adjust"""

    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)
    quantity_milli: Mapped[int] = mapped_column(Integer)           # signed
    head_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # birds or animals, for deaths
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    lot_date: Mapped[date | None] = mapped_column(Date, nullable=True)      # collection date, for freshness
    order_item_id: Mapped[int | None] = mapped_column(ForeignKey("order_items.id"), nullable=True, index=True)
    conversion_id: Mapped[int | None] = mapped_column(ForeignKey("conversions.id"), nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    layer_daily_id: Mapped[int | None] = mapped_column(ForeignKey("layer_daily.id"), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Event(Base):
    """Festivals, promotions and closures, so a busy or quiet month can be explained."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20), default="festival")  # festival | promotion | closure | other
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class StandingOrder(Base):
    """A repeat order, for example '10 crates every Friday' for a restaurant. It loads into the order screen in one tap."""

    __tablename__ = "standing_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid4)
    name: Mapped[str] = mapped_column(String(80))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    weekday: Mapped[int] = mapped_column(Integer)   # 0 = Monday ... 6 = Sunday
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    customer: Mapped[Customer] = relationship()
    items: Mapped[list[StandingOrderItem]] = relationship(back_populates="standing_order", cascade="all, delete-orphan")


class StandingOrderItem(Base):
    __tablename__ = "standing_order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    standing_order_id: Mapped[int] = mapped_column(ForeignKey("standing_orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity_milli: Mapped[int] = mapped_column(Integer)
    standing_order: Mapped[StandingOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()


class DeletedRecord(Base):
    """What was deleted, by whom and why. An animal or batch profile is removed from every list and report, but this record is kept."""

    __tablename__ = "deleted_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))                # animal | batch
    serial: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(120), default="")
    snapshot: Mapped[str] = mapped_column(Text, default="{}")    # the profile as it was, as JSON
    reason: Mapped[str] = mapped_column(String(300), default="")
    deleted_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    deleted_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Recurring(Base):
    """A cost that repeats (wages, diesel, rent). FarmCo adds the expense itself on each due date."""

    __tablename__ = "recurring_expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(20))
    amount_kobo: Mapped[int] = mapped_column(Integer)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), nullable=True)   # none = general farm cost
    supplier: Mapped[str] = mapped_column(String(80), default="")
    frequency: Mapped[str] = mapped_column(String(8))          # weekly | monthly
    next_due: Mapped[date] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TodoDone(Base):
    """A reminder someone ticked off (a vaccination given, say)."""

    __tablename__ = "todo_done"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)
    done_on: Mapped[date] = mapped_column(Date)
    done_by: Mapped[int] = mapped_column(ForeignKey("users.id"))


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    note: Mapped[str] = mapped_column(String(200), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class SupplierPayment(Base):
    """Money paid to a supplier against one purchase."""

    __tablename__ = "supplier_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"), index=True)
    amount_kobo: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(10), default="cash")
    paid_on: Mapped[date] = mapped_column(Date)
    reference: Mapped[str] = mapped_column(String(80), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AdvisorNote(Base):
    """A briefing or an answer the business advisor wrote, kept so the owner can read it again."""

    __tablename__ = "advisor_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    kind: Mapped[str] = mapped_column(String(10))          # brief | question
    question: Mapped[str] = mapped_column(String(500), default="")
    answer: Mapped[str] = mapped_column(Text)
    period: Mapped[str] = mapped_column(String(30), default="")
    model: Mapped[str] = mapped_column(String(60), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))


class AdvisorChat(Base):
    __tablename__ = "advisor_chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class AdvisorMessage(Base):
    __tablename__ = "advisor_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("advisor_chats.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))            # user | assistant
    content: Mapped[str] = mapped_column(Text)
    sources: Mapped[str] = mapped_column(Text, default="[]")     # what the answer was built from
    warnings: Mapped[str] = mapped_column(Text, default="[]")    # figures that could not be matched to the records
    followups: Mapped[str] = mapped_column(Text, default="[]")   # questions suggested for next
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
