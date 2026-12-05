"""Where did each batch's meat and eggs go? Sales and losses are matched to the oldest stock first (first in, first out).

For every batch this gives: how much was made, sold, lost or used at home, still in stock, the money received, and the
profit once the batch's real cost is counted. A batch whose stock is all gone and whose cost is known is "sold out".
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import OrderItem, Product, StockMovement

LOSS_KINDS = {"loss_died", "loss_broken", "loss_spoiled", "count_adjust"}
OWN_USE_KINDS = {"gift", "home_use"}


def trace(db: Session) -> dict[int, dict[int, dict]]:
    """{batch_id: {product_id: {made, sold, lost, own, revenue_kobo}}} in base units x 1000 (milli)."""
    products = {pid for (pid,) in db.execute(select(StockMovement.product_id).where(StockMovement.batch_id.is_not(None)).distinct())}
    out: dict[int, dict[int, dict]] = defaultdict(dict)
    for pid in products:
        rows = db.execute(select(StockMovement).where(StockMovement.product_id == pid).order_by(StockMovement.occurred_at, StockMovement.id)).scalars().all()
        made: dict[tuple, int] = defaultdict(int)
        for r in rows:
            if r.batch_id and r.kind in ("produced", "count_adjust"):
                made[(r.lot_date, r.batch_id)] += r.quantity_milli
        lots = [[d, b, q] for (d, b), q in sorted(made.items(), key=lambda kv: (kv[0][0] is None, kv[0][0], kv[0][1])) if q > 0]
        for _, b, q in lots:
            out[b].setdefault(pid, {"made": 0, "sold": 0, "lost": 0, "own": 0, "revenue_kobo": 0})
        for _, b, q in lots:
            out[b][pid]["made"] += q
        # what went out: sales (net of voids), losses, gifts and home use
        sold_by_item: dict[int, dict] = {}
        flows = []
        for r in rows:
            if r.kind == "sold" and r.order_item_id:
                it = sold_by_item.setdefault(r.order_item_id, {"qty": 0, "net": 0, "at": r.occurred_at, "id": r.id})
                it["qty"] += -r.quantity_milli
                it["net"] += -r.quantity_milli
            elif r.kind == "void_return" and r.order_item_id and r.order_item_id in sold_by_item:
                sold_by_item[r.order_item_id]["net"] -= r.quantity_milli
            elif r.kind in OWN_USE_KINDS and r.quantity_milli < 0:
                flows.append((r.occurred_at, r.id, "own", -r.quantity_milli, 0))
            elif r.kind in LOSS_KINDS and r.quantity_milli < 0 and not r.batch_id:
                flows.append((r.occurred_at, r.id, "lost", -r.quantity_milli, 0))
            elif r.kind in ("loss_died", "loss_broken", "loss_spoiled") and r.quantity_milli < 0:
                flows.append((r.occurred_at, r.id, "lost", -r.quantity_milli, 0))
        if sold_by_item:
            totals = {i: (t, q) for i, t, q in db.execute(select(OrderItem.id, OrderItem.line_total_kobo, OrderItem.quantity_milli).where(OrderItem.id.in_(list(sold_by_item))))}
            for item_id, it in sold_by_item.items():
                if it["net"] <= 0 or it["qty"] <= 0 or item_id not in totals:
                    continue
                revenue = totals[item_id][0] * it["net"] // it["qty"]
                flows.append((it["at"], it["id"], "sold", it["net"], revenue))
        flows.sort(key=lambda f: (f[0], f[1]))
        i = 0
        for _, _, kind, qty, revenue in flows:
            left, rev_left = qty, revenue
            while left > 0 and i < len(lots):
                lot = lots[i]
                take = min(lot[2], left)
                part = revenue * take // qty if qty else 0
                rec = out[lot[1]][pid]
                rec[kind if kind != "sold" else "sold"] += take
                if kind == "sold":
                    rec["revenue_kobo"] += part
                    rev_left -= part
                lot[2] -= take
                left -= take
                if lot[2] <= 0:
                    i += 1
            # anything beyond all the lots (sold before it was recorded) belongs to no batch
    return {b: v for b, v in out.items()}


def product_names(db: Session) -> dict[int, str]:
    return {p.id: p.name for p in db.scalars(select(Product))}
