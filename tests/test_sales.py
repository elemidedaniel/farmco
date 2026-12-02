from conftest import freeze, sell


def egg(staff, name="Eggs - Min"):
    return next(p for p in staff["tola"].get("/api/products").json() if p["name"] == name)


def test_cashier_never_sees_costs_manager_does(staff, catalogue):
    chicken = catalogue["Chicken - Live"]
    assert staff["manager"].put(f"/api/products/{chicken['id']}/cost", json={"cost_kobo": 200000}).status_code == 200
    assert "cost_per_base_kobo" not in staff["tola"].get("/api/products").json()[0]
    assert staff["tola"].put(f"/api/products/{chicken['id']}/cost", json={"cost_kobo": 1}).status_code == 403
    assert staff["tola"].put(f"/api/products/{chicken['id']}/price", json={"price_kobo": 1}).status_code == 403
    prod = next(p for p in staff["manager"].get("/api/products").json() if p["id"] == chicken["id"])
    assert prod["cost_per_base_kobo"] == 200000
    order = sell(staff["tola"], next(p for p in staff["tola"].get("/api/products").json() if p["id"] == chicken["id"]), 2).json()
    assert "unit_cost_kobo" not in order["items"][0]
    assert staff["manager"].get(f"/api/orders/{order['id']}").json()["items"][0]["unit_cost_kobo"] == 200000
    for path in ("/api/reports/overview", "/api/reports/products", "/api/reports/months", "/api/reports/daily-close", "/api/settings", "/api/price-log"):
        assert staff["tola"].get(path).status_code == 403, path


def test_egg_crate_order_total_and_whole_crates_only(staff):
    min_eggs = egg(staff)
    r = sell(staff["tola"], min_eggs, 2)
    assert r.status_code == 200 and r.json()["total_kobo"] == 900000            # 2 crates x 30 eggs x N150
    assert r.json()["number"].startswith("FC-") and r.json()["items"][0]["quantity"] == 2
    half = staff["tola"].post("/api/orders", json={"items": [{"product_id": min_eggs["id"], "quantity": 1.5}], "payments": [{"method": "cash", "amount_kobo": 675000}]})
    assert half.status_code == 400 and "whole" in half.json()["detail"]


def test_kg_products_take_decimals_and_unpriced_cannot_be_sold(staff, catalogue):
    r = sell(staff["tola"], catalogue["Goat"], 2.5)
    assert r.status_code == 200 and r.json()["total_kobo"] == 875000
    prods = {p["name"]: p for p in staff["tola"].get("/api/products").json()}
    staff["owner"].post("/api/products", json={"name": "Honey", "category": "other", "sale_unit": "bottle", "allow_fraction": False})
    honey = next(p for p in staff["tola"].get("/api/products").json() if p["name"] == "Honey")
    bad = staff["tola"].post("/api/orders", json={"items": [{"product_id": honey["id"], "quantity": 1}], "payments": [{"method": "cash", "amount_kobo": 100}]})
    assert bad.status_code == 400 and "no price" in bad.json()["detail"]


def test_no_credit_sales_payments_must_match(staff):
    e = egg(staff)
    item = [{"product_id": e["id"], "quantity": 1}]
    t = staff["tola"]
    assert t.post("/api/orders", json={"items": item, "payments": []}).status_code == 400
    assert t.post("/api/orders", json={"items": item, "payments": [{"method": "cash", "amount_kobo": 100000}]}).status_code == 400
    assert t.post("/api/orders", json={"items": item, "payments": [{"method": "cash", "amount_kobo": 500000}]}).status_code == 400
    assert t.post("/api/orders", json={"items": item, "payments": [{"method": "deposit", "amount_kobo": 450000}]}).status_code == 400
    assert t.post("/api/orders", json={"items": item, "payments": [{"method": "credit", "amount_kobo": 450000}]}).status_code == 400
    split = t.post("/api/orders", json={"items": item, "payments": [{"method": "cash", "amount_kobo": 200000}, {"method": "transfer", "amount_kobo": 250000}]})
    assert split.status_code == 200 and len(split.json()["payments"]) == 2
    assert t.post("/api/orders", json={"items": [], "payments": []}).status_code == 400


def test_double_click_never_sells_twice(staff):
    body = {"uuid": "11111111-1111-1111-1111-111111111111", "items": [{"product_id": egg(staff)["id"], "quantity": 1}], "payments": [{"method": "cash", "amount_kobo": 450000}]}
    a, b = staff["tola"].post("/api/orders", json=body), staff["tola"].post("/api/orders", json=body)
    assert a.json()["id"] == b.json()["id"]
    assert len(staff["tola"].get("/api/orders").json()) == 1


def test_old_orders_keep_their_price_when_prices_change(staff, catalogue, monkeypatch):
    freeze(monkeypatch, "2026-12-05T09:00:00")
    first = sell(staff["tola"], catalogue["Cow"], 100).json()
    freeze(monkeypatch, "2026-12-05T10:00:00")
    r = staff["manager"].put(f"/api/products/{catalogue['Cow']['id']}/price", json={"price_kobo": 300000, "reason": "feed cost"})
    assert r.json()["price_per_base_kobo"] == 300000
    assert staff["tola"].get(f"/api/orders/{first['id']}").json()["total_kobo"] == 25000000
    log = staff["manager"].get("/api/price-log").json()
    assert log[0]["product"] == "Cow" and log[0]["old_kobo"] == 250000 and log[0]["new_kobo"] == 300000 and log[0]["by"] == "Musa Manager"


def test_large_price_change_alerts_the_owner(staff, catalogue):
    pid = catalogue["Chicken - Live"]["id"]
    staff["manager"].put(f"/api/products/{pid}/price", json={"price_kobo": 310000})      # +3%: no alert
    assert staff["owner"].get("/api/alerts").json() == []
    staff["manager"].put(f"/api/products/{pid}/price", json={"price_kobo": 450000})      # +45%: alert
    alerts = staff["owner"].get("/api/alerts").json()
    assert len(alerts) == 1 and "Chicken - Live" in alerts[0]["message"] and "Musa Manager" in alerts[0]["message"]
    staff["owner"].post("/api/alerts/read")
    assert staff["owner"].get("/api/alerts").json() == []


def test_void_needs_manager_approval_and_is_audited(staff):
    t = staff["tola"]
    order = sell(t, egg(staff), 1).json()
    assert t.post(f"/api/orders/{order['id']}/void", json={"reason": "wrong item"}).status_code == 403
    assert t.post(f"/api/orders/{order['id']}/void", json={"reason": "wrong item", "approver_username": "bisi", "approver_pin": "9999"}).status_code == 403
    assert t.post(f"/api/orders/{order['id']}/void", json={"reason": "wrong item", "approver_username": "mgr", "approver_pin": "0000"}).status_code == 403
    assert staff["bisi"].post(f"/api/orders/{order['id']}/void", json={"reason": "x"}).status_code == 403   # not her order
    ok = t.post(f"/api/orders/{order['id']}/void", json={"reason": "wrong item", "approver_username": "mgr", "approver_pin": "9999"})
    assert ok.status_code == 200 and ok.json()["status"] == "void"
    assert t.post(f"/api/orders/{order['id']}/void", json={"reason": "again", "approver_username": "mgr", "approver_pin": "9999"}).status_code == 400
    # the order is still in the database (never deleted) and no longer counts in sales
    assert staff["manager"].get(f"/api/orders/{order['id']}").json()["status"] == "void"
    assert staff["manager"].get("/api/reports/overview").json()["revenue_kobo"] == 0


def test_cashiers_see_only_their_own_orders_today(staff):
    sell(staff["tola"], egg(staff), 1)
    sell(staff["bisi"], egg(staff, "Eggs - Max"), 1)
    assert [o["cashier"] for o in staff["tola"].get("/api/orders").json()] == ["Tola Cashier"]
    assert len(staff["manager"].get("/api/orders").json()) == 2
    other = staff["manager"].get("/api/orders").json()
    bisi_order = next(o for o in other if o["cashier"] == "Bisi Cashier")
    assert staff["tola"].get(f"/api/orders/{bisi_order['id']}").status_code == 403
    assert staff["tola"].get("/api/orders?day=2020-01-01").status_code == 403


def test_shift_close_records_variance(staff):
    t = staff["tola"]
    sell(t, egg(staff), 2, method="cash")        # 900,000
    sell(t, egg(staff, "Eggs - Max"), 1, method="transfer")
    shift = t.get("/api/shifts/current").json()
    assert shift["orders"] == 2 and shift["payments_kobo"]["cash"] == 900000 and shift["expected_cash_kobo"] == 900000
    closed = t.post("/api/shifts/close", json={"counted_cash_kobo": 890000, "note": "N100 short"}).json()
    assert closed["variance_kobo"] == -10000 and closed["closed_at"]
    assert t.post("/api/shifts/close", json={"counted_cash_kobo": 1}).status_code == 400
    sell(t, egg(staff), 1)   # a new shift opens by itself on the next sale
    assert t.get("/api/shifts/current").json()["id"] != closed["id"]


def test_receipt_is_printable_and_escapes_text(staff):
    t = staff["tola"]
    cust = t.post("/api/customers", json={"name": "<b>Bad</b> Name", "phone": "0803"}).json()
    order = sell(t, egg(staff), 1, customer_id=cust["id"]).json()
    html = t.get(f"/receipt/order/{order['id']}").text
    assert order["number"] in html and "₦4,500" in html and "&lt;b&gt;Bad" in html and "<b>Bad</b>" not in html
    assert "window.print" in t.get(f"/receipt/order/{order['id']}?print=1").text
