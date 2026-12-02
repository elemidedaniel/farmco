import io

from openpyxl import load_workbook

from conftest import freeze, sell


def seed_history(staff, catalogue, monkeypatch):
    """Oct: small. Nov: big (many orders). Dec (current, partial): some sales."""
    mgr = staff["manager"]
    eggs = {p["name"]: p for p in staff["tola"].get("/api/products").json()}
    cost = {"Chicken - Live": 200000, "Eggs - Min": 12000}
    for name, k in cost.items():
        mgr.put(f"/api/products/{catalogue.get(name, eggs.get(name))['id']}/cost", json={"cost_kobo": k})
    # prices and costs were set "today" by the fixtures; backdate them so October sales can use them
    from datetime import datetime
    from app.models import Cost, Price
    with mgr.app.state.SessionLocal() as db:
        for row in [*db.query(Price), *db.query(Cost)]:
            row.effective_from = datetime(2026, 1, 1)
        db.commit()
    plan = [("2026-10-10T10:00:00", "Chicken - Live", 10), ("2026-10-20T10:00:00", "Eggs - Min", 1)]
    plan += [(f"2026-11-{d:02d}T11:00:00", "Chicken - Live", 20) for d in range(1, 11)]
    plan += [("2026-11-15T11:00:00", "Eggs - Min", 5), ("2026-11-16T15:00:00", "Eggs - Max", 2)]
    plan += [("2026-12-02T08:00:00", "Chicken - Live", 5)]
    for when, name, qty in plan:
        freeze(monkeypatch, when)
        product = {**catalogue, **eggs}[name]
        client = staff["tola"]
        assert sell(client, product, qty).status_code == 200


def test_overview_products_and_profit(staff, catalogue, monkeypatch):
    seed_history(staff, catalogue, monkeypatch)
    freeze(monkeypatch, "2026-12-03T12:00:00")
    ov = staff["manager"].get("/api/reports/overview?from=2026-11-01&to=2026-11-30").json()
    assert ov["orders"] == 12
    chicken = 10 * 20 * 300000            # 10 orders x 20 kg x N3,000
    eggs = 5 * 450000 + 2 * 600000
    assert ov["revenue_kobo"] == chicken + eggs
    # chicken cost 2,000/kg, egg cost 120/egg: only Chicken and Eggs - Min have a cost, Eggs - Max does not
    assert ov["cost_coverage_pct"] is not None and ov["cost_coverage_pct"] < 100
    prod = staff["manager"].get("/api/reports/products?from=2026-11-01&to=2026-11-30").json()
    assert prod["best_sellers"][0]["name"] == "Chicken - Live"                   # ranked by money
    top = prod["best_sellers"][0]
    assert top["qty"] == 200 and top["revenue_kobo"] == chicken and top["gross_profit_kobo"] == 200 * 100000 and top["margin_pct"] == 33.3
    slow = {p["name"]: p for p in prod["slow_movers"]}
    assert slow["Cow"]["stuck"] is True and slow["Cow"]["revenue_kobo"] == 0 and slow["Cow"]["last_sold"] is None
    assert slow["Chicken - Live"]["stuck"] is False and prod["slow_movers"][0]["revenue_kobo"] == 0


def test_best_month_excludes_the_partial_current_month(staff, catalogue, monkeypatch):
    seed_history(staff, catalogue, monkeypatch)
    freeze(monkeypatch, "2026-12-03T12:00:00")
    m = staff["manager"].get("/api/reports/months").json()
    assert m["best"] == "2026-11" and m["ranking"] == ["2026-11", "2026-10"]
    by = {x["month"]: x for x in m["months"]}
    assert by["2026-12"]["partial"] is True and "vs_average_pct" not in by["2026-12"]
    assert by["2026-11"]["vs_average_pct"] > 0 and by["2026-11"]["driver"] == "more orders than usual"
    assert by["2026-11"]["top_products"][0]["name"] == "Chicken - Live"


def test_timeseries_patterns_and_daily_close(staff, catalogue, monkeypatch):
    seed_history(staff, catalogue, monkeypatch)
    freeze(monkeypatch, "2026-12-03T12:00:00")
    days = staff["manager"].get("/api/reports/timeseries?granularity=day&from=2026-11-01&to=2026-11-05").json()["points"]
    assert len(days) == 5 and all(d["revenue_kobo"] == 6000000 for d in days)
    months = staff["manager"].get("/api/reports/timeseries?granularity=month&from=2026-10-01&to=2026-12-03").json()["points"]
    assert [p["period"] for p in months] == ["2026-10", "2026-11", "2026-12"]
    pat = staff["manager"].get("/api/reports/patterns?from=2026-11-01&to=2026-11-30").json()
    assert len(pat["by_weekday"]) == 7 and sum(h["orders"] for h in pat["by_hour"]) == 12
    close = staff["manager"].get("/api/reports/daily-close?day=2026-12-02").json()
    assert close["orders"] == 1 and close["sales_kobo"] == 1500000 and close["money_in_kobo"]["cash"] == 1500000
    assert close["by_cashier"][0]["cashier"] == "Tola Cashier" and close["gross_profit_kobo"] == 500000


def test_late_night_sale_counts_on_the_lagos_day(staff, catalogue, monkeypatch):
    freeze(monkeypatch, "2026-12-06T23:30:00")     # 00:30 on 7 Dec in Lagos
    sell(staff["tola"], catalogue["Goat"], 1)
    freeze(monkeypatch, "2026-12-08T09:00:00")
    assert staff["manager"].get("/api/reports/daily-close?day=2026-12-07").json()["orders"] == 1
    assert staff["manager"].get("/api/reports/daily-close?day=2026-12-06").json()["orders"] == 0


def test_backup_and_excel_export(staff, catalogue, app, tmp_path):
    sell(staff["tola"], catalogue["Goat"], 2)
    r = staff["manager"].post("/api/admin/backup")
    assert r.status_code == 200
    listing = staff["manager"].get("/api/admin/backups").json()
    assert len(listing) == 1 and listing[0]["name"] == r.json()["file"]
    import sqlite3
    con = sqlite3.connect(tmp_path / "backups" / listing[0]["name"])
    assert con.execute("select count(*) from orders").fetchone()[0] == 1       # the copy really holds the order
    x = staff["manager"].get("/api/admin/export.xlsx")
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    wb = load_workbook(io.BytesIO(x.content))
    assert {"Orders", "Order items", "Pre-orders", "Deposits", "Price changes"} <= set(wb.sheetnames)
    assert wb["Orders"].max_row == 2 and wb["Order items"]["D2"].value == "Goat"
    assert staff["tola"].get("/api/admin/export.xlsx").status_code == 403
    assert staff["tola"].post("/api/admin/backup").status_code == 403


def test_settings_change_the_late_fee_rule(staff, catalogue, monkeypatch):
    assert staff["manager"].put("/api/settings", json={"values": {"late_fee_bp": "200"}}).status_code == 403   # owner only
    assert staff["owner"].put("/api/settings", json={"values": {"late_fee_bp": "abc"}}).status_code == 400
    assert staff["owner"].put("/api/settings", json={"values": {"late_fee_bp": "200", "preorder_hold_hours": "48"}}).status_code == 200
    freeze(monkeypatch, "2026-12-05T08:00:00")
    body = {"customer_name": "A B", "customer_phone": "08031234567", "pickup_at": "2026-12-10T10:00:00",
            "items": [{"product_id": catalogue["Goat"]["id"], "quantity": 10}], "deposit": {"amount_kobo": 1000000, "method": "cash"}}
    pre = staff["tola"].post("/api/preorders", json=body).json()
    freeze(monkeypatch, "2026-12-12T09:30:00")      # 48h hold ends 12 Dec 09:00 UTC; 30 minutes late = 1 day at 2%
    view = staff["tola"].get(f"/api/preorders/{pre['id']}").json()
    assert view["late_days"] == 1 and view["late_fee_kobo"] == 70000
    assert "48 hours" in staff["tola"].get(f"/receipt/preorder/{pre['id']}").text and "2%" in staff["tola"].get(f"/receipt/preorder/{pre['id']}").text
