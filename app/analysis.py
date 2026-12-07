"""Phase 2 analysis. Every number comes from the immutable order, expense and stock rows."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, pricing
from .models import Batch, Conversion, Customer, Department, Event, Expense, Order, OrderItem, Preorder, PreorderCharge, Price, Product
from .preorders import late_info
from .reports import _pct, _span


def _sales(db: Session, product_id: int, d1: date, d2: date) -> tuple[float, int]:
    """Sale units and revenue for one product over local days d1..d2 inclusive."""
    if d2 < d1:
        return 0.0, 0
    start, end = clock.range_bounds_utc(d1, d2)
    qty, rev = db.execute(
        select(func.coalesce(func.sum(OrderItem.quantity_milli), 0), func.coalesce(func.sum(OrderItem.line_total_kobo), 0))
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.product_id == product_id, Order.status == "completed", Order.created_at >= start, Order.created_at < end)
    ).one()
    return qty / 1000, rev


def events_between(db: Session, d1: date, d2: date) -> list[dict]:
    q = select(Event).where(Event.start_date <= d2, Event.end_date >= d1).order_by(Event.start_date)
    return [{"id": e.id, "name": e.name, "kind": e.kind, "start_date": e.start_date.isoformat(), "end_date": e.end_date.isoformat(), "note": e.note} for e in db.scalars(q)]


def price_impact(db: Session, window_days: int = 14, limit: int = 20) -> list[dict]:
    """Did sales change after a price change? Compares average daily sales in the window before and after.
    The day of the change is left out, because it mixes old and new prices."""
    today = clock.local_today()
    changes = list(db.scalars(select(Price).where(Price.prev_price_kobo.is_not(None)).order_by(Price.effective_from.desc(), Price.id.desc()).limit(limit)))
    out = []
    for ch in changes:
        day = clock.to_local(ch.effective_from).date()
        nxt = db.scalar(select(func.min(Price.effective_from)).where(Price.product_id == ch.product_id, Price.effective_from > ch.effective_from))
        after_end = min(day + timedelta(days=window_days), (clock.to_local(nxt).date() - timedelta(days=1)) if nxt else today)
        after_days = max((after_end - day).days, 0)  # days day+1 .. after_end
        before_days = window_days
        b_qty, b_rev = _sales(db, ch.product_id, day - timedelta(days=window_days), day - timedelta(days=1))
        a_qty, a_rev = _sales(db, ch.product_id, day + timedelta(days=1), after_end)
        b_daily = b_qty / before_days
        a_daily = a_qty / after_days if after_days else None
        change_pct = round((ch.price_kobo - ch.prev_price_kobo) * 100 / ch.prev_price_kobo, 1)
        qty_change = round((a_daily / b_daily - 1) * 100, 1) if a_daily is not None and b_daily > 0 else None
        if after_days < 7:
            verdict = "Too early to tell. Wait for at least 7 days of sales after the change."
        elif b_daily == 0:
            verdict = "No sales before the change to compare with."
        elif qty_change is not None and qty_change <= -15 and change_pct > 0:
            verdict = "Sales fell clearly after the price rise. Check whether the higher price is losing customers."
        elif qty_change is not None and qty_change >= -5 and change_pct > 0:
            verdict = "Sales held up after the price rise."
        elif qty_change is not None and qty_change >= 15 and change_pct < 0:
            verdict = "Sales grew after the price cut."
        else:
            verdict = "No clear effect."
        product = db.get(Product, ch.product_id)
        out.append({
            "product": product.name, "sale_unit": product.sale_unit, "changed_on": day.isoformat(),
            "old_price_kobo": ch.prev_price_kobo, "new_price_kobo": ch.price_kobo, "price_change_pct": change_pct,
            "before_days": before_days, "after_days": after_days, "before_daily_qty": round(b_daily, 2), "after_daily_qty": round(a_daily, 2) if a_daily is not None else None,
            "qty_change_pct": qty_change, "before_daily_revenue_kobo": round(b_rev / before_days), "after_daily_revenue_kobo": round(a_rev / after_days) if after_days else None,
            "events_in_window": [e["name"] for e in events_between(db, day - timedelta(days=window_days), after_end)], "verdict": verdict,
        })
    return out


def yield_report(db: Session, d1: date, d2: date) -> dict:
    start, end = _span(d1, d2)
    pairs: dict[tuple[int, int], dict] = {}
    for c in db.scalars(select(Conversion).where(Conversion.occurred_at >= start, Conversion.occurred_at < end)):
        p = pairs.setdefault((c.from_product_id, c.to_product_id), {"runs": 0, "from": 0, "to": 0})
        p["runs"] += 1
        p["from"] += c.from_qty_milli
        p["to"] += c.to_qty_milli
    rows = []
    for (f, t), p in pairs.items():
        src, dst = db.get(Product, f), db.get(Product, t)
        yield_pct = round(p["to"] * 100 / p["from"], 1) if p["from"] else None
        src_price, dst_price = pricing.price_row(db, f), pricing.price_row(db, t)
        breakeven = round(src_price.price_kobo * p["from"] / p["to"]) if src_price and p["to"] else None
        rows.append({
            "from": src.name, "to": dst.name, "base_unit": src.base_unit, "runs": p["runs"], "from_qty": p["from"] / 1000, "to_qty": p["to"] / 1000,
            "lost_qty": (p["from"] - p["to"]) / 1000, "yield_pct": yield_pct,
            "live_price_per_unit_kobo": src_price.price_kobo if src_price else None, "dressed_price_per_unit_kobo": dst_price.price_kobo if dst_price else None,
            "breakeven_dressed_price_kobo": breakeven,
            "covers_weight_loss": (dst_price.price_kobo >= breakeven) if dst_price and breakeven else None,
        })
    return {"from": d1.isoformat(), "to": d2.isoformat(), "rows": rows}


def variant_mix(db: Session, d1: date, d2: date) -> list[dict]:
    """For every product family with more than one variant (Eggs Min/Max, Chicken live/dressed): who sells how much."""
    start, end = _span(d1, d2)
    fam_products: dict[str, list[Product]] = defaultdict(list)
    for p in db.scalars(select(Product).where(Product.active.is_(True)).order_by(Product.sort_order)):
        fam_products[p.family].append(p)
    out = []
    for family, prods in fam_products.items():
        if len(prods) < 2:
            continue
        monthly: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
        totals = {p.id: {"qty": 0.0, "revenue": 0} for p in prods}
        rows = db.execute(
            select(OrderItem.product_id, OrderItem.quantity_milli, OrderItem.line_total_kobo, Order.created_at)
            .join(Order, Order.id == OrderItem.order_id)
            .where(OrderItem.product_id.in_([p.id for p in prods]), Order.status == "completed", Order.created_at >= start, Order.created_at < end)
        )
        for pid, qty, rev, created in rows:
            monthly[f"{clock.to_local(created):%Y-%m}"][pid] += qty / 1000
            totals[pid]["qty"] += qty / 1000
            totals[pid]["revenue"] += rev
        total_rev = sum(t["revenue"] for t in totals.values())
        if not total_rev:
            continue
        variants = []
        for p in prods:
            price = pricing.sale_unit_price(db, p)
            variants.append({"product": p.name, "sale_unit": p.sale_unit, "qty": round(totals[p.id]["qty"], 3), "revenue_kobo": totals[p.id]["revenue"],
                             "share_pct": _pct(totals[p.id]["revenue"], total_rev), "price_per_sale_unit_kobo": price})
        months = [{"month": m, "by_product": {db.get(Product, pid).name: round(q, 3) for pid, q in per.items()}} for m, per in sorted(monthly.items())]
        out.append({"family": family, "variants": variants, "monthly": months, "total_revenue_kobo": total_rev})
    return out


def preorder_outcomes(db: Session, d1: date, d2: date) -> dict:
    start, end = _span(d1, d2)
    now = clock.utcnow()
    counts = {"collected_on_time": 0, "collected_late": 0, "waiting": 0, "overdue": 0}
    overdue_deposits = 0
    total = 0
    for pre in db.scalars(select(Preorder).where(Preorder.created_at >= start, Preorder.created_at < end)):
        total += 1
        hold_until = late_info(db, pre, now)["hold_until"]
        if pre.status == "collected":
            counts["collected_on_time" if pre.collected_at <= hold_until else "collected_late"] += 1
        elif now <= hold_until:
            counts["waiting"] += 1
        else:
            counts["overdue"] += 1
            overdue_deposits += sum(d.amount_kobo for d in pre.deposits if d.status == "held")
    due = counts["collected_on_time"] + counts["collected_late"] + counts["overdue"]
    fees = db.execute(
        select(PreorderCharge.kind, func.coalesce(func.sum(PreorderCharge.amount_kobo), 0))
        .where(PreorderCharge.created_at >= start, PreorderCharge.created_at < end).group_by(PreorderCharge.kind)
    ).all()
    fee_map = dict(fees)
    return {"from": d1.isoformat(), "to": d2.isoformat(), "total": total, **counts, "pickup_rate_pct": _pct(counts["collected_on_time"] + counts["collected_late"], due),
            "on_time_rate_pct": _pct(counts["collected_on_time"], due), "late_fees_charged_kobo": fee_map.get("late_fee", 0),
            "late_fees_waived_kobo": fee_map.get("waived", 0), "deposits_held_on_overdue_kobo": overdue_deposits}


def segments(db: Session, d1: date, d2: date) -> list[dict]:
    start, end = _span(d1, d2)
    rows = db.execute(
        select(func.coalesce(Customer.segment, "walk-in"), func.count(Order.id), func.coalesce(func.sum(Order.subtotal_kobo), 0))
        .select_from(Order).outerjoin(Customer, Customer.id == Order.customer_id)
        .where(Order.status == "completed", Order.created_at >= start, Order.created_at < end)
        .group_by(func.coalesce(Customer.segment, "walk-in"))
    ).all()
    total = sum(r[2] for r in rows)
    return sorted(
        [{"segment": seg, "orders": n, "revenue_kobo": rev, "avg_order_kobo": round(rev / n) if n else 0, "share_pct": _pct(rev, total)} for seg, n, rev in rows],
        key=lambda r: r["revenue_kobo"], reverse=True,
    )


def pnl(db: Session, d1: date, d2: date) -> dict:
    """Two honest views of profit. Margin view: sales minus the cost saved on each sale. Cash view: income minus what was actually spent."""
    from .reports import overview

    start, end = _span(d1, d2)
    ov = overview(db, d1, d2)
    from . import deptpnl, herd as herd_svc

    by_cat: dict[str, int] = {}
    merged: dict[str, int] = {}
    depts = {d.id: d.name for d in db.scalars(select(Department))}
    batches = {b.id: b.name for b in db.scalars(select(Batch))}
    for e, part in deptpnl.recognised_expenses(db, d1, d2):
        by_cat[e.category] = by_cat.get(e.category, 0) + part
        label = batches.get(e.batch_id) or (f"{depts[e.department_id]} (department)" if e.department_id else "One animal's costs" if e.animal_id else "General farm costs")
        merged[label] = merged.get(label, 0) + part
    spent = sum(by_cat.values())
    herd = herd_svc.Herd(db)
    unalloc = deptpnl.period_unallocated(herd, d1, d2)
    by_batch = [{"batch": k, "amount_kobo": v} for k, v in merged.items()]
    cancel_fees = db.scalar(select(func.coalesce(func.sum(PreorderCharge.amount_kobo), 0)).where(PreorderCharge.kind == "cancel_fee", PreorderCharge.created_at >= start, PreorderCharge.created_at < end)) or 0
    income = ov["revenue_kobo"] + ov["late_fees_kobo"] + cancel_fees
    from . import credit

    owed = credit.ageing(db)
    from . import suppliers as sup_svc

    payable = sup_svc.payables(db)
    return {"owed_to_suppliers_kobo": payable["total_kobo"], "overdue_to_suppliers_kobo": payable["overdue_kobo"], "cancel_fees_kobo": cancel_fees, "owed_by_customers_kobo": owed["total_kobo"], "overdue_by_customers_kobo": owed["overdue_kobo"], **_pnl_body(d1, d2, ov, income, spent, by_cat, by_batch, unalloc, herd)}


def _pnl_body(d1, d2, ov, income, spent, by_cat, by_batch, unalloc, herd) -> dict:
    return {
        "from": d1.isoformat(), "to": d2.isoformat(), "sales_kobo": ov["revenue_kobo"], "late_fees_kobo": ov["late_fees_kobo"], "income_kobo": income,
        "expenses_kobo": spent, "expenses_by_category_kobo": by_cat, "expenses_by_batch": sorted(by_batch, key=lambda r: r["amount_kobo"], reverse=True),
        "cash_result_kobo": income - spent, "unallocated_overhead_kobo": unalloc, "prepaid_kobo": herd.prepaid_kobo, "margin_gross_profit_kobo": ov["gross_profit_kobo"], "margin_pct": ov["margin_pct"],
        "note": "Cost view = sales and fees minus the costs that belong to the period (a big purchase counts only for the days it covers). Margin view = sales minus the cost saved on each sale. Sales on credit count as sales when made, even before the money arrives; the owed-by-customers figure shows what is still to collect. Unallocated overhead is general cost that no animal or batch could carry.",
    }
