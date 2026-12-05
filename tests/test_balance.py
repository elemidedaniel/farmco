"""Cost balance and batch results: expense periods, split rules, batch sales and profit, layer cost per egg."""
from datetime import timedelta

from app import clock

from conftest import sell
from test_farm import exp


def test_a_lump_purchase_is_counted_only_for_the_days_it_covers(staff):
    m = staff["manager"]
    today = clock.local_today()
    start = (today - timedelta(days=29)).isoformat()
    e = exp(m, 60_000, start, category="feed")                                 # one big purchase
    assert e["covers_days"] is None
    all_in = m.get(f"/api/insights/pnl?from={start}&to={today.isoformat()}").json()
    assert all_in["expenses_kobo"] == 6_000_000
    r = m.post(f"/api/expenses/{e['id']}/period", json={"covers_days": 60})
    assert r.status_code == 200 and r.json()["covers_days"] == 60
    half = m.get(f"/api/insights/pnl?from={start}&to={today.isoformat()}").json()
    assert half["expenses_kobo"] == 3_000_000                                   # 30 of its 60 days have passed
    later = m.get(f"/api/insights/pnl?from={(today + timedelta(days=1)).isoformat()}&to={(today + timedelta(days=30)).isoformat()}").json()
    assert later["expenses_kobo"] == 3_000_000                                  # the rest belongs to the next 30 days
    assert m.post("/api/expenses", json={"spent_on": start, "category": "feed", "amount_kobo": 100, "batch_id": 1, "covers_days": 30}).status_code in (400, 404)
    assert staff["tola"].post(f"/api/expenses/{e['id']}/period", json={"covers_days": 10}).status_code == 403


def test_each_kind_of_general_cost_follows_its_own_sharing_rule(staff, livestock):
    m, o = staff["manager"], staff["owner"]
    today = clock.local_today()
    for prd, kg, n in ((livestock["Cow"], 300, 1), (livestock["Goat"], 30, 4)):
        for _ in range(n):
            assert m.post("/api/animals", json={"product_id": prd["id"], "sex": "male", "source": "bought", "acquired_on": (today - timedelta(days=5)).isoformat(),
                                                 "purchase_cost_kobo": 100000, "weight_kg": kg}).status_code == 200
    first = today.replace(day=1).isoformat()
    exp(m, 100_000, first, category="feed")            # by weight: the cow carries 300 of 420 kg
    exp(m, 100_000, first, category="labour")          # by number of animals: 4 goats against 1 cow
    exp(m, 100_000, first, category="utilities")       # equally
    ov = m.get(f"/api/costs/overview?from={first}&to={today.isoformat()}").json()
    d = {x["name"]: x for x in ov["departments"]}
    cows, goats = d["Cows"]["general_by_category_kobo"], d["Goats"]["general_by_category_kobo"]
    assert cows["feed"] > 2 * goats["feed"]
    assert goats["labour"] > 3 * cows["labour"]
    assert cows["utilities"] == goats["utilities"]
    assert m.put("/api/costs/rules", json={"rules": {"utilities": "percent"}, "percent": {}}).status_code == 403      # owner only
    cow_dept, goat_dept = d["Cows"]["id"], d["Goats"]["id"]
    assert o.put("/api/costs/rules", json={"rules": {"utilities": "percent"}, "percent": {str(cow_dept): 70, str(goat_dept): 20}}).status_code == 400   # must add to 100
    assert o.put("/api/costs/rules", json={"rules": {"utilities": "percent"}, "percent": {str(cow_dept): 70, str(goat_dept): 30}}).status_code == 200
    d = {x["name"]: x for x in m.get(f"/api/costs/overview?from={first}&to={today.isoformat()}").json()["departments"]}
    assert d["Cows"]["general_by_category_kobo"]["utilities"] == 7_000_000 and d["Goats"]["general_by_category_kobo"]["utilities"] == 3_000_000


def test_a_broiler_batch_shows_what_sold_how_much_and_the_profit(staff, catalogue):
    m, t = staff["manager"], staff["tola"]
    today = clock.local_today()
    start = (today - timedelta(days=45)).isoformat()
    b = m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 100, "chicks_cost_kobo": 5_000_000}).json()
    exp(m, 100_000, start, batch_id=b["id"], quantity_kg=500)
    m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 200})
    s = m.get(f"/api/batches/{b['id']}").json()["sales"]
    assert s["stage"] == "in stock" and s["revenue_kobo"] == 0 and s["sold_pct"] == 0 and not s["sold_out"]
    dressed = catalogue["Chicken - Dressed"]
    assert sell(t, dressed, 50).status_code == 200
    s = m.get(f"/api/batches/{b['id']}").json()["sales"]
    assert s["sold_pct"] == 25.0 and s["revenue_kobo"] == 50 * 400_000 and s["stage"] == "selling"
    assert s["profit_on_sold_kobo"] == s["revenue_kobo"] - s["cost_of_sold_kobo"] and s["margin_pct"] is not None
    assert t.get(f"/api/batches/{b['id']}").json().get("sales") is None            # cashiers never see money
    assert sell(t, dressed, 150).status_code == 200
    full = m.get(f"/api/batches/{b['id']}").json()
    assert full["sales"]["sold_out"] and full["sales"]["stage"] == "sold out"
    assert full["sales"]["revenue_kobo"] == 200 * 400_000
    assert full["sales"]["net_so_far_kobo"] == full["sales"]["revenue_kobo"] - full["total_cost_kobo"]    # nothing left: the batch's final profit
    assert abs(full["sales"]["cost_of_sold_kobo"] - full["total_cost_kobo"]) <= 2


def test_second_batch_is_sold_after_the_first_oldest_stock_first(staff, catalogue):
    m, t = staff["manager"], staff["tola"]
    today = clock.local_today()
    ids = []
    for days_ago, kg in ((60, 100), (50, 100)):
        b = m.post("/api/batches", json={"kind": "broiler", "started_on": (today - timedelta(days=days_ago)).isoformat(), "start_count": 50}).json()
        m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": kg, "closed_on": (today - timedelta(days=days_ago - 45)).isoformat()})
        ids.append(b["id"])
    dressed = catalogue["Chicken - Dressed"]
    sell(t, dressed, 120)
    a, b = (m.get(f"/api/batches/{i}").json()["sales"] for i in ids)
    assert a["sold_out"] and a["sold_pct"] == 100.0 and b["sold_pct"] == 20.0


def test_layer_flock_hens_wear_out_and_cost_per_egg_includes_only_the_part_used(staff):
    m = staff["manager"]
    today = clock.local_today()
    start = (today - timedelta(days=30)).isoformat()
    b = m.post("/api/batches", json={"kind": "layer", "started_on": start, "start_count": 100, "chicks_cost_kobo": 18_000_000, "laying_months": 18}).json()
    for i in range(3):
        m.post(f"/api/batches/{b['id']}/daily", json={"day": (today - timedelta(days=i)).isoformat(), "eggs_min": 50, "eggs_max": 30})
    s = m.get(f"/api/batches/{b['id']}").json()
    lc = s["layer_cost"]
    assert lc["hens_price_kobo"] == 18_000_000 and 0 < lc["wear_kobo"] < 18_000_000 and lc["book_value_kobo"] > 10_000_000
    assert lc["wear_kobo"] + lc["book_value_kobo"] + lc["written_off_kobo"] == 18_000_000
    assert s["cost_per_egg_kobo"] == round(lc["egg_pool_kobo"] / 240)
    assert s["cost_per_egg_kobo"] < round(s["total_cost_kobo"] / 240)              # the unused value of the hens is not charged to the eggs
    m.post(f"/api/batches/{b['id']}/deaths", json={"day": today.isoformat(), "count": 10})
    assert m.get(f"/api/batches/{b['id']}").json()["layer_cost"]["written_off_kobo"] > 0


def test_unclaimed_overhead_and_prepaid_are_visible_in_the_profit_and_loss(staff):
    m = staff["manager"]
    today = clock.local_today()
    exp(m, 5_000, today.replace(day=1).isoformat(), category="utilities")      # no animals or batches anywhere: nobody can carry it
    p = m.get(f"/api/insights/pnl?from={today.replace(day=1).isoformat()}&to={today.isoformat()}").json()
    assert p["unallocated_overhead_kobo"] == 500_000
    dp = m.get(f"/api/reports/departments?from={today.replace(day=1).isoformat()}&to={today.isoformat()}").json()
    assert dp["unallocated_kobo"] == 500_000 and dp["farm_result_kobo"] == -500_000


def test_old_batches_without_weighings_are_flagged(staff):
    m = staff["manager"]
    start = (clock.local_today() - timedelta(days=12)).isoformat()
    b = m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 50}).json()
    assert m.get(f"/api/batches/{b['id']}").json()["weights_guessed"] is True
    assert any(a["kind"] == "weigh_batch" for a in m.get("/api/attention").json())
    assert m.post(f"/api/batches/{b['id']}/samples", json={"sampled_on": clock.local_today().isoformat(), "sample_size": 10, "avg_weight_kg": 1.2}).status_code == 200
    assert m.get(f"/api/batches/{b['id']}").json()["weights_guessed"] is False


def test_a_month_of_layer_feed_is_counted_day_by_day_so_egg_cost_does_not_spike(staff):
    m = staff["manager"]
    today = clock.local_today()
    start = (today - timedelta(days=10)).isoformat()
    b = m.post("/api/batches", json={"kind": "layer", "started_on": start, "start_count": 100, "chicks_cost_kobo": 0}).json()
    m.post(f"/api/batches/{b['id']}/daily", json={"day": start, "eggs_min": 40, "eggs_max": 20})
    e = exp(m, 3_000, start, batch_id=b["id"], quantity_kg=300, category="feed")
    assert m.post(f"/api/expenses/{e['id']}/period", json={"covers_days": 30}).status_code == 200
    s = m.get(f"/api/batches/{b['id']}").json()
    assert abs(s["layer_cost"]["running_kobo"] + s["layer_cost"]["rearing_kobo"] - 3_000 * 100 * 11 // 30) <= 1      # 11 of the 30 days so far
    # broiler and fish batches still count a purchase when it is spent
    br = m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 50}).json()
    assert m.post("/api/expenses", json={"spent_on": start, "category": "feed", "amount_kobo": 1000, "batch_id": br["id"], "covers_days": 10}).status_code == 400
