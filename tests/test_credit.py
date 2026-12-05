from conftest import freeze, sell


def _cust(owner, name="Mama Put", limit=500_000_00):
    c = owner.post("/api/customers", json={"name": name, "phone": "0803", "segment": "restaurant"}).json()
    r = owner.put(f"/api/customers/{c['id']}/credit", json={"credit_limit_kobo": limit})
    assert r.status_code == 200, r.text
    return c


def _credit_sale(client, prod, qty, cust, paid=0):
    total = prod["price_per_sale_unit_kobo"] * qty
    pays = [{"method": "cash", "amount_kobo": paid}] if paid else []
    return client.post("/api/orders", json={"customer_id": cust["id"], "items": [{"product_id": prod["id"], "quantity": qty}], "payments": pays}), total


def test_no_credit_without_limit_or_customer(catalogue, staff):
    t, p = staff["tola"], catalogue["Chicken - Dressed"]
    c = staff["owner"].post("/api/customers", json={"name": "Walk Ron"}).json()
    r, _ = _credit_sale(t, p, 2, c)
    assert r.status_code == 400 and "not allowed to buy on credit" in r.json()["detail"]
    r = t.post("/api/orders", json={"items": [{"product_id": p["id"], "quantity": 1}], "payments": []})
    assert r.status_code == 400 and "customer" in r.json()["detail"].lower()
    r = t.post("/api/orders", json={"items": [{"product_id": p["id"], "quantity": 1}], "payments": [{"method": "cash", "amount_kobo": 10**9}]})
    assert r.status_code == 400


def test_credit_sale_part_payment_and_receipt(catalogue, staff):
    owner, t, p = staff["owner"], staff["tola"], catalogue["Chicken - Dressed"]
    c = _cust(owner)
    r, total = _credit_sale(t, p, 5, c, paid=5_000_00)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["paid_kobo"] == 5_000_00 and o["owing_kobo"] == total - 5_000_00
    assert "STILL OWING" in t.get(f"/receipt/order/{o['id']}").text
    ag = owner.get("/api/credit/owing").json()
    assert ag["total_kobo"] == total - 5_000_00 and ag["customers"][0]["name"] == "Mama Put"
    got = t.get("/api/customers?q=Mama").json()[0]
    assert got["owing_kobo"] == total - 5_000_00
    # the cashier's till only has the cash really taken
    s = t.get("/api/shifts/current").json()
    assert s["money_in_kobo"]["cash"] == 5_000_00


def test_receive_payments_oldest_first_and_limits(catalogue, staff):
    owner, t, b, p = staff["owner"], staff["tola"], staff["bisi"], catalogue["Chicken - Dressed"]
    c = _cust(owner, limit=100_000_00)
    r1, tot1 = _credit_sale(t, p, 3, c)
    r2, tot2 = _credit_sale(t, p, 2, c)
    assert r1.status_code == r2.status_code == 200
    r = b.post(f"/api/customers/{c['id']}/payments", json={"amount_kobo": tot1 + 1000_00, "method": "transfer"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"][0]["still_owing_kobo"] == 0 and body["applied"][1]["amount_kobo"] == 1000_00
    assert body["owing_kobo"] == tot2 - 1000_00
    over = b.post(f"/api/customers/{c['id']}/payments", json={"amount_kobo": 10**9, "method": "cash"})
    assert over.status_code == 400 and "more than" in over.json()["detail"]
    # the money lands in the till of whoever received it
    assert b.get("/api/shifts/current").json()["money_in_kobo"]["transfer"] == tot1 + 1000_00
    # credit limit stops a big sale
    big, _ = _credit_sale(t, p, 40, c)
    assert big.status_code == 400 and "credit limit" in big.json()["detail"]
    assert t.put(f"/api/customers/{c['id']}/credit", json={"credit_limit_kobo": 1}).status_code == 403


def test_overdue_blocks_more_credit_and_alerts(catalogue, staff, monkeypatch):
    owner, t, p = staff["owner"], staff["tola"], catalogue["Chicken - Dressed"]
    c = _cust(owner)
    freeze(monkeypatch, "2026-03-01T09:00:00")
    r, _ = _credit_sale(t, p, 2, c)
    assert r.status_code == 200, r.text
    freeze(monkeypatch, "2026-03-20T09:00:00")
    ag = owner.get("/api/credit/owing").json()
    assert ag["overdue_kobo"] > 0 and ag["customers"][0]["oldest_days"] == 19
    r, _ = _credit_sale(t, p, 1, c)
    assert r.status_code == 400 and "overdue" in r.json()["detail"]
    assert any(a["kind"] == "overdue_debt" for a in owner.get("/api/attention").json())
    pnl = owner.get("/api/insights/pnl?from=2026-03-01&to=2026-03-20").json()
    assert pnl["owed_by_customers_kobo"] == ag["total_kobo"]
    # paying it clears the debt and credit works again
    st = owner.get(f"/api/customers/{c['id']}/statement").json()
    owner.post(f"/api/customers/{c['id']}/payments", json={"amount_kobo": st["owing_kobo"], "method": "cash"})
    r, _ = _credit_sale(t, p, 1, c)
    assert r.status_code == 200


def test_daily_close_counts_collections_on_the_day_paid(catalogue, staff, monkeypatch):
    owner, t, p = staff["owner"], staff["tola"], catalogue["Chicken - Dressed"]
    c = _cust(owner)
    freeze(monkeypatch, "2026-03-01T09:00:00")
    _, total = _credit_sale(t, p, 2, c)
    freeze(monkeypatch, "2026-03-03T09:00:00")
    t.post(f"/api/customers/{c['id']}/payments", json={"amount_kobo": total, "method": "cash"})
    d1 = owner.get("/api/reports/daily-close?day=2026-03-01").json()
    d3 = owner.get("/api/reports/daily-close?day=2026-03-03").json()
    assert d1["credit_given_kobo"] == total and d1["money_in_kobo"].get("cash", 0) == 0
    assert d3["money_in_kobo"]["cash"] == total
