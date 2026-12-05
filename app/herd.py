"""Cows, goats and any other animal kind: shared upkeep, carried cost, asking price, break-even and keep-or-sell signals.

Each kind of animal (Cow, Goat, Sheep...) has its OWN pool of shared costs, because the herds live in different parts of
the farm and cost different amounts (expenses with pool='herd:<product id>'). Older entries with pool='livestock' are
shared by every kind. Each month's pool is shared out by weight-days: an animal's weight on each day it was on the farm,
added up. A 400 kg cow therefore carries more than a 40 kg kid, and an animal that stays for years keeps collecting its
share. The current month's pool is spread over the whole month, so an animal is only charged for the days that have
passed. Medicine and anything bought for one animal is a direct cost.

What an animal has cost = price paid (or starting value) + upkeep so far + its own medical bills. A kind is priced either
by weight (price per kg) or by cost (what it has cost + the profit percentage the manager sets).
Everything here is an estimate that is only as good as the weights and costs recorded.
"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, costrules, pricing, spread
from .models import Animal, AnimalWeight, Expense, Order, OrderItem

SLOW_GAIN_PCT = 2.0      # less than this % gained in 28 days counts as stalled
OVERDUE_WEIGH_DAYS = 10


def weights_of(db: Session, animal_id: int) -> list[tuple[date, int]]:
    rows = db.execute(select(AnimalWeight.weighed_on, AnimalWeight.weight_milli).where(AnimalWeight.animal_id == animal_id).order_by(AnimalWeight.weighed_on, AnimalWeight.id)).all()
    by_day: dict[date, int] = {}
    for d, w in rows:
        by_day[d] = w            # two weighings on one day: the later entry wins
    return sorted(by_day.items())


def weight_on(series: list[tuple[date, int]], day: date) -> int | None:
    """Weight in milli-kg on a day: straight line between weigh-ins, the first weight before the first, the last after the last."""
    if not series:
        return None
    if day <= series[0][0]:
        return series[0][1]
    if day >= series[-1][0]:
        return series[-1][1]
    for (d0, w0), (d1, w1) in zip(series, series[1:]):
        if d0 <= day <= d1:
            span = (d1 - d0).days
            return w0 if span == 0 else round(w0 + (w1 - w0) * (day - d0).days / span)
    return series[-1][1]


def sold_on(db: Session, animal_id: int) -> date | None:
    created = db.scalar(select(Order.created_at).join(OrderItem, OrderItem.order_id == Order.id).where(OrderItem.animal_id == animal_id, Order.status == "completed"))
    return clock.to_local(created).date() if created else None


def last_day(db: Session, animal: Animal, today: date) -> date:
    """The last day this animal was on the farm (inclusive)."""
    if animal.status == "sold":
        return sold_on(db, animal.id) or today
    if animal.status == "died":
        return animal.died_on or today
    if animal.status == "deleted":
        return animal.died_on or today        # the day it was deleted
    return today


def for_sale_checker(flags: list[tuple[date, bool]], current: bool):
    """A function day -> was this animal up for sale that day? Built from the log of for-sale changes."""
    if not flags:
        return lambda day: current
    initial = not flags[0][1]
    def check(day: date) -> bool:
        state = initial
        for d, v in flags:
            if d <= day:
                state = v
            else:
                break
        return state
    return check


def _month_key(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def _allocate(total: int, weights: dict[int, float]) -> dict[int, int]:
    """Share an integer amount in proportion to weights, so the shares add up exactly (largest remainder)."""
    whole = sum(weights.values())
    raw = {k: total * v / whole for k, v in weights.items()}
    out = {k: int(v) for k, v in raw.items()}
    left = total - sum(out.values())
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[:left]:
        out[k] += 1
    return out


def pool_kind(key: str) -> int | None:
    """Which product id a pool belongs to. None means the older shared-by-all pool."""
    return int(key.split(":", 1)[1]) if key.startswith("herd:") else None


def daily_weights(series: list[tuple[date, int]], start: date, end: date):
    """(day, milli-kg) for every day from start to end, walking the weigh-ins once instead of searching for each day."""
    if not series or end < start:
        return
    i, day = 0, start
    while day <= end:
        while i + 1 < len(series) and series[i + 1][0] <= day:
            i += 1
        d0, w0 = series[i]
        if day <= series[0][0] or i + 1 >= len(series):
            yield day, (series[0][1] if day <= series[0][0] else w0)
        else:
            d1, w1 = series[i + 1]
            span = (d1 - d0).days
            yield day, (w0 if span == 0 else round(w0 + (w1 - w0) * (day - d0).days / span))
        day += timedelta(days=1)


class Herd:
    """Computed once per request: every animal's and batch's weight-days and cost share, month by month.

    The farm's money is split in three layers. General farm costs (wages, electricity, structures, anything not tied to a
    department) are shared across the departments by the live weight each carries. Each department's own costs (feed for
    the goats) are added to its share. That pool is then shared by weight-days between the animals (or the batches) of the
    department. Money spent on one animal or one batch goes straight to it."""

    def __init__(self, db: Session, today: date | None = None):
        from .batches import alive_by_day, weight_days
        from .models import Batch, BatchDeath, BatchSample, Department

        self.today = today or clock.local_today()
        animals = list(db.scalars(select(Animal)))
        self.kind_of = {a.id: a.product_id for a in animals}
        self.series = {a.id: weights_of(db, a.id) for a in animals}
        self.span = {a.id: (a.acquired_on, last_day(db, a, self.today)) for a in animals}
        self.alive = {a.id: a.status == "alive" for a in animals}
        depts = list(db.scalars(select(Department)))
        self.dept_of_product = {d.product_id: d.id for d in depts if d.product_id}
        self.dept_name = {d.id: d.name for d in depts}
        this_month = _month_key(self.today)
        month_end = self.today.replace(day=monthrange(self.today.year, self.today.month)[1])
        remaining = (month_end - self.today).days
        # weight-days per animal per month: what has happened so far, and (this month only) the whole month as it will be
        self.wd: dict[str, dict[int, float]] = defaultdict(dict)
        self.wd_full: dict[str, dict[int, float]] = defaultdict(dict)
        self.wd_hold: dict[str, dict[int, float]] = defaultdict(dict)          # days an animal was NOT up for sale: its upkeep is shown as its own line
        self.wd_hold_full: dict[str, dict[int, float]] = defaultdict(dict)
        heads_full: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))     # month -> department -> animal-days or bird-days
        flag_rows: dict[int, list] = defaultdict(list)
        from .models import AnimalSaleFlag
        for aid, at, v in db.execute(select(AnimalSaleFlag.animal_id, AnimalSaleFlag.created_at, AnimalSaleFlag.for_sale).order_by(AnimalSaleFlag.id)):
            flag_rows[aid].append((clock.to_local(at).date(), v))
        for a in animals:
            start, end = self.span[a.id]
            last_w = None
            on_sale = for_sale_checker(flag_rows.get(a.id, []), a.for_sale)
            adept = self.dept_of_product.get(a.product_id)
            for day, w in daily_weights(self.series[a.id], start, min(end, self.today)):
                key = _month_key(day)
                last_w = w
                if adept:
                    heads_full[key][adept] += 1
                if on_sale(day):
                    self.wd[key][a.id] = self.wd[key].get(a.id, 0.0) + w / 1000
                    self.wd_full[key][a.id] = self.wd_full[key].get(a.id, 0.0) + w / 1000
                else:         # not up for sale: it still eats, but that cost is NOT put on the animal's price; it is reported as upkeep of animals not for sale
                    self.wd_hold[key][a.id] = self.wd_hold[key].get(a.id, 0.0) + w / 1000
                    self.wd_hold_full[key][a.id] = self.wd_hold_full[key].get(a.id, 0.0) + w / 1000
            if self.alive[a.id] and last_w and end >= self.today and remaining > 0:
                target = self.wd_full if a.for_sale else self.wd_hold_full
                target[this_month][a.id] = target[this_month].get(a.id, 0.0) + remaining * last_w / 1000
                if adept:
                    heads_full[this_month][adept] += remaining
        # the same for batches (birds and fish)
        batches = list(db.scalars(select(Batch)))
        self.batch_dept = {b.id: b.department_id for b in batches}
        self.bwd: dict[str, dict[int, float]] = defaultdict(dict)
        self.bwd_full: dict[str, dict[int, float]] = defaultdict(dict)
        deaths: dict[int, list] = defaultdict(list)
        for bid, day, n in db.execute(select(BatchDeath.batch_id, BatchDeath.day, BatchDeath.count)):
            deaths[bid].append((day, n))
        samples: dict[int, list] = defaultdict(list)
        for bid, day, w in db.execute(select(BatchSample.batch_id, BatchSample.sampled_on, BatchSample.avg_weight_milli).order_by(BatchSample.sampled_on, BatchSample.id)):
            samples[bid].append((day, w))
        self.batch_last_kg: dict[int, float] = {}
        for b in batches:
            end = min((b.closed_on or self.today), self.today)
            last = 0.0
            for day, kg in weight_days(b, deaths[b.id], samples[b.id], end):
                key = _month_key(day)
                self.bwd[key][b.id] = self.bwd[key].get(b.id, 0.0) + kg
                self.bwd_full[key][b.id] = self.bwd_full[key].get(b.id, 0.0) + kg
                last = kg
            self.batch_last_kg[b.id] = last
            if b.status == "open" and remaining > 0 and last:
                self.bwd_full[this_month][b.id] = self.bwd_full[this_month].get(b.id, 0.0) + remaining * last
            if b.department_id:
                last_alive = 0
                for day, n in alive_by_day(b, deaths[b.id], b.started_on, end):
                    heads_full[_month_key(day)][b.department_id] += n
                    last_alive = n
                if b.status == "open" and remaining > 0:
                    heads_full[this_month][b.department_id] += remaining * last_alive
        # money: general costs, department costs. A cost that covers many days is counted month by month; months still to come are "prepaid".
        general_cat: dict[tuple[str, str], int] = defaultdict(int)
        general: dict[str, int] = defaultdict(int)
        direct: dict[tuple[int, str], int] = defaultdict(int)
        self.prepaid_kobo = 0
        for spent_on, amount, dept, batch, animal, cat, covers in db.execute(select(Expense.spent_on, Expense.amount_kobo, Expense.department_id, Expense.batch_id, Expense.animal_id, Expense.category, Expense.covers_days).where(Expense.voided_at.is_(None))):
            if batch or animal:
                continue
            for m1, m2 in spread.months_of(spent_on, covers):
                key = _month_key(m1)
                part = spread.recognised(amount, spent_on, covers, m1, m2)
                if key > this_month:
                    self.prepaid_kobo += part
                    continue
                if dept:
                    direct[(dept, key)] += part
                else:
                    general[key] += part
                    general_cat[(key, cat)] += part
        dept_weight: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
        for month, per in self.wd_full.items():
            for aid, v in per.items():
                d = self.dept_of_product.get(self.kind_of[aid])
                if d:
                    dept_weight[month][d] += v
        for month, per in self.wd_hold_full.items():
            for aid, v in per.items():
                d = self.dept_of_product.get(self.kind_of[aid])
                if d:
                    dept_weight[month][d] += v
        for month, per in self.bwd_full.items():
            for bid, v in per.items():
                if self.batch_dept.get(bid):
                    dept_weight[month][self.batch_dept[bid]] += v
        self.heads_full = {m: dict(v) for m, v in heads_full.items()}
        self.unalloc_month: dict[str, int] = defaultdict(int)
        rules, pct = costrules.load(db)
        self.rules, self.percent = rules, pct
        self.general_by_month = dict(general)
        self.general_share: dict[tuple[int, str], int] = defaultdict(int)
        self.general_share_cat: dict[tuple[int, str, str], int] = {}
        self.general_unshared = 0
        for (month, cat), total in sorted(general_cat.items()):
            active = {d: v for d, v in dept_weight.get(month, {}).items() if v > 0}
            rule = rules.get(cat, "weight")
            w = active
            if rule == "heads":
                w = {d: self.heads_full.get(month, {}).get(d, 0) for d in active}
            elif rule == "equal":
                w = {d: 1.0 for d in active}
            elif rule == "percent":
                w = {d: pct[d] for d in active if d in pct}
            w = {d: v for d, v in w.items() if v > 0} or active        # a rule that cannot be applied that month falls back to weight
            if not w:
                self.general_unshared += total
                self.unalloc_month[month] += total
                continue
            for d, share in _allocate(total, w).items():
                self.general_share[(d, month)] += share
                self.general_share_cat[(d, month, cat)] = share
        self.general_share = dict(self.general_share)
        self.direct_dept = dict(direct)
        dept_pool: dict[tuple[int, str], int] = defaultdict(int)
        for k, v in direct.items():
            dept_pool[k] += v
        for k, v in self.general_share.items():
            dept_pool[k] += v
        self.dept_pool = dict(dept_pool)
        # animal departments keep the older pool keys so the per-kind code below is unchanged
        pools: dict[tuple[str, str], int] = {}
        pid_of_dept = {d: p for p, d in self.dept_of_product.items()}
        for (d, month), v in dept_pool.items():
            if d in pid_of_dept:
                pools[(f"herd:{pid_of_dept[d]}", month)] = v
        self.pool_by = dict(pools)
        self.upkeep: dict[int, int] = defaultdict(int)
        self.held: dict[int, int] = defaultdict(int)            # upkeep of animals while they were not up for sale (not put on the animal)
        self.pending: dict[int, int] = defaultdict(int)
        self.unallocated: dict[str, int] = defaultdict(int)
        self.months = []
        for (key, month), pool in sorted(self.pool_by.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            kind = pool_kind(key)
            eligible = [aid for aid, k in self.kind_of.items() if kind is None or k == kind]
            actual: dict = {}
            for aid in eligible:
                on, off = self.wd.get(month, {}).get(aid, 0.0), self.wd_hold.get(month, {}).get(aid, 0.0)
                if on > 0:
                    actual[(aid, "s")] = on
                if off > 0:
                    actual[(aid, "h")] = off
            full = sum(self.wd_full.get(month, {}).get(aid, 0.0) + self.wd_hold_full.get(month, {}).get(aid, 0.0) for aid in eligible)
            if pool <= 0:
                continue
            shares, later = self._share(pool, actual, full)
            if shares is None:
                self.unallocated[key] += pool
                self.unalloc_month[month] += pool
                shares, later = {}, 0
            combined: dict[int, int] = defaultdict(int)
            for (aid, which), share in shares.items():
                combined[aid] += share
                if which == "s":
                    self.upkeep[aid] += share
                else:
                    self.held[aid] += share
            held_here = sum(v for (aid, which), v in shares.items() if which == "h")
            self.months.append({"month": month, "pool_key": key, "pool_kobo": pool, "weight_days": round(full, 1), "animals": len(combined),
                                "rate_per_kg_day_kobo": (pool / full) if full > 0 else None, "shares": dict(combined), "pending_kobo": later, "held_kobo": held_here})
        # batch departments
        self.batch_share: dict[int, int] = defaultdict(int)       # shared costs charged to each batch so far
        self.batch_pending: dict[int, int] = defaultdict(int)
        self.batch_unallocated = 0
        for (d, month), pool in sorted(dept_pool.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            if d in pid_of_dept or pool <= 0:
                continue
            eligible = [bid for bid, bd in self.batch_dept.items() if bd == d]
            actual = {bid: self.bwd.get(month, {}).get(bid, 0.0) for bid in eligible}
            actual = {k: v for k, v in actual.items() if v > 0}
            full = sum(self.bwd_full.get(month, {}).get(bid, 0.0) for bid in eligible)
            shares, later = self._share(pool, actual, full)
            if shares is None:
                self.batch_unallocated += pool
                self.unalloc_month[month] += pool
                continue
            for bid, share in shares.items():
                self.batch_share[bid] += share
            self.batch_pending[d] += later

    @staticmethod
    def _share(pool: int, actual: dict[int, float], full: float):
        """Share a pool by weight-days so far; what later days of this month will be charged stays unassigned (`later`)."""
        if full <= 0:
            return None, 0
        weights: dict = dict(actual)
        gap = full - sum(actual.values())
        if gap > 1e-9:
            weights[None] = gap
        alloc = _allocate(pool, weights)
        later = alloc.pop(None, 0)
        return alloc, later

    def upkeep_of(self, animal_id: int) -> int:
        return self.upkeep.get(animal_id, 0)

    def rate_per_kg_day(self, product_id: int | None = None) -> float | None:
        """What one kg of animal costs the farm per day: the latest month that has a pool for this kind, pool ÷ weight-days."""
        rel = [m for m in self.months if m["rate_per_kg_day_kobo"] and (product_id is None or pool_kind(m["pool_key"]) in (None, product_id))]
        if not rel:
            return None
        latest = max(m["month"] for m in rel)
        return sum(m["rate_per_kg_day_kobo"] for m in rel if m["month"] == latest)


# ---------------------------------------------------------------- per-animal figures
def gain_over(series: list[tuple[date, int]], today: date, days: int) -> tuple[float, int] | None:
    """Kg gained over roughly the last `days` days, using the weigh-in nearest that far back. None if the record is too short."""
    if len(series) < 2:
        return None
    last_d, last_w = series[-1]
    target = last_d - timedelta(days=days)
    older = [(d, w) for d, w in series[:-1] if d <= target] or [series[0]]
    d0, w0 = older[-1]
    span = (last_d - d0).days
    if span < max(7, days // 2):
        return None
    return (last_w - w0) / 1000, span


def carried_cost(db: Session, animal: Animal, herd: Herd) -> tuple[int, int, int]:
    """(starting value, direct costs such as medicine, upkeep so far)."""
    direct = db.scalar(select(func.coalesce(func.sum(Expense.amount_kobo), 0)).where(Expense.animal_id == animal.id, Expense.voided_at.is_(None))) or 0
    return animal.start_value_kobo, direct, herd.upkeep_of(animal.id)


def asking_price(db: Session, animal: Animal, herd: Herd, carried: int | None = None, weight_kg: float | None = None) -> dict:
    """The price to ask today. By cost: what it has cost, plus the manager's profit %, rounded up to the next N100.
    By weight: its weight times the price per kg."""
    product = animal.product
    if carried is None:
        carried = sum(carried_cost(db, animal, herd))
    if product.pricing_method == "cost":
        units = -(-(carried * (10000 + product.markup_bp)) // 100_000_000)
        return {"method": "cost", "price_kobo": units * 10000, "markup_bp": product.markup_bp}
    row = pricing.price_row(db, product.id)
    series = herd.series.get(animal.id) or []
    kg = weight_kg if weight_kg is not None else (series[-1][1] / 1000 if series else None)
    return {"method": "weight", "price_kobo": round(row.price_kobo * kg) if row and kg else None, "markup_bp": 0}


def figures(db: Session, animal: Animal, herd: Herd) -> dict:
    """Carried cost, value, asking price, break-even and signals for one animal. Money: manager and owner only."""
    series = herd.series.get(animal.id) or weights_of(db, animal.id)
    latest = series[-1] if series else None
    start, direct, upkeep = carried_cost(db, animal, herd)
    carried = start + direct + upkeep
    cash_cost = (animal.purchase_cost_kobo if animal.source == "bought" else 0) + direct + upkeep
    price_row = pricing.price_row(db, animal.product_id)
    per_kg = price_row.price_kobo if price_row else None
    out = {"start_value_kobo": start, "direct_costs_kobo": direct, "upkeep_kobo": upkeep, "carried_cost_kobo": carried, "cash_cost_kobo": cash_cost, "price_per_kg_kobo": per_kg}
    sale = db.execute(select(OrderItem.line_total_kobo, OrderItem.quantity_milli).join(Order, Order.id == OrderItem.order_id).where(OrderItem.animal_id == animal.id, Order.status == "completed")).first()
    if sale:
        out.update({"sold_for_kobo": sale[0], "sold_weight": sale[1] / 1000, "growth_profit_kobo": sale[0] - carried, "cash_profit_kobo": sale[0] - cash_cost,
                    "break_even_per_kg_kobo": round(carried * 1000 / sale[1]) if sale[1] else None})
        return out
    if animal.status != "alive":
        return out
    ask = asking_price(db, animal, herd, carried)
    out.update({"asking_price_kobo": ask["price_kobo"], "price_method": ask["method"], "markup_bp": ask["markup_bp"],
                "profit_at_asking_kobo": (ask["price_kobo"] - carried) if ask["price_kobo"] is not None else None})
    if not latest:
        return out
    kg = latest[1] / 1000
    value = round(per_kg * kg) if per_kg else None
    out["estimated_value_kobo"] = value
    out["needed_per_kg_kobo"] = round(ask["price_kobo"] * 1000 / latest[1]) if ask["price_kobo"] else None      # price per kg that gives the profit % chosen for this kind
    out["break_even_per_kg_kobo"] = round(carried / kg) if kg else None
    out["underwater"] = bool(value is not None and carried > value)      # it has cost more than its weight is worth at today's price per kg
    rate = herd.rate_per_kg_day(animal.product_id)
    daily = rate * kg if rate else None
    g28 = gain_over(series, herd.today, 28)
    g56 = gain_over(series, herd.today, 56)
    out["gain_28d_kg"] = round(g28[0], 1) if g28 else None
    out["slow_gainer"] = bool(g28 and (g28[0] / kg * 100) < SLOW_GAIN_PCT)
    if daily is not None:
        month_cost = round(daily * 30)
        daily_gain = (g56[0] / g56[1]) if g56 else (g28[0] / g28[1] if g28 else None)
        gain30 = max(0.0, daily_gain * 30) if daily_gain is not None else None
        added = round(gain30 * per_kg) if gain30 is not None and per_kg else None
        out["keep_month"] = {"cost_kobo": month_cost, "expected_gain_kg": round(gain30, 1) if gain30 is not None else None, "expected_value_kobo": added,
                             "net_kobo": (added - month_cost) if added is not None else None,
                             "verdict": None if added is None else ("keep" if added - month_cost > 0 else "sell soon")}
    return out


def overview(db: Session, herd: Herd | None = None, product_id: int | None = None) -> dict:
    """Totals for one kind of animal (or all), including the upkeep of animals that are not for sale."""
    herd = herd or Herd(db)
    sold = alive_sale = alive_other = carried_for_sale = held_total = 0
    kg_for_sale = 0.0
    q = select(Animal)
    if product_id:
        q = q.where(Animal.product_id == product_id)
    for a in db.scalars(q):
        u = herd.upkeep_of(a.id)
        if a.status == "alive":
            if a.for_sale:
                alive_sale += u
                s = herd.series.get(a.id)
                kg_for_sale += (s[-1][1] / 1000) if s else 0
                carried_for_sale += sum(carried_cost(db, a, herd))
            else:
                alive_other += u
        else:
            sold += u
        held_total += herd.held.get(a.id, 0)
    key = f"herd:{product_id}" if product_id else None
    spent = sum(v for (k, _), v in herd.pool_by.items() if (key is None or k == key))
    legacy = 0
    pending = sum(m["pending_kobo"] for m in herd.months if key is None or m["pool_key"] == key)
    return {"pool_spent_kobo": spent, "shared_by_all_kobo": legacy, "to_sold_or_dead_kobo": sold, "to_animals_for_sale_kobo": alive_sale, "to_animals_not_for_sale_kobo": alive_other, "held_upkeep_kobo": held_total,
            "still_to_charge_kobo": pending, "unallocated_kobo": sum(v for k, v in herd.unallocated.items() if key is None or k == key), "kg_for_sale": round(kg_for_sale, 1),
            "break_even_per_kg_for_sale_kobo": round(carried_for_sale / kg_for_sale) if kg_for_sale else None,
            "break_even_per_kg_with_unsold_upkeep_kobo": round((carried_for_sale + held_total) / kg_for_sale) if kg_for_sale else None}
