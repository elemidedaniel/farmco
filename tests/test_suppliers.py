from conftest import freeze


def _sup(owner, name="Grand Feed Mill"):
    r = owner.post("/api/suppliers", json={"name": name, "phone": "0801"})
    assert r.status_code == 200, r.text
    return r.json()


def _buy(owner, sup, amount, paid=None, day="2026-03-01", kg=None):
    body = {"spent_on": day, "category": "feed", "amount_kobo": amount, "description": "Grower feed", "supplier_id": sup["id"]}
    if paid is not None:
        body["paid_kobo"] = paid
    if kg:
        body["quantity_kg"] = kg
    return owner.post("/api/expenses", json=body)


def test_credit_purchase_and_payments(staff, monkeypatch):
    owner = staff["owner"]
    freeze(monkeypatch, "2026-03-01T09:00:00")
    s = _sup(owner)
    assert _sup_dup(owner).status_code == 400
    r = _buy(owner, s, 100_000_00, paid=30_000_00)
    assert r.status_code == 200, r.text
    assert r.json()["on_credit"] and r.json()["supplier"] == "Grand Feed Mill"
    r2 = _buy(owner, s, 50_000_00, paid=0, day="2026-03-01")
    assert r2.status_code == 200
    p = owner.get("/api/payables").json()
    assert p["total_kobo"] == 120_000_00 and p["suppliers"][0]["bills"] == 2
    # a fully paid purchase is not a payable
    assert _buy(owner, s, 10_000_00, paid=10_000_00).json()["on_credit"] is False
    assert owner.get("/api/payables").json()["total_kobo"] == 120_000_00
    r = owner.post(f"/api/suppliers/{s['id']}/payments", json={"amount_kobo": 80_000_00, "method": "transfer"})
    assert r.status_code == 200, r.text
    assert r.json()["applied"][0]["still_owing_kobo"] == 0 and r.json()["owing_kobo"] == 40_000_00      # oldest bill first
    assert owner.post(f"/api/suppliers/{s['id']}/payments", json={"amount_kobo": 10**9, "method": "cash"}).status_code == 400
    assert owner.post(f"/api/suppliers/{s['id']}/payments", json={"amount_kobo": 1000, "method": "gold"}).status_code == 400


def _sup_dup(owner):
    return owner.post("/api/suppliers", json={"name": "grand feed mill"})


def test_rules_and_cashier_blocked(staff):
    owner = staff["owner"]
    s = _sup(owner)
    assert owner.post("/api/expenses", json={"spent_on": "2026-03-01", "category": "feed", "amount_kobo": 5000, "paid_kobo": 100}).status_code == 400
    assert _buy(owner, s, 5000, paid=9000).status_code == 400
    assert staff["tola"].get("/api/suppliers").status_code == 403
    assert staff["tola"].get("/api/payables").status_code == 403


def test_voided_purchase_is_not_owed(staff):
    owner = staff["owner"]
    s = _sup(owner)
    e = _buy(owner, s, 40_000_00, paid=0).json()
    assert owner.get("/api/payables").json()["total_kobo"] == 40_000_00
    assert owner.post(f"/api/expenses/{e['id']}/void", json={"reason": "entered twice"}).status_code == 200
    assert owner.get("/api/payables").json()["total_kobo"] == 0


def test_overdue_price_history_and_today(staff, monkeypatch):
    owner = staff["owner"]
    freeze(monkeypatch, "2026-03-01T09:00:00")
    s = _sup(owner)
    _buy(owner, s, 100_000_00, paid=0, day="2026-03-01", kg=1000)         # 100/kg
    freeze(monkeypatch, "2026-03-20T09:00:00")
    _buy(owner, s, 125_000_00, paid=125_000_00, day="2026-03-20", kg=1000)  # 125/kg: +25%
    hist = owner.get(f"/api/suppliers/{s['id']}/prices").json()
    assert hist[0]["points"][-1]["change_pct"] == 25.0 and hist[0]["points"][0]["change_pct"] is None
    kinds = [i["kind"] for i in owner.get("/api/todo").json()["items"]]
    assert "supplier_due" in kinds and "supplier_price" in kinds
    pnl = owner.get("/api/insights/pnl?from=2026-03-01&to=2026-03-20").json()
    assert pnl["owed_to_suppliers_kobo"] == 100_000_00 and pnl["overdue_to_suppliers_kobo"] == 100_000_00


def test_backup_copy_folder_and_download(app, staff, tmp_path):
    owner = staff["owner"]
    assert owner.put("/api/settings", json={"values": {"backup_copy_folder": str(tmp_path / "nope")}}).status_code == 400
    usb = tmp_path / "usb"
    usb.mkdir()
    assert owner.put("/api/settings", json={"values": {"backup_copy_folder": str(usb)}}).status_code == 200
    r = owner.post("/api/admin/backup")
    assert r.status_code == 200 and r.json()["copied_to"] and list(usb.glob("farmco-*.db"))
    import shutil
    shutil.rmtree(usb)                                  # the stick is pulled out: the shop carries on, and says so
    r = owner.post("/api/admin/backup")
    assert r.status_code == 200 and r.json()["copy_error"] and "not found" in r.json()["copy_error"]
    d = owner.get("/api/admin/backup.db")
    assert d.status_code == 200 and d.content[:15] == b"SQLite format 3"
    assert staff["manager"].get("/api/admin/backup.db").status_code == 403


def test_month_end_pdf(catalogue, staff, monkeypatch):
    from conftest import freeze, sell

    freeze(monkeypatch, "2026-03-10T09:00:00")
    assert sell(staff["tola"], catalogue["Chicken - Dressed"], 3).status_code == 200
    freeze(monkeypatch, "2026-04-02T09:00:00")
    r = staff["owner"].get("/api/reports/monthly.pdf?month=2026-03")
    assert r.status_code == 200 and r.content[:5] == b"%PDF-" and len(r.content) > 2000
    assert staff["owner"].get("/api/reports/monthly.pdf").status_code == 200           # defaults to last month
    assert staff["owner"].get("/api/reports/monthly.pdf?month=March").status_code == 400
    assert staff["tola"].get("/api/reports/monthly.pdf?month=2026-03").status_code == 403
