"""Money and quantity rules.

* Money is an integer number of kobo (1 naira = 100 kobo). No floats, so totals never drift.
* Quantities are integer thousandths of the sale unit ("milli"): 2.5 kg = 2500, 3 crates = 3000.
* Prices are stored per BASE unit (per egg, per kg). A product's sale unit may be a pack of
  base units (a crate = 30 eggs), so the price of one sale unit = price * base_per_sale_unit.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .errors import BusinessError


def to_milli(quantity) -> int:
    try:
        q = Decimal(str(quantity))
    except (InvalidOperation, ValueError):
        raise BusinessError("Enter a valid quantity.")
    if q <= 0:
        raise BusinessError("Quantity must be more than zero.")
    milli = q * 1000
    if milli != milli.to_integral_value():
        raise BusinessError("Use at most 3 decimal places for a quantity.")
    return int(milli)


def milli_to_float(milli: int) -> float:
    return milli / 1000


def line_total(unit_price_kobo: int, qty_milli: int, discount_kobo: int = 0) -> int:
    """Price of one sale unit x quantity, rounded half up to the kobo, minus any discount."""
    gross = (unit_price_kobo * qty_milli + 500) // 1000
    if discount_kobo < 0 or discount_kobo > gross:
        raise BusinessError("A discount cannot be negative or more than the line price.")
    return gross - discount_kobo


def cost_total(unit_cost_kobo: int | None, qty_milli: int) -> int | None:
    if unit_cost_kobo is None:
        return None
    return (unit_cost_kobo * qty_milli + 500) // 1000


def naira(kobo: int) -> str:
    whole, rem = divmod(abs(kobo), 100)
    text = f"₦{whole:,}" + (f".{rem:02d}" if rem else "")
    return f"-{text}" if kobo < 0 else text


def fmt_qty(milli: int) -> str:
    text = f"{milli / 1000:.3f}".rstrip("0").rstrip(".")
    return text or "0"
