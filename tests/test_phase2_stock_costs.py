from datetime import timedelta

from conftest import freeze, sell
from app import clock


def pid(catalogue, name):
    return catalogue[name]["id"]


# ---------------------------------------------------------------- stock follows sales
def test_sales_move_stock_and_voids_return_it(staff, catalogue):
    m, eggs = staff["manager"], catalogue["Eggs - Min"]
    assert m.post("/api/stock/count", json={"product_id": eggs["id"], "counted": 300}).json()["difference"] == 300
    order = sell(staff["tola"], eggs, 2).json()                     # 2 crates = 60 eggs
    level = {r["name"]: r for r in m.get("/api/stock").json()}["Eggs - Min"]
    assert level["on_hand"] == 240 and level["on_hand_sale_units"] == 8
    assert m.post(f"/api/orders/{order['id']}/void", json={"reason": "wrong customer"}).status_code == 200
    assert {r["name"]: r for r in m.get("/api/stock").json()}["Eggs - Min"]["on_hand"] == 300
    kinds = [x["kind"] for x in m.get(f"/api/stock/movements?product_id={eggs['id']}").json()]
    assert {"count_adjust", "sold", "void_return"} <= set(kinds)


def test_stock_count_records_the_difference_not_an_overwrite(staff, catalogue):
    m, goat = staff["manager"], catalogue["Goat"]
    m.post("/api/stock/count", json={"product_id": goat["id"], "counted": 50})
    sell(staff["tola"], goat, 8)
    r = m.post("/api/stock/count", json={"product_id": goat["id"], "counted": 39}).json()   # system says 42; 3 kg are missing
    assert r["difference"] == -3 and r["on_hand"] == 39
    assert m.post("/api/stock/count", json={"product_id": goat["id"], "counted": 39}).json()["adjusted"] is False
    assert m.post("/api/stock/count", json={"product_id": goat["id"], "counted": -1}).status_code == 422


def test_selling_more_than_the_system_thinks_is_allowed_but_flagged(staff, catalogue):
    assert sell(staff["tola"], catalogue["Cow"], 10).status_code == 200      # a cashier is never blocked by stock errors
    cow = {r["name"]: r for r in staff["manager"].get("/api/stock").json()}["Cow"]
    assert cow["negative"] is True
    assert any("Cow" in a["message"] and "stock count" in a["message"] for a in staff["manager"].get("/api/attention").json())


def test_losses_and_production_are_recorded_and_summarised(staff, catalogue):
    m, eggs = staff["manager"], catalogue["Eggs - Min"]
    assert m.post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "produced", "quantity": 600}).status_code == 200
    assert m.post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "loss_broken", "quantity": 12, "note": "dropped tray"}).status_code == 200
    sell(staff["tola"], eggs, 2)
    assert m.post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "magic", "quantity": 1}).status_code == 400
    assert staff["tola"].post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "produced", "quantity": 5}).status_code == 403
    today = clock.local_today().isoformat()
    row = next(r for r in m.get(f"/api/stock/losses?from={today}&to={today}").json()["rows"] if r["product"] == "Eggs - Min")
    assert row["produced"] == 600 and row["sold"] == 60 and row["lost"]["loss_broken"] == 12 and row["lost_total"] == 12
    assert {r["name"]: r for r in m.get("/api/stock").json()}["Eggs - Min"]["on_hand"] == 528


def test_batch_must_match_the_product_family(staff, catalogue):
    m = staff["manager"]
    b = m.post("/api/batches", json={"kind": "layer", "name": "Layers A", "started_on": "2026-01-01", "start_count": 500}).json()
    assert m.post("/api/stock/movements", json={"product_id": pid(catalogue, "Cow"), "kind": "produced", "quantity": 5, "batch_id": b["id"]}).status_code == 400
    assert m.post("/api/batches", json={"kind": "unicorn", "started_on": "2026-01-01", "start_count": 5}).status_code == 400
    assert m.post("/api/batches", json={"kind": "layer", "name": "Layers A", "started_on": "2026-01-01", "start_count": 5}).status_code == 400   # name already used


# ---------------------------------------------------------------- freshness
def test_oldest_eggs_are_used_first_and_old_lots_are_flagged(staff, catalogue):
    m, eggs = staff["manager"], catalogue["Eggs - Min"]
    m.patch(f"/api/products/{eggs['id']}/stock-settings", json={"shelf_life_days": 5})
    today = clock.local_today()
    m.post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "produced", "quantity": 90, "lot_date": (today - timedelta(days=6)).isoformat()})
    m.post("/api/stock/movements", json={"product_id": eggs["id"], "kind": "produced", "quantity": 60, "lot_date": today.isoformat()})
    sell(staff["tola"], eggs, 1)                                              # 30 eggs leave, taken from the oldest lot
    lots = {r["name"]: r for r in m.get("/api/stock").json()}["Eggs - Min"]["lots"]
    assert [(l["quantity"], l["age_days"], l["expired"]) for l in lots] == [(60, 6, True), (60, 0, False)]
    msgs = [a["message"] for a in m.get("/api/attention").json()]
    assert any("Eggs - Min" in x and "6 days old" in x for x in msgs)


def test_low_stock_alert_level(staff, catalogue):
    m, goat = staff["manager"], catalogue["Goat"]
    m.post("/api/stock/count", json={"product_id": goat["id"], "counted": 20})
    m.patch(f"/api/products/{goat['id']}/stock-settings", json={"low_stock": 15})
    assert not {r["name"]: r for r in m.get("/api/stock").json()}["Goat"]["low"]
    sell(staff["tola"], goat, 8)
    assert {r["name"]: r for r in m.get("/api/stock").json()}["Goat"]["low"]
    assert any("only 12 kg left" in a["message"] for a in m.get("/api/attention").json())


# ---------------------------------------------------------------- dressing and yield
def test_dressing_moves_stock_and_reports_yield_and_break_even(staff, catalogue):
    m = staff["manager"]
    live, dressed = catalogue["Chicken - Live"], catalogue["Chicken - Dressed"]
    m.post("/api/stock/count", json={"product_id": live["id"], "counted": 100})
    r = m.post("/api/stock/dress", json={"from_product_id": live["id"], "to_product_id": dressed["id"], "from_qty": 40, "to_qty": 30})
    assert r.status_code == 200 and r.json()["yield_pct"] == 75 and r.json()["lost"] == 10
    levels = {x["name"]: x for x in m.get("/api/stock").json()}
    assert levels["Chicken - Live"]["on_hand"] == 60 and levels["Chicken - Dressed"]["on_hand"] == 30
    rep = m.get("/api/insights/yield").json()["rows"][0]
    assert rep["yield_pct"] == 75 and rep["lost_qty"] == 10 and rep["runs"] == 1
    # live N3,000/kg at 75% yield means dressed must sell for at least N4,000/kg; it is exactly N4,000
    assert rep["breakeven_dressed_price_kobo"] == 400000 and rep["covers_weight_loss"] is True
    m.put(f"/api/products/{dressed['id']}/price", json={"price_kobo": 380000})
    assert m.get("/api/insights/yield").json()["rows"][0]["covers_weight_loss"] is False
    bad = [({"from_product_id": live["id"], "to_product_id": live["id"], "from_qty": 5, "to_qty": 4}),
           ({"from_product_id": live["id"], "to_product_id": dressed["id"], "from_qty": 5, "to_qty": 6}),
           ({"from_product_id": live["id"], "to_product_id": catalogue["Cow"]["id"], "from_qty": 5, "to_qty": 4})]
    assert [m.post("/api/stock/dress", json=b).status_code for b in bad] == [400, 400, 400]


# ---------------------------------------------------------------- expenses, batches, costs
def test_expenses_validate_void_and_never_disappear(staff, catalogue):
    m = staff["manager"]
    ok = m.post("/api/expenses", json={"spent_on": clock.local_today().isoformat(), "category": "feed", "amount_kobo": 500000, "supplier": "Agro Mart", "description": "20 bags"}).json()
    future = (clock.local_today() + timedelta(days=2)).isoformat()
    assert m.post("/api/expenses", json={"spent_on": future, "category": "feed", "amount_kobo": 1}).status_code == 400
    assert m.post("/api/expenses", json={"spent_on": "2026-01-01", "category": "sweets", "amount_kobo": 1}).status_code == 400
    assert m.post("/api/expenses", json={"spent_on": "2026-01-01", "category": "feed", "amount_kobo": 0}).status_code == 422
    assert staff["tola"].post("/api/expenses", json={"spent_on": "2026-01-01", "category": "feed", "amount_kobo": 5}).status_code == 403
    assert m.post(f"/api/expenses/{ok['id']}/void", json={"reason": "x"}).status_code == 400
    assert m.post(f"/api/expenses/{ok['id']}/void", json={"reason": "typed twice"}).status_code == 200
    assert m.post(f"/api/expenses/{ok['id']}/void", json={"reason": "again please"}).status_code == 400
    listing = m.get("/api/expenses").json()
    assert listing["total_kobo"] == 0 and listing["expenses"][0]["voided"] is True        # kept, but not counted
