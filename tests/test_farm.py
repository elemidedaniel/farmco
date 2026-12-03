"""Phase 3: departments, broiler / fish / layer batches, daily eggs, general costs, automatic cost."""
from datetime import timedelta

from app import clock


def prod(m, name):
    return [p for p in m.get("/api/products").json() if p["name"] == name][0]


def exp(m, amount_naira, on, **kw):
    r = m.post("/api/expenses", json={"spent_on": on, "category": kw.pop("category", "feed"), "amount_kobo": amount_naira * 100, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_broiler_batch_mortality_closing_weight_stock_and_auto_cost(staff):
    m, t = staff["manager"], staff["tola"]
    today = clock.local_today()
    start = (today - timedelta(days=45)).isoformat()
    b = m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 1000, "chicks_cost_kobo": 50000000}).json()
    assert b["serial"] == "BRL-0001" and b["name"] == "BRL-0001"
    assert m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 10}).json()["serial"] == "BRL-0002"
    exp(m, 1_000_000, start, batch_id=b["id"], quantity_kg=4000)                       # feed
    exp(m, 100_000, start, batch_id=b["id"], category="vet")                           # medicine
    exp(m, 150_000, start, batch_id=b["id"], category="sorting")                       # sorting and packaging
    assert t.post(f"/api/batches/{b['id']}/deaths", json={"day": start, "count": 80, "cause": "heat"}).status_code == 200   # staff can record deaths
    assert m.post(f"/api/batches/{b['id']}/deaths", json={"day": start, "count": 5000}).status_code == 400
    s = m.get(f"/api/batches/{b['id']}").json()
    assert s["deaths"] == 80 and s["alive"] == 920 and s["mortality_pct"] == 8.0
    assert t.get(f"/api/batches/{b['id']}").json().get("total_cost_kobo") is None      # cashiers never see money
    assert t.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 2300}).status_code == 403
    assert m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 0}).status_code == 422
    dressed = prod(m, "Chicken - Dressed")
    before = [r for r in m.get("/api/stock").json() if r["name"] == "Chicken - Dressed"][0]["on_hand"]
    c = m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 2300}).json()
    assert c["status"] == "closed" and c["closed_count"] == 920 and c["avg_weight_kg"] == 2.5
    after = [r for r in m.get("/api/stock").json() if r["name"] == "Chicken - Dressed"][0]["on_hand"]
    assert after - before == 2300                                                       # birds join stock only when the batch closes
    assert c["total_cost_kobo"] >= 50_000_000 + 1_250_000 * 100 // 100 * 1 - 1          # chicks + feed + medicine + packaging, plus shared costs
    assert c["cost_per_kg_kobo"] == round(c["total_cost_kobo"] * 1000 / 2300000)
    assert c["mortality_cost_kobo"] > 0 and c["fcr"] == round(4000 / 2300, 2)
    assert m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 10}).status_code == 400
    cost = [p for p in m.get("/api/products").json() if p["name"] == "Chicken - Dressed"][0]["cost_per_base_kobo"]
    assert cost == c["cost_per_kg_kobo"]                                                # cost updated automatically
    assert dressed["id"]


def test_several_batches_open_at_once_and_live_weight_needs_a_yield(staff):
    m = staff["manager"]
    start = (clock.local_today() - timedelta(days=10)).isoformat()
    a = m.post("/api/batches", json={"kind": "broiler", "started_on": start, "start_count": 100}).json()
    b = m.post("/api/batches", json={"kind": "fish", "started_on": start, "start_count": 100}).json()
    assert {x["serial"] for x in m.get("/api/batches").json()} == {a["serial"], b["serial"]} and b["serial"] == "FSH-0001"
    assert m.post(f"/api/batches/{a['id']}/close", json={"weight_kg": 300, "weight_basis": "live"}).status_code == 400
    r = m.post(f"/api/batches/{a['id']}/close", json={"weight_kg": 300, "weight_basis": "live", "yield_pct": 70})
    assert r.status_code == 200 and r.json()["closed_weight_kg"] == 210
    assert m.get(f"/api/batches/{b['id']}").json()["status"] == "open"


def test_layers_daily_eggs_update_stock_and_layers_are_only_sold_when_put_up_for_sale(staff):
    m, t = staff["manager"], staff["tola"]
    today = clock.local_today()
    start = (today - timedelta(days=30)).isoformat()
    b = m.post("/api/batches", json={"kind": "layer", "started_on": start, "start_count": 500, "chicks_cost_kobo": 10_000_000}).json()
    assert b["serial"] == "LYR-0001"
    eggs = lambda n: [r for r in m.get("/api/stock").json() if r["name"] == n][0]["on_hand"]
    base = eggs("Eggs - Min")
    r = t.post(f"/api/batches/{b['id']}/daily", json={"day": today.isoformat(), "eggs_min": 200, "eggs_max": 150, "broken": 3, "deaths": 2})
    assert r.status_code == 200, r.text
    assert eggs("Eggs - Min") - base == 200 and eggs("Eggs - Max") == 150
    assert m.get(f"/api/batches/{b['id']}").json()["alive"] == 498
    t.post(f"/api/batches/{b['id']}/daily", json={"day": today.isoformat(), "eggs_min": 180, "eggs_max": 150, "broken": 3, "deaths": 2})   # same day again = a correction
    assert eggs("Eggs - Min") - base == 180
    assert t.post(f"/api/batches/{b['id']}/daily", json={"day": (today + timedelta(days=1)).isoformat(), "eggs_min": 1}).status_code == 400
    s = m.get(f"/api/batches/{b['id']}").json()
    assert s["eggs_total"] == 330 and s["cost_per_egg_kobo"] > 0 and s["today_recorded"] is True
    cost = [p for p in m.get("/api/products").json() if p["name"] == "Eggs - Min"][0]["cost_per_base_kobo"]
    assert cost == s["cost_per_egg_kobo"]
    assert m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 800}).status_code == 400          # not up for sale yet
    assert t.post(f"/api/batches/{b['id']}/for-sale", json={"for_sale": True}).status_code == 403
    assert m.post(f"/api/batches/{b['id']}/for-sale", json={"for_sale": True}).status_code == 200
    assert m.post(f"/api/batches/{b['id']}/close", json={"weight_kg": 800}).status_code == 200
    assert [r for r in m.get("/api/stock").json() if r["name"] == "Layer - Dressed"][0]["on_hand"] == 800
    assert t.post(f"/api/batches/{b['id']}/daily", json={"day": today.isoformat(), "eggs_min": 1}).status_code == 400   # closed


def test_general_costs_are_shared_across_departments_by_weight(staff, livestock):
    m = staff["manager"]
    today = clock.local_today()
    cow, goat = livestock["Cow"], livestock["Goat"]
    for prd, kg in ((cow, 300), (goat, 100)):
        r = m.post("/api/animals", json={"product_id": prd["id"], "sex": "male", "source": "bought", "acquired_on": (today - timedelta(days=5)).isoformat(),
                                         "purchase_cost_kobo": 100000, "weight_kg": kg})
        assert r.status_code == 200, r.text
    exp(m, 400_000, today.replace(day=1).isoformat(), category="utilities")            # electricity: no department, no animal = general
    ov = m.get(f"/api/costs/overview?from={today.replace(day=1).isoformat()}&to={today.isoformat()}").json()
    assert ov["general_total_kobo"] == 40_000_000
    d = {x["name"]: x for x in ov["departments"]}
    assert d["Cows"]["general_share_kobo"] + d["Goats"]["general_share_kobo"] == 40_000_000 - ov["general_not_shared_kobo"]
    assert d["Cows"]["general_share_kobo"] > 2.9 * d["Goats"]["general_share_kobo"]
    assert m.post("/api/costs/refresh").status_code == 200


def test_livestock_stock_is_counted_in_heads(staff, livestock):
    m = staff["manager"]
    r = m.post("/api/animals", json={"product_id": livestock["Cow"]["id"], "sex": "male", "source": "bought", "acquired_on": clock.local_today().isoformat(), "weight_kg": 300})
    assert r.status_code == 200
    row = [x for x in m.get("/api/stock").json() if x["name"] == "Cow"][0]
    assert row["base_unit"] == "head" and row["on_hand"] == 1 and row["on_farm"] == 1
