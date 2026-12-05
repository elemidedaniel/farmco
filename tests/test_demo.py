"""The demo farm must always build cleanly and look like a real farm (it is what the owner practises on)."""
import pytest


@pytest.mark.slow
def test_demo_farm_builds_with_every_department_and_sensible_results(tmp_path):
    from fastapi.testclient import TestClient

    from app import clock, demo
    from app.factory import create_app

    real = clock.utcnow
    try:
        d = demo.build(tmp_path / "demo.db")
    finally:
        clock.utcnow = real
    assert d.fail == []
    app = create_app(f"sqlite:///{tmp_path / 'demo.db'}", backup_dir=tmp_path / "b", scheduler=False)
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "owner", "pin": demo.LOGINS["owner"]}).status_code == 200
    from datetime import timedelta

    today = clock.local_today()
    p = c.get(f"/api/reports/departments?from={today - timedelta(days=119)}&to={today}").json()
    assert {x["name"] for x in p["departments"]} >= {"Cows", "Goats", "Rams", "Pigs", "Broilers", "Layers", "Fish"}
    assert all(x["revenue_kobo"] > 0 for x in p["departments"])
    batches = {b["serial"]: b for b in c.get("/api/batches").json()}
    assert sum(1 for b in batches.values() if b["status"] == "closed") == 4 and any(b["sales"]["sold_out"] for b in batches.values())
    assert all(0 < b["sales"]["margin_pct"] < 90 for b in batches.values() if b["sales"]["revenue_kobo"])          # real-looking margins, not 300% or -200%
    kinds = {a["kind"] for a in c.get("/api/attention").json()}
    assert {"unsold_stock", "weigh_batch", "preorder_late"} <= kinds
    assert not any(a["kind"] == "stock_negative" for a in c.get("/api/attention").json())
    assert len(c.get("/api/preorders?status=cancelled").json()) == 1 and len(c.get("/api/preorders?status=open").json()) >= 2
