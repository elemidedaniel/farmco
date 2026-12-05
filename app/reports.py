"""Sales reports for the manager and the owner.

Revenue = the value of items on completed (non-void) orders. Late fees are shown separately, and a deposit
is not revenue until the pre-order is collected. Products are ranked by money, never by raw quantity,
because 50 kg of chicken and 50 crates of eggs cannot be compared by number.

Everything is computed from the immutable order rows with local-time grouping. When data grows large (Phase 2+),
these functions can read from pre-built daily summaries without changing their output.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock
from .models import Alert, Deposit, Order, OrderItem, Payment, PreorderCharge, Product, Shift, User
from .money import cost_total
from .orders import shift_totals
from .pricing import get_int_setting, price_row

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _rows(db: Session, start: datetime, end: datetime) -> list[dict]:
    q = (
        select(OrderItem, Order.created_at, Order.channel, Order.cashier_id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status == "completed", Order.created_at >= start, Order.created_at < end)
    )
    out = []
    for item, created, channel, cashier_id in db.execute(q):
        local = clock.to_local(created)
        out.append(
            {
                "order_id": item.order_id,
                "product_id": item.product_id,
                "name": item.product_name,
                "family": item.family,
                "unit": item.sale_unit,
                "qty": item.quantity_milli / 1000,
                "revenue": item.line_total_kobo,
                "cost": cost_total(item.unit_cost_kobo, item.quantity_milli),
                "local": local,
                "channel": channel,
                "cashier_id": cashier_id,
            }
        )
    return out


def _span(d1: date, d2: date) -> tuple[datetime, datetime]:
    if d2 < d1:
        d1, d2 = d2, d1
    return clock.range_bounds_utc(d1, d2)


def _pct(part: float, whole: float) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def overview(db: Session, d1: date, d2: date) -> dict:
    start, end = _span(d1, d2)
    rows = _rows(db, start, end)
    revenue = sum(r["revenue"] for r in rows)
    orders = {r["order_id"] for r in rows}
    known = [r for r in rows if r["cost"] is not None]
    rev_known = sum(r["revenue"] for r in known)
    cost_known = sum(r["cost"] for r in known)

    late_fees = db.scalar(
        select(func.coalesce(func.sum(Order.late_fee_kobo), 0)).where(
            Order.status == "completed", Order.created_at >= start, Order.created_at < end
        )
    )
    by_method = defaultdict(int)
    for method, amount in db.execute(
        select(Payment.method, func.sum(Payment.amount_kobo))
        .join(Order, Order.id == Payment.order_id)
        .where(Order.status == "completed", Order.created_at >= start, Order.created_at < end)
        .group_by(Payment.method)
    ):
        by_method[method] = amount
    by_channel = defaultdict(int)
    for r in rows:
        by_channel[r["channel"]] += r["revenue"]
    return {
        "from": d1.isoformat(),
        "to": d2.isoformat(),
        "revenue_kobo": revenue,
        "late_fees_kobo": late_fees,
        "orders": len(orders),
        "avg_order_kobo": round(revenue / len(orders)) if orders else 0,
        "gross_profit_kobo": rev_known - cost_known if known else None,
        "margin_pct": _pct(rev_known - cost_known, rev_known) if known else None,
        "cost_coverage_pct": _pct(rev_known, revenue) if revenue else None,
        "by_method_kobo": dict(by_method),
        "by_channel_kobo": dict(by_channel),
        "deposits_held_kobo": db.scalar(
            select(func.coalesce(func.sum(Deposit.amount_kobo), 0)).where(Deposit.status == "held")
        ),
    }


def products(db: Session, d1: date, d2: date) -> dict:
    start, end = _span(d1, d2)
    rows = _rows(db, start, end)
    agg: dict[int, dict] = {}
    for r in rows:
        a = agg.setdefault(
            r["product_id"],
            {"product_id": r["product_id"], "name": r["name"], "family": r["family"], "unit": r["unit"],
             "qty": 0.0, "revenue_kobo": 0, "orders": set(), "cost_kobo": 0, "rev_with_cost": 0},
        )
        a["qty"] += r["qty"]
        a["revenue_kobo"] += r["revenue"]
        a["orders"].add(r["order_id"])
        if r["cost"] is not None:
            a["cost_kobo"] += r["cost"]
            a["rev_with_cost"] += r["revenue"]
    total = sum(a["revenue_kobo"] for a in agg.values())

    last_sold = dict(
        db.execute(
            select(OrderItem.product_id, func.max(Order.created_at))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.status == "completed")
            .group_by(OrderItem.product_id)
        ).all()
    )
    now = clock.utcnow()
    stuck_days = get_int_setting(db, "slow_mover_days")
    result = []
    for p in db.scalars(select(Product).where(Product.active.is_(True)).order_by(Product.sort_order)):
        a = agg.get(p.id)
        if a is None and price_row(db, p.id) is None:
            continue  # never priced, never sold: not on sale yet
        last = last_sold.get(p.id)
        days_idle = (now - last).days if last else None
        result.append(
            {
                "product_id": p.id,
                "name": p.name,
                "family": p.family,
                "unit": p.sale_unit,
                "qty": round(a["qty"], 3) if a else 0,
                "revenue_kobo": a["revenue_kobo"] if a else 0,
                "share_pct": _pct(a["revenue_kobo"], total) if a else 0,
                "orders": len(a["orders"]) if a else 0,
                "gross_profit_kobo": (a["rev_with_cost"] - a["cost_kobo"]) if a and a["rev_with_cost"] else None,
                "margin_pct": _pct(a["rev_with_cost"] - a["cost_kobo"], a["rev_with_cost"]) if a and a["rev_with_cost"] else None,
                "last_sold": clock.to_local(last).strftime("%Y-%m-%d") if last else None,
                "days_since_last_sale": days_idle,
                "stuck": last is None or days_idle >= stuck_days,
            }
        )
    best = sorted(result, key=lambda r: r["revenue_kobo"], reverse=True)
    slow = sorted(result, key=lambda r: (r["revenue_kobo"], -(r["days_since_last_sale"] or 10**6)))
    families: dict[str, int] = defaultdict(int)
    for r in result:
        families[r["family"]] += r["revenue_kobo"]
    return {
        "from": d1.isoformat(),
        "to": d2.isoformat(),
        "total_revenue_kobo": total,
        "best_sellers": best,
        "slow_movers": slow,
        "by_family_kobo": dict(families),
    }


def timeseries(db: Session, d1: date, d2: date, granularity: str = "day") -> dict:
    start, end = _span(d1, d2)
    rows = _rows(db, start, end)
    buckets: dict[str, dict] = {}

    def key(day: date) -> str:
        if granularity == "month":
            return f"{day:%Y-%m}"
        if granularity == "week":
            return (day - timedelta(days=day.weekday())).isoformat()
        return day.isoformat()

    if granularity == "day" and (d2 - d1).days <= 400:
        day = d1
        while day <= d2:
            buckets[key(day)] = {"period": key(day), "revenue_kobo": 0, "orders": set()}
            day += timedelta(days=1)
    for r in rows:
        b = buckets.setdefault(key(r["local"].date()), {"period": key(r["local"].date()), "revenue_kobo": 0, "orders": set()})
        b["revenue_kobo"] += r["revenue"]
        b["orders"].add(r["order_id"])
    points = [{"period": b["period"], "revenue_kobo": b["revenue_kobo"], "orders": len(b["orders"])} for _, b in sorted(buckets.items())]
    return {"granularity": granularity, "points": points}


def months(db: Session) -> dict:
    """Which months sold most, and what made them stand out. The current month is partial, so it is never ranked."""
    first = db.scalar(select(func.min(Order.created_at)).where(Order.status == "completed"))
    if not first:
        return {"months": [], "best": None}
    d1, d2 = clock.to_local(first).date(), clock.local_today()
    start, end = _span(d1, d2)
    rows = _rows(db, start, end)
    per: dict[str, dict] = {}
    for r in rows:
        m = f"{r['local']:%Y-%m}"
        b = per.setdefault(m, {"month": m, "revenue_kobo": 0, "orders": set(), "by_product": defaultdict(int)})
        b["revenue_kobo"] += r["revenue"]
        b["orders"].add(r["order_id"])
        b["by_product"][r["name"]] += r["revenue"]
    current = f"{clock.local_today():%Y-%m}"
    out = []
    for m, b in sorted(per.items()):
        n = len(b["orders"])
        top = sorted(b["by_product"].items(), key=lambda kv: kv[1], reverse=True)[:3]
        out.append(
            {
                "month": m,
                "partial": m == current,
                "revenue_kobo": b["revenue_kobo"],
                "orders": n,
                "avg_order_kobo": round(b["revenue_kobo"] / n) if n else 0,
                "top_products": [{"name": k, "revenue_kobo": v, "share_pct": _pct(v, b["revenue_kobo"])} for k, v in top],
                "_by_product": dict(b["by_product"]),
            }
        )
    full = [m for m in out if not m["partial"]]
    if full:
        avg_rev = sum(m["revenue_kobo"] for m in full) / len(full)
        avg_orders = sum(m["orders"] for m in full) / len(full)
        avg_aov = sum(m["avg_order_kobo"] for m in full) / len(full)
        for m in full:
            m["vs_average_pct"] = round((m["revenue_kobo"] / avg_rev - 1) * 100, 1) if avg_rev else 0
            orders_pct = (m["orders"] / avg_orders - 1) * 100 if avg_orders else 0
            aov_pct = (m["avg_order_kobo"] / avg_aov - 1) * 100 if avg_aov else 0
            m["orders_vs_average_pct"], m["avg_order_vs_average_pct"] = round(orders_pct, 1), round(aov_pct, 1)
            if m["vs_average_pct"] > 0:
                m["driver"] = "more orders than usual" if orders_pct >= aov_pct else "bigger orders than usual"
            else:
                m["driver"] = None
    # what pushed a month above or below an average month, product by product, and which events fell inside it
    import calendar

    from .analysis import events_between

    names = {n for m in out for n in m["_by_product"]}
    avg_by_product = {n: (sum(m["_by_product"].get(n, 0) for m in full) / len(full)) if full else 0 for n in names}
    for m in out:
        by_product = m.pop("_by_product")
        if not m["partial"] and full:
            moves = sorted(((n, by_product.get(n, 0) - avg_by_product[n]) for n in names), key=lambda kv: abs(kv[1]), reverse=True)[:3]
            m["product_drivers"] = [{"name": n, "vs_average_kobo": round(v)} for n, v in moves if round(v) != 0]
        year, mon = (int(x) for x in m["month"].split("-"))
        m["events"] = [e["name"] for e in events_between(db, date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1]))]
    ranked = sorted(full, key=lambda m: m["revenue_kobo"], reverse=True)
    return {"months": out, "best": ranked[0]["month"] if ranked else None, "ranking": [m["month"] for m in ranked]}


def patterns(db: Session, d1: date, d2: date) -> dict:
    start, end = _span(d1, d2)
    rows = _rows(db, start, end)
    wd = [{"weekday": WEEKDAYS[i], "revenue_kobo": 0, "orders": set()} for i in range(7)]
    hr = [{"hour": h, "revenue_kobo": 0, "orders": set()} for h in range(24)]
    for r in rows:
        w, h = wd[r["local"].weekday()], hr[r["local"].hour]
        for b in (w, h):
            b["revenue_kobo"] += r["revenue"]
            b["orders"].add(r["order_id"])
    fmt = lambda bs: [{**{k: v for k, v in b.items() if k != "orders"}, "orders": len(b["orders"])} for b in bs]
    return {"by_weekday": fmt(wd), "by_hour": fmt(hr)}


def daily_close(db: Session, day: date) -> dict:
    start, end = clock.day_bounds_utc(day)
    orders = list(
        db.scalars(select(Order).where(Order.created_at >= start, Order.created_at < end).order_by(Order.created_at))
    )
    done = [o for o in orders if o.status == "completed"]
    money_in = defaultdict(int)
    for method, amount in db.execute(
        select(Payment.method, func.sum(Payment.amount_kobo)).join(Order, Order.id == Payment.order_id)
        .where(Order.status == "completed", Payment.method != "deposit", Payment.paid_at >= start, Payment.paid_at < end).group_by(Payment.method)
    ):
        money_in[method] += amount
    deposits_taken = defaultdict(int)
    for d in db.scalars(select(Deposit).where(Deposit.paid_at >= start, Deposit.paid_at < end)):
        deposits_taken[d.method] += d.amount_kobo
        money_in[d.method] += d.amount_kobo
    deposit_applied = sum(p.amount_kobo for o in done for p in o.payments if p.method == "deposit")
    cost_known = [i for o in done for i in o.items if i.unit_cost_kobo is not None]
    profit = (
        sum(i.line_total_kobo for i in cost_known) - sum(cost_total(i.unit_cost_kobo, i.quantity_milli) for i in cost_known)
        if cost_known
        else None
    )
    cashiers: dict[int, dict] = {}
    for o in done:
        c = cashiers.setdefault(o.cashier_id, {"cashier": o.cashier.full_name, "orders": 0, "sales_kobo": 0})
        c["orders"] += 1
        c["sales_kobo"] += o.total_kobo
    shifts = list(
        db.scalars(select(Shift).where(Shift.opened_at < end, (Shift.closed_at.is_(None)) | (Shift.closed_at >= start)))
    )
    from .views import shift_out

    return {
        "date": day.isoformat(),
        "orders": len(done),
        "voided": len(orders) - len(done),
        "sales_kobo": sum(o.total_kobo for o in done),
        "credit_given_kobo": sum(o.total_kobo - sum(p.amount_kobo for p in o.payments if p.paid_at < end) for o in done),
        "items_revenue_kobo": sum(o.subtotal_kobo for o in done),
        "late_fees_kobo": sum(o.late_fee_kobo for o in done),
        "gross_profit_kobo": profit,
        "money_in_kobo": dict(money_in),
        "deposits_taken_kobo": dict(deposits_taken),
        "deposit_applied_kobo": deposit_applied,
        "deposits_held_total_kobo": db.scalar(select(func.coalesce(func.sum(Deposit.amount_kobo), 0)).where(Deposit.status == "held")),
        "by_cashier": list(cashiers.values()),
        "shifts": [shift_out(db, s, shift_totals(db, s)) for s in shifts],
    }


def alerts(db: Session, unread_only: bool = True, limit: int = 30) -> list[dict]:
    q = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
    if unread_only:
        q = q.where(Alert.read_at.is_(None))
    from .views import local_iso

    return [{"id": a.id, "kind": a.kind, "message": a.message, "created_at": local_iso(a.created_at), "read": a.read_at is not None} for a in db.scalars(q)]
