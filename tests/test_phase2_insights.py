import shutil
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import backdate, freeze, sell
from test_reports import seed_history
from app import clock
from app.factory import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "phase1_sample.db"


# ---------------------------------------------------------------- events and months
def test_months_show_events_and_what_drove_them(staff, catalogue, monkeypatch):
    seed_history(staff, catalogue, monkeypatch)
    freeze(monkeypatch, "2026-12-03T12:00:00")
    m = staff["manager"]
    assert m.post("/api/events", json={"name": "Independence week sale", "kind": "promotion", "start_date": "2026-11-10", "end_date": "2026-11-20"}).status_code == 200
    assert m.post("/api/events", json={"name": "Bad", "start_date": "2026-11-20", "end_date": "2026-11-10"}).status_code == 400
    assert staff["tola"].post("/api/events", json={"name": "Nope", "start_date": "2026-11-10", "end_date": "2026-11-11"}).status_code == 403
    months = {x["month"]: x for x in m.get("/api/reports/months").json()["months"]}
    assert months["2026-11"]["events"] == ["Independence week sale"] and months["2026-10"]["events"] == []
    top = months["2026-11"]["product_drivers"][0]
    assert top["name"] == "Chicken - Live" and top["vs_average_kobo"] > 0


# ---------------------------------------------------------------- standing orders
def test_standing_orders_load_when_due_and_clear_once_sold(staff, catalogue):
    owner, m = staff["owner"], staff["manager"]
    cust = owner.post("/api/customers", json={"name": "Mama Put Restaurant", "phone": "0803", "segment": "restaurant"}).json()
    eggs = catalogue["Eggs - Min"]
    today = clock.local_today().weekday()
    body = {"name": "Friday crates", "customer_id": cust["id"], "weekday": today, "items": [{"product_id": eggs["id"], "quantity": 10}]}
    so = m.post("/api/standing-orders", json=body).json()
    assert so["estimated_total_kobo"] == 4500000 and so["due_today"] is True
    assert staff["tola"].post("/api/standing-orders", json=body).status_code == 403
    assert m.post("/api/standing-orders", json={**body, "weekday": 9}).status_code == 422
    assert m.post("/api/standing-orders", json={**body, "items": [{"product_id": eggs["id"], "quantity": 1.5}]}).status_code == 400   # eggs are whole crates
    other = m.post("/api/standing-orders", json={**body, "name": "Other day", "weekday": (today + 3) % 7}).json()
    due = staff["tola"].get("/api/standing-orders/due").json()
    assert [d["name"] for d in due] == ["Friday crates"]
    r = staff["tola"].post("/api/orders", json={"items": [{"product_id": eggs["id"], "quantity": 10}], "payments": [{"method": "transfer", "amount_kobo": 4500000}],
                                                "customer_id": cust["id"], "standing_order_id": so["id"]})
    assert r.status_code == 200
    assert staff["tola"].get("/api/standing-orders/due").json() == []                                   # done for today
    assert staff["tola"].post("/api/orders", json={"items": [{"product_id": eggs["id"], "quantity": 1}], "payments": [{"method": "cash", "amount_kobo": 450000}], "standing_order_id": 999}).status_code == 400
    assert m.patch(f"/api/standing-orders/{other['id']}", json={"active": False}).json()["active"] is False
    seg = {s["segment"]: s for s in m.get("/api/insights/segments").json()}
    assert seg["restaurant"]["revenue_kobo"] == 4500000 and seg["restaurant"]["orders"] == 1


# ---------------------------------------------------------------- analysis
def test_price_change_impact_compares_daily_sales_before_and_after(staff, catalogue, app, monkeypatch):
    backdate(app)
    goat = catalogue["Goat"]
    for d in range(6, 20):                                   # 14 days before: 10 kg a day
        freeze(monkeypatch, f"2026-12-{d:02d}T12:00:00")
        sell(staff["tola"], goat, 10)
    freeze(monkeypatch, "2026-12-20T09:00:00")
    staff["manager"].put(f"/api/products/{goat['id']}/price", json={"price_kobo": 420000})            # N3,500 -> N4,200 (+20%)
    after = {}
    for d in range(21, 29):                                  # 8 days after: 5 kg a day
        freeze(monkeypatch, f"2026-12-{d:02d}T12:00:00")
        after = {**goat, "price_per_sale_unit_kobo": 420000}
        sell(staff["tola"], after, 5)
    freeze(monkeypatch, "2026-12-28T20:00:00")
    row = staff["manager"].get("/api/insights/price-impact").json()[0]
    assert row["product"] == "Goat" and row["price_change_pct"] == 20 and row["changed_on"] == "2026-12-20"
    assert row["before_daily_qty"] == 10 and row["after_daily_qty"] == 5 and row["after_days"] == 8 and row["qty_change_pct"] == -50
    assert "fell clearly" in row["verdict"]
    freeze(monkeypatch, "2026-12-22T20:00:00")      # only 2 days of data after the change
    assert "Too early" in staff["manager"].get("/api/insights/price-impact").json()[0]["verdict"]


def test_variant_mix_for_egg_sizes(staff, catalogue):
    sell(staff["tola"], catalogue["Eggs - Min"], 5)
    sell(staff["tola"], catalogue["Eggs - Max"], 3)
    mix = {f["family"]: f for f in staff["manager"].get("/api/insights/variant-mix").json()}["Eggs"]
    v = {x["product"]: x for x in mix["variants"]}
    assert v["Eggs - Min"]["revenue_kobo"] == 2250000 and v["Eggs - Max"]["revenue_kobo"] == 1800000
    assert v["Eggs - Min"]["share_pct"] == 55.6 and v["Eggs - Max"]["price_per_sale_unit_kobo"] - v["Eggs - Min"]["price_per_sale_unit_kobo"] == 150000


def test_preorder_outcomes_pickup_rate_and_late_fee_income(staff, catalogue, monkeypatch):
    goat = catalogue["Goat"]
    freeze(monkeypatch, "2026-12-05T08:00:00")
    mk = lambda name, phone: staff["tola"].post("/api/preorders", json={
        "customer_name": name, "customer_phone": phone, "pickup_at": "2026-12-10T10:00:00",
        "items": [{"product_id": goat["id"], "quantity": 10}], "deposit": {"amount_kobo": 1000000, "method": "cash"}}).json()
    p1, p2 = mk("Collects Early", "08011111111"), mk("Never Comes", "08022222222")
    freeze(monkeypatch, "2026-12-10T09:30:00")
    assert staff["tola"].post(f"/api/preorders/{p1['id']}/collect", json={"payments": [{"method": "cash", "amount_kobo": 2500000}]}).status_code == 200
    freeze(monkeypatch, "2026-12-14T09:00:00")
    out = staff["manager"].get("/api/insights/preorders?from=2026-12-01&to=2026-12-31").json()
    assert out["total"] == 2 and out["collected_on_time"] == 1 and out["overdue"] == 1 and out["pickup_rate_pct"] == 50
    assert out["deposits_held_on_overdue_kobo"] == 1000000
    assert staff["manager"].post(f"/api/preorders/{p2['id']}/collect", json={"waive_late_fee": True, "waive_reason": "family emergency", "payments": [{"method": "cash", "amount_kobo": 2500000}]}).status_code == 200
    out = staff["manager"].get("/api/insights/preorders?from=2026-12-01&to=2026-12-31").json()
    assert out["collected_late"] == 1 and out["late_fees_waived_kobo"] == 105000 and out["late_fees_charged_kobo"] == 0   # 3 days x 1% of N35,000


def test_profit_and_loss_two_views(staff, catalogue):
    m = staff["manager"]
    today = clock.local_today().isoformat()
    b = m.post("/api/batches", json={"kind": "broiler", "name": "Flock 9", "started_on": today, "start_count": 100}).json()
    m.post("/api/expenses", json={"spent_on": today, "category": "feed", "amount_kobo": 10000000, "batch_id": b["id"]})
    m.post("/api/expenses", json={"spent_on": today, "category": "labour", "amount_kobo": 5000000})
    m.put(f"/api/products/{catalogue['Goat']['id']}/cost", json={"cost_kobo": 200000})
    sell(staff["tola"], catalogue["Goat"], 100)                                   # N350,000 of sales
    p = m.get(f"/api/insights/pnl?from={today}&to={today}").json()
    assert p["sales_kobo"] == 35000000 and p["expenses_kobo"] == 15000000 and p["cash_result_kobo"] == 20000000
    assert p["margin_gross_profit_kobo"] == 15000000                              # 100 kg x (N3,500 - N2,000)
    assert {r["batch"]: r["amount_kobo"] for r in p["expenses_by_batch"]} == {"Flock 9": 10000000, "General farm costs": 5000000}
    assert staff["tola"].get("/api/insights/pnl").status_code == 403


# ---------------------------------------------------------------- upgrading real Phase 1 data
def test_phase1_database_upgrades_without_losing_anything(tmp_path):
    db = tmp_path / "old.db"
    shutil.copy(FIXTURE, db)
    app = create_app(f"sqlite:///{db}", backup_dir=tmp_path / "b", scheduler=False)       # runs migration 0002 on startup
    saved = list((tmp_path / "b").glob("before-upgrade-*.db"))
    assert len(saved) == 1 and saved[0].stat().st_size > 0                                      # a copy of the old database was kept
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "ada", "pin": "1234"}).status_code == 200
    orders = c.get("/api/orders?day=2026-12-02").json()
    assert len(orders) == 3 and sorted(o["status"] for o in orders) == ["completed", "completed", "void"]
    assert sum(o["total_kobo"] for o in orders if o["status"] == "completed") == 1350000 + 3750000       # 3 crates Min + 12.5 kg chicken
    levels = {r["name"]: r for r in c.get("/api/stock").json()}
    assert levels["Eggs - Min"]["on_hand"] == -90 and "Chicken - Live" not in levels      # past sales are in the history; live birds are no longer sold, so that product is hidden
    assert levels["Eggs - Max"]["on_hand"] == 0                                                           # sold and voided: net zero
    c.post("/api/stock/count", json={"product_id": levels["Eggs - Min"]["product_id"], "counted": 600})
    assert {r["name"]: r for r in c.get("/api/stock").json()}["Eggs - Min"]["on_hand"] == 600            # a count sets the baseline
    assert c.get("/api/products").json()[0]["price_per_base_kobo"] is not None                           # prices untouched
