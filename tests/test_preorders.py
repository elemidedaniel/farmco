import pytest
from conftest import freeze, sell


@pytest.fixture()
def pre(staff, catalogue, monkeypatch):
    """A pre-order for 20 kg of live chicken at N3,000/kg (N60,000), picked up 2026-12-10 10:00 Lagos, N20,000 deposit in cash."""
    freeze(monkeypatch, "2026-12-05T08:00:00")
    body = {
        "customer_name": "Chief Okoro", "customer_phone": "08031234567", "pickup_at": "2026-12-10T10:00:00",
        "items": [{"product_id": catalogue["Chicken - Live"]["id"], "quantity": 20}],
        "deposit": {"amount_kobo": 2000000, "method": "cash"},
    }
    r = staff["tola"].post("/api/preorders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def collect(client, pre, **body):
    return client.post(f"/api/preorders/{pre['id']}/collect", json=body)


def test_preorder_records_deposit_as_held_not_revenue(staff, pre):
    assert pre["estimated_total_kobo"] == 6000000 and pre["deposit_held_kobo"] == 2000000
    assert pre["state"] == "waiting" and pre["status"] == "open" and pre["number"].startswith("PO-")
    ov = staff["manager"].get("/api/reports/overview").json()
    assert ov["revenue_kobo"] == 0 and ov["deposits_held_kobo"] == 2000000
    # the cash deposit is in the cashier's drawer, so it counts towards the shift's expected cash
    shift = staff["tola"].get("/api/shifts/current").json()
    assert shift["deposits_taken_kobo"]["cash"] == 2000000 and shift["expected_cash_kobo"] == 2000000


def test_cancelling_a_preorder_keeps_the_fee_and_refunds_the_rest(staff, pre):
    t, m = staff["tola"], staff["manager"]
    assert t.post(f"/api/preorders/{pre['id']}/cancel", json={"reason": "changed mind"}).status_code == 403          # cashiers cannot
    assert m.post(f"/api/preorders/{pre['id']}/cancel", json={"reason": ""}).status_code == 400
    r = m.post(f"/api/preorders/{pre['id']}/cancel", json={"reason": "customer travelled", "refund_method": "cash"})
    assert r.status_code == 200, r.text
    assert r.json()["fee_kobo"] == 200000 and r.json()["refund_kobo"] == 1800000          # 10% of N20,000 kept
    assert r.json()["preorder"]["status"] == "cancelled"
    assert m.post(f"/api/preorders/{pre['id']}/cancel", json={"reason": "again"}).status_code == 400
    assert m.post(f"/api/preorders/{pre['id']}/collect", json={}).status_code == 400
    assert m.get("/api/reports/overview").json()["deposits_held_kobo"] == 0
    assert [p["number"] for p in m.get("/api/preorders?status=cancelled").json()] == [pre["number"]]
    assert m.get("/api/preorders?status=open").json() == []
    # the refund came out of the drawer
    assert t.get("/api/shifts/current").json()["expected_cash_kobo"] == 200000
    assert "cannot be cancelled for free" in m.get("/api/auth/me").json()["preorder_terms"]


def test_collect_on_time_applies_deposit_and_charges_no_fee(staff, pre, monkeypatch):
    freeze(monkeypatch, "2026-12-10T09:00:00")   # 10:00 Lagos = 09:00 UTC: exactly pickup time
    quote = staff["tola"].post(f"/api/preorders/{pre['id']}/quote", json={}).json()
    assert quote["late_days"] == 0 and quote["total_kobo"] == 6000000 and quote["balance_kobo"] == 4000000
    r = collect(staff["tola"], pre, payments=[{"method": "transfer", "amount_kobo": 4000000}])
    assert r.status_code == 200, r.text
    order = r.json()
    assert order["channel"] == "preorder" and order["total_kobo"] == 6000000 and order["late_fee_kobo"] == 0
    assert sorted((p["method"], p["amount_kobo"]) for p in order["payments"]) == [("deposit", 2000000), ("transfer", 4000000)]
    assert staff["manager"].get("/api/reports/overview?from=2026-12-01&to=2026-12-31").json()["revenue_kobo"] == 6000000
    assert staff["manager"].get("/api/reports/overview?from=2026-12-01&to=2026-12-31").json()["deposits_held_kobo"] == 0
    assert collect(staff["tola"], pre, payments=[]).status_code == 400    # cannot be collected twice
    assert staff["tola"].get(f"/api/preorders/{pre['id']}").json()["status"] == "collected"
    # a collected pre-order sale cannot be voided either
    assert staff["manager"].post(f"/api/orders/{order['id']}/void", json={"reason": "oops"}).status_code == 400


def test_one_percent_a_day_after_24_hours(staff, pre, monkeypatch):
    # pickup 10 Dec 10:00 Lagos. Held until 11 Dec 10:00. Collected 13 Dec 12:00 Lagos = 2 days and 2 hours late -> 3 started days
    freeze(monkeypatch, "2026-12-11T09:00:00")
    assert staff["tola"].get(f"/api/preorders/{pre['id']}").json()["late_days"] == 0 and staff["tola"].get(f"/api/preorders/{pre['id']}").json()["state"] == "ready"
    freeze(monkeypatch, "2026-12-11T09:00:01")
    assert staff["tola"].get(f"/api/preorders/{pre['id']}").json()["late_days"] == 1
    freeze(monkeypatch, "2026-12-13T11:00:00")
    view = staff["tola"].get(f"/api/preorders/{pre['id']}").json()
    assert view["state"] == "late" and view["late_days"] == 3 and view["late_fee_kobo"] == 180000     # 3 x 1% of N60,000
    quote = staff["tola"].post(f"/api/preorders/{pre['id']}/quote", json={}).json()
    assert quote["total_kobo"] == 6180000 and quote["balance_kobo"] == 4180000
    wrong = collect(staff["tola"], pre, payments=[{"method": "cash", "amount_kobo": 4000000}])
    assert wrong.status_code == 400
    order = collect(staff["tola"], pre, payments=[{"method": "cash", "amount_kobo": 4180000}]).json()
    assert order["late_fee_kobo"] == 180000 and order["total_kobo"] == 6180000
    ov = staff["manager"].get("/api/reports/overview?from=2026-12-01&to=2026-12-31").json()
    assert ov["revenue_kobo"] == 6000000 and ov["late_fees_kobo"] == 180000    # the fee is not product revenue


def test_only_manager_or_owner_can_waive_the_late_fee(staff, pre, monkeypatch):
    freeze(monkeypatch, "2026-12-13T11:00:00")
    pay = [{"method": "cash", "amount_kobo": 4000000}]
    assert collect(staff["tola"], pre, payments=pay, waive_late_fee=True, waive_reason="regular customer").status_code == 403
    assert collect(staff["manager"], pre, payments=pay, waive_late_fee=True, waive_reason="").status_code == 400
    ok = collect(staff["manager"], pre, payments=pay, waive_late_fee=True, waive_reason="Roads were blocked")
    assert ok.status_code == 200 and ok.json()["late_fee_kobo"] == 0


def test_final_weight_sets_the_final_price(staff, pre, monkeypatch):
    freeze(monkeypatch, "2026-12-10T09:30:00")
    item_id = pre["items"][0]["id"]
    quote = staff["tola"].post(f"/api/preorders/{pre['id']}/quote", json={"items": [{"item_id": item_id, "quantity": 22.5}]}).json()
    assert quote["subtotal_kobo"] == 6750000 and quote["balance_kobo"] == 4750000
    r = collect(staff["tola"], pre, items=[{"item_id": item_id, "quantity": 22.5}], payments=[{"method": "pos", "amount_kobo": 4750000}])
    assert r.status_code == 200 and r.json()["items"][0]["quantity"] == 22.5


def test_agreed_price_is_honoured_when_the_list_price_changes(staff, catalogue, monkeypatch):
    freeze(monkeypatch, "2026-12-05T08:00:00")
    cow = catalogue["Cow"]
    body = {"customer_name": "Mama Nkechi", "customer_phone": "08099999999", "pickup_at": "2026-12-20T09:00:00",
            "items": [{"product_id": cow["id"], "quantity": 100, "agreed_unit_price_kobo": 240000}],
            "deposit": {"amount_kobo": 5000000, "method": "transfer"}}
    pre = staff["tola"].post("/api/preorders", json=body).json()
    assert pre["estimated_total_kobo"] == 24000000
    freeze(monkeypatch, "2026-12-06T08:00:00")
    staff["manager"].put(f"/api/products/{cow['id']}/price", json={"price_kobo": 400000})
    freeze(monkeypatch, "2026-12-20T08:00:00")
    quote = staff["tola"].post(f"/api/preorders/{pre['id']}/quote", json={}).json()
    assert quote["subtotal_kobo"] == 24000000


def test_preorder_validation(staff, catalogue, monkeypatch):
    freeze(monkeypatch, "2026-12-05T08:00:00")
    base = {"customer_name": "A B", "customer_phone": "08031234567", "pickup_at": "2026-12-10T10:00:00",
            "items": [{"product_id": catalogue["Goat"]["id"], "quantity": 10}], "deposit": {"amount_kobo": 1000000, "method": "cash"}}
    t = staff["tola"]
    assert t.post("/api/preorders", json={**base, "deposit": {"amount_kobo": 0, "method": "cash"}}).status_code == 400
    assert t.post("/api/preorders", json={**base, "deposit": {"amount_kobo": 99999999, "method": "cash"}}).status_code == 400
    assert t.post("/api/preorders", json={**base, "deposit": {"amount_kobo": 1000000, "method": "credit"}}).status_code == 400
    assert t.post("/api/preorders", json={**base, "pickup_at": "2026-12-04T10:00:00"}).status_code == 400
    assert t.post("/api/preorders", json={**base, "customer_phone": ""}).status_code == 400
    assert t.post("/api/preorders", json={**base, "items": []}).status_code == 400
    ok = t.post("/api/preorders", json=base)
    assert ok.status_code == 200
    again = t.post(f"/api/preorders/{ok.json()['id']}/deposits", json={"amount_kobo": 500000, "method": "pos"})
    assert again.status_code == 200 and again.json()["deposit_held_kobo"] == 1500000
    assert t.post(f"/api/preorders/{ok.json()['id']}/deposits", json={"amount_kobo": 99999999, "method": "pos"}).status_code == 400


def test_deposit_receipt_states_the_rules(staff, pre):
    html = staff["tola"].get(f"/receipt/preorder/{pre['id']}").text
    assert "cannot be cancelled" in html and "24 hours" in html and "1%" in html and "₦40,000" in html
