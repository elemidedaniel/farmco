from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import clock, security
from app.factory import create_app


@pytest.fixture()
def app(tmp_path, monkeypatch):
    security._fails.clear()
    monkeypatch.setattr(security, "SESSION_HOURS", 24 * 365)  # tests jump around in time
    return create_app(f"sqlite:///{tmp_path / 'test.db'}", backup_dir=tmp_path / "backups", scheduler=False)


@pytest.fixture()
def owner(app):
    c = TestClient(app)
    r = c.post("/api/setup", json={"business_name": "FarmCo", "full_name": "Ada Owner", "username": "ada", "pin": "1234"})
    assert r.status_code == 200, r.text
    return c


def login(app, username, pin):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": username, "pin": pin})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture()
def staff(app, owner):
    """Owner client plus a manager and two cashiers, each with their own cookie jar."""
    for username, name, role in [("mgr", "Musa Manager", "manager"), ("tola", "Tola Cashier", "cashier"), ("bisi", "Bisi Cashier", "cashier")]:
        r = owner.post("/api/users", json={"username": username, "full_name": name, "role": role, "pin": "9999"})
        assert r.status_code == 200, r.text
    return {"owner": owner, "manager": login(app, "mgr", "9999"), "tola": login(app, "tola", "9999"), "bisi": login(app, "bisi", "9999")}


@pytest.fixture()
def catalogue(staff):
    """name -> product dict, with chicken, cow, goat and catfish priced per kg."""
    owner = staff["owner"]
    prods = {p["name"]: p for p in owner.get("/api/products").json()}
    for name, naira in [("Chicken - Live", 3000), ("Chicken - Dressed", 4000), ("Cow", 2500), ("Goat", 3500), ("Catfish", 2800)]:
        r = owner.put(f"/api/products/{prods[name]['id']}/price", json={"price_kobo": naira * 100})
        assert r.status_code == 200, r.text
    return {p["name"]: p for p in owner.get("/api/products").json()}


def freeze(monkeypatch, utc_iso: str):
    t = datetime.fromisoformat(utc_iso)
    monkeypatch.setattr(clock, "utcnow", lambda: t)


def sell(client, product, qty, method="cash", **extra):
    """Sell qty of a product (priced from the catalogue dict) and pay exactly."""
    price = product["price_per_sale_unit_kobo"]
    total = (price * round(qty * 1000) + 500) // 1000
    body = {"items": [{"product_id": product["id"], "quantity": qty}], "payments": [{"method": method, "amount_kobo": total}], **extra}
    return client.post("/api/orders", json=body)
