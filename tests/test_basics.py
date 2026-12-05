import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.db import run_migrations
from app.money import fmt_qty, line_total, naira, to_milli
from app.errors import BusinessError
from app.models import Base


def test_money_rules():
    assert line_total(450000, 2000) == 900000            # 2 crates at N4,500
    assert line_total(300000, 2500) == 750000            # 2.5 kg at N3,000
    assert line_total(333, 1500) == 500                  # 499.5 rounds half up
    assert to_milli("2.5") == 2500 and to_milli(3) == 3000
    for bad in (0, -1, "abc", "1.2345"):
        with pytest.raises(BusinessError):
            to_milli(bad)
    with pytest.raises(BusinessError):
        line_total(1000, 1000, discount_kobo=2000)
    assert naira(450000) == "₦4,500" and naira(150050) == "₦1,500.50" and fmt_qty(2500) == "2.5" and fmt_qty(3000) == "3"


def test_setup_seeds_catalogue_with_known_egg_prices(owner):
    prods = {p["name"]: p for p in owner.get("/api/products").json()}
    assert set(prods) >= {"Chicken - Dressed", "Ram", "Pig", "Layer - Dressed", "Cow", "Goat", "Catfish", "Eggs - Min", "Eggs - Max"}
    assert prods["Eggs - Min"]["price_per_base_kobo"] == 15000 and prods["Eggs - Min"]["price_per_sale_unit_kobo"] == 450000
    assert prods["Eggs - Max"]["price_per_sale_unit_kobo"] == 600000 and prods["Eggs - Max"]["base_per_sale_unit"] == 30
    assert prods["Chicken - Dressed"]["price_per_base_kobo"] is None   # unpriced until the manager sets it
    assert "Chicken - Live" not in prods                                # live birds are no longer sold
    assert prods["Chicken - Dressed"]["family"] == "Chicken" and prods["Layer - Dressed"]["family"] == "Layer"


def test_setup_only_once_and_login_rules(app, owner):
    assert owner.post("/api/setup", json={"business_name": "X Farm", "full_name": "Eve", "username": "eve", "pin": "1234", "setup_code": "x"}).status_code == 409
    c = TestClient(app)
    assert c.get("/api/products").status_code == 401
    assert c.post("/api/auth/login", json={"username": "ada", "pin": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "ADA", "pin": "1234"}).status_code == 200
    assert c.get("/api/auth/me").json()["role"] == "owner"
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401


def test_lockout_after_five_wrong_pins(app, owner):
    c = TestClient(app)
    for _ in range(5):
        assert c.post("/api/auth/login", json={"username": "ada", "pin": "bad"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "ada", "pin": "1234"}).status_code == 429


def test_migrations_match_the_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    run_migrations(url)
    run_migrations(url)  # running twice is harmless
    con = sqlite3.connect(tmp_path / "m.db")
    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert set(Base.metadata.tables) <= tables and "alembic_version" in tables
    for name, table in Base.metadata.tables.items():
        cols = {r[1] for r in con.execute(f"pragma table_info({name})")}
        assert {c.name for c in table.columns} == cols, name


def test_owner_only_staff_management(staff):
    assert staff["manager"].get("/api/users").status_code == 403
    assert staff["tola"].post("/api/users", json={"username": "x", "full_name": "X Y", "role": "owner", "pin": "1234"}).status_code == 403
    owner = staff["owner"]
    users = {u["username"]: u for u in owner.get("/api/users").json()}
    assert owner.patch(f"/api/users/{users['ada']['id']}", json={"active": False}).status_code == 400   # cannot switch off yourself/last owner
    assert owner.patch(f"/api/users/{users['tola']['id']}", json={"active": False}).status_code == 200
    assert TestClient(owner.app).post("/api/auth/login", json={"username": "tola", "pin": "9999"}).status_code == 401
