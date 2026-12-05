"""Printable receipts sized for an 80 mm thermal printer. Opened in a new tab and printed from the browser,
so any printer that Windows or macOS can print to works."""
from __future__ import annotations

from html import escape

from sqlalchemy.orm import Session

from . import clock
from .models import Order, Preorder
from .money import fmt_qty, naira
from .preorders import terms_text
from .pricing import get_setting

CSS = """
@page { size: 80mm auto; margin: 0 }
body { font: 13px/1.35 "Courier New", monospace; width: 72mm; margin: 0 auto; padding: 4mm 0; color: #000 }
h1 { font-size: 17px; text-align: center; margin: 0 }
.c { text-align: center } .r { text-align: right }
hr { border: 0; border-top: 1px dashed #000; margin: 6px 0 }
table { width: 100%; border-collapse: collapse } td { vertical-align: top; padding: 1px 0 }
.big { font-size: 15px; font-weight: bold } .small { font-size: 11px }
.btn { display: block; margin: 12px auto; padding: 8px 18px; font: 14px sans-serif }
@media print { .btn { display: none } }
"""


def _page(title: str, body: str, autoprint: bool) -> str:
    script = "<script>window.addEventListener('load',()=>setTimeout(()=>window.print(),250))</script>" if autoprint else ""
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(title)}</title>"
        f"<style>{CSS}</style></head><body>{body}"
        f"<button class='btn' onclick='window.print()'>Print</button>{script}</body></html>"
    )


def _head(db: Session) -> str:
    phone = get_setting(db, "business_phone")
    return f"<h1>{escape(get_setting(db, 'business_name'))}</h1>" + (f"<div class='c'>{escape(phone)}</div>" if phone else "")


def _when(dt) -> str:
    return clock.to_local(dt).strftime("%d %b %Y %H:%M")


def order_receipt(db: Session, o: Order, autoprint: bool = False) -> str:
    rows = "".join(
        f"<tr><td colspan='2'>{escape(i.product_name)}</td></tr>"
        f"<tr><td>{fmt_qty(i.quantity_milli)} {escape(i.sale_unit)} x {naira(i.unit_price_kobo)}"
        f"{' (-' + naira(i.discount_kobo) + ')' if i.discount_kobo else ''}</td><td class='r'>{naira(i.line_total_kobo)}</td></tr>"
        for i in o.items
    )
    pays = "".join(
        f"<tr><td>{'Deposit applied' if p.method == 'deposit' else escape(p.method.upper())}</td><td class='r'>{naira(p.amount_kobo)}</td></tr>"
        for p in o.payments
    )
    owing = o.total_kobo - sum(p.amount_kobo for p in o.payments) if o.status == "completed" else 0
    owe_row = f"<tr><td class='big'>STILL OWING</td><td class='r big'>{naira(owing)}</td></tr>" if owing > 0 else ""
    fee = f"<tr><td>Late pickup fee</td><td class='r'>{naira(o.late_fee_kobo)}</td></tr>" if o.late_fee_kobo else ""
    void = "<div class='c big'>*** VOID ***</div>" if o.status == "void" else ""
    cust = f"<div>Customer: {escape(o.customer.name)}</div>" if o.customer else ""
    body = (
        f"{_head(db)}<hr>{void}<div>Receipt {escape(o.number)}</div><div>{_when(o.created_at)}</div>"
        f"<div>Served by: {escape(o.cashier.full_name)}</div>{cust}<hr><table>{rows}</table><hr>"
        f"<table>{fee}<tr><td class='big'>TOTAL</td><td class='r big'>{naira(o.total_kobo)}</td></tr>{pays}{owe_row}</table>"
        f"<hr><div class='c small'>{escape(get_setting(db, 'receipt_footer'))}</div>"
    )
    return _page(f"Receipt {o.number}", body, autoprint)


def preorder_receipt(db: Session, pre: Preorder, autoprint: bool = False) -> str:
    rows = "".join(
        f"<tr><td>{escape(i.product_name)}</td><td class='r'>{fmt_qty(i.quantity_milli)} {escape(i.sale_unit)}</td></tr>"
        for i in pre.items
    )
    deps = "".join(
        f"<tr><td>Deposit ({escape(d.method)}) {_when(d.paid_at)}</td><td class='r'>{naira(d.amount_kobo)}</td></tr>"
        for d in pre.deposits
    )
    held = sum(d.amount_kobo for d in pre.deposits)
    body = (
        f"{_head(db)}<hr><div class='c big'>PRE-ORDER DEPOSIT</div><div>{escape(pre.number)}</div>"
        f"<div>{_when(pre.created_at)}</div><div>Customer: {escape(pre.customer.name)} {escape(pre.customer.phone)}</div>"
        f"<div class='big'>Pickup: {_when(pre.pickup_at)}</div><hr><table>{rows}</table><hr>"
        f"<table><tr><td>Estimated total</td><td class='r'>{naira(pre.estimated_total_kobo)}</td></tr>{deps}"
        f"<tr><td class='big'>Balance on pickup</td><td class='r big'>{naira(max(pre.estimated_total_kobo - held, 0))}</td></tr></table>"
        f"<hr><div class='small'><b>{escape(terms_text(db))}</b></div>"
        f"<hr><div class='c small'>{escape(get_setting(db, 'receipt_footer'))}</div>"
    )
    return _page(f"Pre-order {pre.number}", body, autoprint)
