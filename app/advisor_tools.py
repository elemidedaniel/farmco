"""What the advisor may look up. Every tool is a plain FarmCo calculation: the AI never does the arithmetic and never sees raw records.
Money comes back in naira (not kobo) so it can be quoted as it is."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from . import clock, digest, reports

PERIOD = {
    "days": {"type": "integer", "description": "Look at the last N days (7 to 365). Default 30."},
    "date_from": {"type": "string", "description": "Start date YYYY-MM-DD (use with date_to for a specific month or range)."},
    "date_to": {"type": "string", "description": "End date YYYY-MM-DD."},
}


def naira_view(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k.endswith("_kobo") and isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k[:-5] + "_naira"] = round(v / 100, 2)
            else:
                out[k] = naira_view(v)
        return out
    if isinstance(o, list):
        return [naira_view(v) for v in o]
    return o


def _period(args: dict) -> tuple[date, date]:
    today = clock.local_today()
    try:
        if args.get("date_from") and args.get("date_to"):
            d1, d2 = date.fromisoformat(args["date_from"]), date.fromisoformat(args["date_to"])
        else:
            days = max(7, min(int(args.get("days") or 30), 365))
            d1, d2 = today - timedelta(days=days - 1), today
    except (ValueError, TypeError):
        d1, d2 = today - timedelta(days=29), today
    d2 = min(d2, today)
    if d1 > d2 or (d2 - d1).days > 400:
        d1 = d2 - timedelta(days=29)
    return d1, d2


class Toolbox:
    """One per chat turn: works each digest out once, however many tools ask for it."""

    def __init__(self, db: Session):
        self.db = db
        self._cache: dict[tuple, dict] = {}

    def digest(self, d1: date, d2: date) -> dict:
        key = (d1, d2)
        if key not in self._cache:
            self._cache[key] = digest.build(self.db, d1=d1, d2=d2)
        return self._cache[key]

    def run(self, name: str, args: dict) -> dict:
        fn = REGISTRY.get(name)
        if fn is None:
            return {"error": f"There is no tool called {name}. Use one of: {', '.join(REGISTRY)}."}
        try:
            return naira_view(fn(self, args))
        except Exception as exc:  # a broken lookup must never crash the chat: say so, so the AI says so
            return {"error": f"That lookup failed ({type(exc).__name__}). Tell the owner you could not get this figure."}


def _overview(t: Toolbox, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "sales": dg["sales"]}


def _departments(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "departments": dg["departments"], "note": "profit_on_sales = sales minus the cost of what was sold. spent = money the department used in the period."}


def _products(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "products": dg["products"]}


def _costs(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "costs_by_category": dg["costs_by_category"], "costs_of_period_kobo": dg["sales"]["costs_of_period_kobo"], "costs_before_kobo": dg["sales"]["costs_before_kobo"]}


def _batches(t, a):
    d1, d2 = _period({})
    return {"batches": t.digest(d1, d2)["batches"], "note": "Open batches, and batches closed in the last 90 days."}


def _money(t, a):
    d1, d2 = _period({})
    return {"money": t.digest(d1, d2)["money"]}


def _staff(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "staff": dg["staff"], "note": "These are things to check with the person, not proof of wrongdoing."}


def _losses(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "stock_losses": dg["stock_losses"]}


def _prices(t, a):
    d1, d2 = _period({})
    return {"price_changes": t.digest(d1, d2)["price_changes"]}


def _findings(t, a):
    d1, d2 = _period(a)
    dg = t.digest(d1, d2)
    return {"period": dg["period"], "findings": digest.findings(dg)}


def _attention(t, a):
    d1, d2 = _period({})
    return {"needs_attention": t.digest(d1, d2)["needs_attention"]}


def _daily(t, a):
    d1, d2 = _period(a)
    if (d2 - d1).days > 92:
        d1 = d2 - timedelta(days=92)
    pts = reports.timeseries(t.db, d1, d2, "day")["points"]
    best = max(pts, key=lambda p: p["revenue_kobo"]) if pts else None
    worst = min((p for p in pts), key=lambda p: p["revenue_kobo"]) if pts else None
    return {"period": {"from": d1.isoformat(), "to": d2.isoformat()}, "days": pts, "best_day": best, "slowest_day": worst}


def _monthly(t, a):
    today = clock.local_today()
    pts = reports.timeseries(t.db, today - timedelta(days=364), today, "month")["points"]
    return {"months": pts, "note": "The latest month may be incomplete."}


def _tool(desc, fn, period=True):
    return {"description": desc, "fn": fn, "params": PERIOD if period else {}}


TOOL_DEFS = {
    "get_business_overview": _tool("Sales, number of orders, average order, profit margin, costs, cash result and unallocated overhead for a period, compared with the period before.", _overview),
    "get_department_results": _tool("Sales, profit on sales, margin and money spent for each department (cows, goats, broilers, layers, fish and so on) in a period.", _departments),
    "get_product_performance": _tool("Sales, margin and days since last sale for each product in a period.", _products),
    "get_cost_breakdown": _tool("Costs by category (feed, labour, vet and so on) for a period, compared with the period before.", _costs),
    "get_batches": _tool("Open and recently closed batches (broilers, layers, fish): age, deaths, feed conversion, cost per kg, laying rate, how much is sold and the profit.", _batches, False),
    "get_money_owed": _tool("Who owes the farm (customer debts with age) and who the farm owes (supplier debts), plus supplier price rises.", _money, False),
    "get_staff_activity": _tool("Per staff member in a period: orders, sales, voided sales, discounts, till differences, failed sign-ins.", _staff),
    "get_stock_losses": _tool("Stock lost (spoiled, broken, dead and so on) against what was produced, per product, in a period.", _losses),
    "get_price_changes": _tool("Recent price changes and what happened to sales after each.", _prices, False),
    "get_findings": _tool("The list of problems FarmCo's own checks found in a period, ranked by importance. Use this first for broad questions like 'how are we doing' or 'what should I worry about'.", _findings),
    "get_attention_list": _tool("Today's open items: overdue pre-orders, unsold stock, weighings missing, low stock and so on.", _attention, False),
    "get_daily_sales": _tool("Sales and orders for every day in a period (up to 92 days), with the best and slowest day.", _daily),
    "get_monthly_sales": _tool("Sales and orders for each of the last 12 months.", _monthly, False),
}
REGISTRY = {k: v["fn"] for k, v in TOOL_DEFS.items()}


def groq_tools() -> list[dict]:
    return [{"type": "function", "function": {"name": k, "description": v["description"], "parameters": {"type": "object", "properties": v["params"], "required": []}}} for k, v in TOOL_DEFS.items()]
