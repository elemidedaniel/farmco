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
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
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
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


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

