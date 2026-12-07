"""The business digest: the farm's own numbers, worked out by FarmCo (never by the AI), plus findings from plain rules.

Everything the advisor says must come from this. The rules here work with no internet and no AI at all."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import analysis, clock, credit, deptpnl, farm, herd as herd_svc, production, reports, suppliers
from .models import Order, OrderChange, OrderItem, SecurityEvent, Shift, User
from .pricing import get_setting


def _pct_change(now: int, before: int) -> float | None:
    return round((now - before) * 100 / before, 1) if before else None


def staff_activity(db: Session, d1: date, d2: date) -> list[dict]:
    start, end = clock.day_bounds_utc(d1)[0], clock.day_bounds_utc(d2)[1]
    out = []
    for u in db.scalars(select(User).where(User.active.is_(True))):
        orders = list(db.scalars(select(Order).where(Order.cashier_id == u.id, Order.created_at >= start, Order.created_at < end)))
        done = [o for o in orders if o.status == "completed"]
        sales = sum(o.total_kobo for o in done)
        discounts = db.scalar(select(func.coalesce(func.sum(OrderItem.discount_kobo), 0)).join(Order, Order.id == OrderItem.order_id).where(Order.cashier_id == u.id, Order.status == "completed", Order.created_at >= start, Order.created_at < end)) or 0
        voids = [o for o in orders if o.status == "void"]
        shifts = list(db.scalars(select(Shift).where(Shift.cashier_id == u.id, Shift.closed_at.is_not(None), Shift.closed_at >= start, Shift.closed_at < end)))
        variances = [s.variance_kobo for s in shifts if s.variance_kobo is not None]
        fails = db.scalar(select(func.count(SecurityEvent.id)).where(SecurityEvent.username == u.username, SecurityEvent.kind == "login_fail", SecurityEvent.at >= start, SecurityEvent.at < end)) or 0
        self_approved = db.scalar(select(func.count(OrderChange.id)).where(OrderChange.changed_by == u.id, OrderChange.approved_by == u.id, OrderChange.created_at >= start, OrderChange.created_at < end)) or 0
        if not (orders or shifts or fails):
            continue
        out.append({"name": u.full_name, "role": u.role, "orders": len(done), "sales_kobo": sales, "voids": len(voids), "void_value_kobo": sum(o.total_kobo for o in voids),
                    "void_pct": round(len(voids) * 100 / len(orders), 1) if orders else 0.0, "discounts_kobo": discounts, "discount_pct": round(discounts * 100 / (sales + discounts), 1) if (sales + discounts) else 0.0,
                    "shifts_closed": len(shifts), "shifts_with_variance": sum(1 for v in variances if v), "variance_total_kobo": sum(variances), "worst_variance_kobo": max(variances, key=abs) if variances else 0,
                    "failed_logins": fails, "voids_approved_by_self": self_approved})
    return out


def build(db: Session, days: int = 30, d1: date | None = None, d2: date | None = None) -> dict:
    today = clock.local_today()
    if d1 is None or d2 is None:
        d1, d2 = today - timedelta(days=days - 1), today
    days = (d2 - d1).days + 1
    p2, p1 = d1 - timedelta(days=1), d1 - timedelta(days=days)
    ov, pov = reports.overview(db, d1, d2), reports.overview(db, p1, p2)
    pnl, ppnl = analysis.pnl(db, d1, d2), analysis.pnl(db, p1, p2)
    depts = deptpnl.department_pnl(db, herd_svc.Herd(db), d1, d2)
    prods = reports.products(db, d1, d2)
    owed, payable = credit.ageing(db), suppliers.payables(db)
    batches = []
    for b in farm.list_batches(db, herd_svc.Herd(db)):
        if b["status"] == "open" or (b["closed_on"] and b["closed_on"] >= (today - timedelta(days=90)).isoformat()):
            sb = b.get("sales") or {}
            batches.append({"serial": b["serial"], "kind": b["kind"], "status": b["status"], "age_days": b["age_days"], "mortality_pct": b["mortality_pct"], "fcr": b.get("fcr"),
                            "cost_per_kg_kobo": b.get("cost_per_kg_kobo"), "lay_rate_pct": b.get("lay_rate_pct"), "weights_guessed": b.get("weights_guessed"),
                            "sold_pct": sb.get("sold_pct"), "revenue_kobo": sb.get("revenue_kobo"), "profit_kobo": sb.get("profit_kobo"), "margin_pct": sb.get("margin_pct")})
    start, end = clock.day_bounds_utc(d1)[0], clock.day_bounds_utc(d2)[1]
    losses = [{"product": r["product"], "lost": r["lost_total"], "produced": r["produced"], "sold": r["sold"], "unit": r["base_unit"]} for r in production.loss_summary(db, start, end) if r["lost_total"]]
    cats = {k: {"now_kobo": v, "before_kobo": ppnl["expenses_by_category_kobo"].get(k, 0), "change_pct": _pct_change(v, ppnl["expenses_by_category_kobo"].get(k, 0))} for k, v in pnl["expenses_by_category_kobo"].items()}
    return {
        "period": {"from": d1.isoformat(), "to": d2.isoformat(), "days": days, "compared_with": f"{p1.isoformat()} to {p2.isoformat()}"},
        "sales": {"revenue_kobo": ov["revenue_kobo"], "before_kobo": pov["revenue_kobo"], "change_pct": _pct_change(ov["revenue_kobo"], pov["revenue_kobo"]), "orders": ov["orders"], "avg_order_kobo": ov["avg_order_kobo"],
                  "margin_pct": ov["margin_pct"], "margin_pct_before": pov["margin_pct"], "cost_known_for_pct_of_sales": ov["cost_coverage_pct"], "cash_result_kobo": pnl["cash_result_kobo"],
                  "costs_of_period_kobo": pnl["expenses_kobo"], "costs_before_kobo": ppnl["expenses_kobo"], "unallocated_overhead_kobo": pnl["unallocated_overhead_kobo"]},
        "departments": [{"name": r["name"], "revenue_kobo": r["revenue_kobo"], "profit_on_sales_kobo": r["gross_profit_kobo"], "margin_pct": r["margin_pct"], "spent_kobo": r["total_costs_kobo"]} for r in depts["departments"] if r["revenue_kobo"] or r["total_costs_kobo"]],
        "costs_by_category": cats,
        "products": [{"name": p["name"], "revenue_kobo": p["revenue_kobo"], "margin_pct": p["margin_pct"], "days_since_last_sale": p["days_since_last_sale"], "stuck": p["stuck"]} for p in prods["best_sellers"] if p["revenue_kobo"] or p["stuck"]][:14],
        "price_changes": [{k: v for k, v in r.items() if k != "events_in_window"} for r in analysis.price_impact(db)[:8]],
        "batches": batches,
        "stock_losses": losses,
        "money": {"customers_owe_kobo": owed["total_kobo"], "customers_overdue_kobo": owed["overdue_kobo"], "customer_debts": [{"customer": c["name"], "owes_kobo": c["owing_kobo"], "oldest_days": c["oldest_days"], "overdue_kobo": c["overdue_kobo"]} for c in owed["customers"]],
                  "farm_owes_suppliers_kobo": payable["total_kobo"], "supplier_overdue_kobo": payable["overdue_kobo"], "supplier_debts": [{"supplier": s["name"], "owed_kobo": s["owing_kobo"], "oldest_days": s["oldest_days"]} for s in payable["suppliers"]],
                  "supplier_price_rises": suppliers.price_rises(db)},
        "staff": staff_activity(db, d1, d2),
        "needs_attention": [a["message"] for a in production.attention(db)][:20],
        "settings": {"margin_low_pct": int(get_setting(db, "margin_low_pct")), "margin_high_pct": int(get_setting(db, "margin_high_pct"))},
    }


def findings(dg: dict) -> list[dict]:
    """Plain rules over the digest. Each says what, where, and the figures behind it."""
    out = []

    def add(sev, area, text):
        out.append({"severity": sev, "area": area, "text": text})

    naira = lambda k: f"₦{k / 100:,.0f}"
    s = dg["sales"]
    if s["change_pct"] is not None and s["change_pct"] <= -15 and s["before_kobo"] >= 5_000_00:
        add("high", "Sales", f"Sales are down {abs(s['change_pct'])}% on the period before ({naira(s['revenue_kobo'])} against {naira(s['before_kobo'])}).")
    if s["margin_pct"] is not None and s["margin_pct_before"] is not None and s["margin_pct"] <= s["margin_pct_before"] - 3:
        add("high", "Profit", f"Profit margin fell from {s['margin_pct_before']}% to {s['margin_pct']}%: costs are rising faster than prices, or cheaper products are selling more.")
    if s["cost_known_for_pct_of_sales"] is not None and s["cost_known_for_pct_of_sales"] < 90:
        add("medium", "Data", f"Cost is known for only {s['cost_known_for_pct_of_sales']}% of sales, so profit figures are incomplete. Record the missing costs.")
    if s["unallocated_overhead_kobo"] > 0 and s["revenue_kobo"] and s["unallocated_overhead_kobo"] * 100 / s["revenue_kobo"] >= 3:
        add("medium", "Costs", f"{naira(s['unallocated_overhead_kobo'])} of general costs is carried by no department. Check that every batch and herd is registered.")
    for k, v in dg["costs_by_category"].items():
        if v["change_pct"] is not None and v["change_pct"] >= 30 and v["now_kobo"] - v["before_kobo"] >= 50_000_00:
            add("medium", "Costs", f"{k.replace('_', ' ').capitalize()} cost went up {v['change_pct']}% ({naira(v['before_kobo'])} to {naira(v['now_kobo'])}).")
    for d in dg["departments"]:
        if d["profit_on_sales_kobo"] < 0:
            add("high", d["name"], f"{d['name']} sold at a loss: {naira(d['profit_on_sales_kobo'])} on {naira(d['revenue_kobo'])} of sales.")
    low = dg["settings"]["margin_low_pct"]
    for p in dg["products"]:
        if p["margin_pct"] is not None and p["margin_pct"] < low and p["revenue_kobo"] >= 20_000_00:
            add("medium", "Prices", f"{p['name']} earns only {p['margin_pct']}% over cost (you want at least {low}%). Consider raising the price.")
        if p["stuck"] and p["days_since_last_sale"] is not None and p["days_since_last_sale"] >= 14:
            add("low", "Stock", f"{p['name']} has not sold for {p['days_since_last_sale']} days.")
    m = dg["money"]
    if m["customers_overdue_kobo"]:
        worst = max(m["customer_debts"], key=lambda c: c["overdue_kobo"])
        add("high", "Money owed to you", f"{naira(m['customers_overdue_kobo'])} owed by customers is overdue; the largest is {worst['customer']} ({naira(worst['overdue_kobo'])}, {worst['oldest_days']} days).")
    if m["supplier_overdue_kobo"]:
        add("medium", "Money you owe", f"{naira(m['supplier_overdue_kobo'])} owed to suppliers is overdue. Late payment can cost you supply or credit.")
    for r in m["supplier_price_rises"]:
        add("medium", "Suppliers", f"{r['supplier']} raised {r['category']} by {r['change_pct']}% recently.")
    for b in dg["batches"]:
        if b["mortality_pct"] >= 5:
            add("high" if b["mortality_pct"] >= 8 else "medium", b["serial"], f"{b['serial']} lost {b['mortality_pct']}% of its stock.")
        if b["kind"] == "broiler" and b["fcr"] and b["fcr"] > 2.2:
            add("medium", b["serial"], f"{b['serial']} used {b['fcr']} kg of feed per kg of meat (good farms are near 1.8 to 2.0).")
        if b["kind"] == "layer" and b["status"] == "open" and b["lay_rate_pct"] is not None and b["lay_rate_pct"] < 70:
            add("medium", b["serial"], f"{b['serial']} is laying at only {b['lay_rate_pct']}% of hens a day.")
        if b["weights_guessed"]:
            add("low", "Data", f"{b['serial']}: weights are guessed. Weigh a sample so its cost per kg is real.")
    for st in dg["staff"]:
        if st["orders"] >= 10 and (st["void_pct"] >= 4 or st["voids"] >= 4):
            add("medium", st["name"], f"{st['name']} has {st['voids']} voided sales ({st['void_pct']}% of their orders, {naira(st['void_value_kobo'])}). Review the reasons. This may be innocent, so ask first.")
        if st["orders"] >= 10 and st["discount_pct"] >= 4:
            add("medium", st["name"], f"{st['name']} gave discounts worth {st['discount_pct']}% of their sales ({naira(st['discounts_kobo'])}).")
        if st["shifts_with_variance"] >= 2 and abs(st["variance_total_kobo"]) >= 1_000_00:
            add("high" if st["variance_total_kobo"] < 0 else "medium", st["name"], f"{st['name']}'s till was out in {st['shifts_with_variance']} shifts, {naira(st['variance_total_kobo'])} in total ({'short' if st['variance_total_kobo'] < 0 else 'over'}).")
        if st["failed_logins"] >= 5:
            add("medium", st["name"], f"{st['failed_logins']} failed sign-in attempts on {st['name']}'s account. Someone may be guessing the PIN.")
        if st["voids_approved_by_self"]:
            add("low", st["name"], f"{st['name']} approved {st['voids_approved_by_self']} of their own voids.")
    for l in dg["stock_losses"]:
        base = l["produced"] or l["sold"]
        if base and l["lost"] * 100 / base >= 5:
            add("medium", "Stock", f"{l['product']}: {l['lost']:g} {l['unit']} lost ({l['lost'] * 100 / base:.0f}% of what was produced).")
    order = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda f: order[f["severity"]])
    return out
