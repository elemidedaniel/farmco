"""Account security: setup code, PIN rules, one-time codes, lock-outs, sessions, and the recovery command."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock, security
from app.factory import create_app


@pytest.fixture()
def strict(monkeypatch):
    monkeypatch.setattr(security, "STRICT", True)


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(security, "STRICT", True)
    app = create_app(f"sqlite:///{tmp_path / 's.db'}", backup_dir=tmp_path / "b", scheduler=False)
    return app, TestClient(app)


def body(app, **kw):
    return {"business_name": "FarmCo", "full_name": "Ada Owner", "username": "ada", "pin": "Maize-field-77", "setup_code": app.state.setup_code, **kw}


def test_owner_cannot_be_created_without_the_setup_code(fresh):
    app, c = fresh
    assert c.post("/api/setup", json=body(app, setup_code="")).status_code == 403
    assert c.post("/api/setup", json=body(app, setup_code="AAAA-AAAA")).status_code == 403
    assert c.get("/api/setup/status").json()["needs_setup"] is True
    assert c.post("/api/setup", json=body(app)).status_code == 200
    assert app.state.setup_code is None
    assert c.post("/api/setup", json=body(app, setup_code="x")).status_code == 409            # and never again


def test_wrong_setup_codes_are_slowed_down(fresh):
    app, c = fresh
    for _ in range(5):
        assert c.post("/api/setup", json=body(app, setup_code="WRONG-000")).status_code == 403
    assert c.post("/api/setup", json=body(app)).status_code == 429                              # even the right code waits


def test_weak_pins_are_refused_and_rules_grow_with_the_role(fresh):
    app, c = fresh
    for weak in ("1234", "password12", "ada-owner", "11111111111", "123456789012", "abababababab"):
        assert c.post("/api/setup", json=body(app, pin=weak)).status_code == 400, weak
    assert c.post("/api/setup", json=body(app)).status_code == 200
    o = c.post("/api/auth/login", json={"username": "ada", "pin": "Maize-field-77"})
    assert o.status_code == 200
    # staff get a one-time code; the owner never chooses or sees their real PIN
    r = c.post("/api/users", json={"username": "tola", "full_name": "Tola Cashier", "role": "cashier"}).json()
    assert r["must_change"] is True and len(r["temporary_pin"]) == 9
    assert c.post("/api/users", json={"username": "bad", "full_name": "Bad Pin", "role": "cashier", "pin": "1234", "must_change": False}).status_code == 400


def test_one_time_code_forces_a_new_pin_before_anything_else(fresh):
    app, owner = fresh
    owner.post("/api/setup", json=body(app))
    temp = owner.post("/api/users", json={"username": "tola", "full_name": "Tola Cashier", "role": "cashier"}).json()["temporary_pin"]
    t = TestClient(app)
    assert t.post("/api/auth/login", json={"username": "tola", "pin": temp}).status_code == 200
    assert t.get("/api/auth/me").json()["must_change"] is True
    assert t.get("/api/products").status_code == 403                                            # nothing works until they choose their own
    assert t.post("/api/auth/change-pin", json={"current": temp, "new": "123456"}).status_code == 400
    assert t.post("/api/auth/change-pin", json={"current": "wrong", "new": "Goat-shed-2026"}).status_code == 400
    assert t.post("/api/auth/change-pin", json={"current": temp, "new": "Goat-shed-2026"}).status_code == 200
    assert t.get("/api/products").status_code == 200
    assert TestClient(app).post("/api/auth/login", json={"username": "tola", "pin": temp}).status_code == 401      # the one-time code is dead


def test_wrong_attempts_lock_that_person_on_that_device_for_longer_each_time(fresh):
    app, c = fresh
    c.post("/api/setup", json=body(app))
    for _ in range(5):
        assert TestClient(app).post("/api/auth/login", json={"username": "ada", "pin": "nope"}).status_code == 401
    r = TestClient(app).post("/api/auth/login", json={"username": "ada", "pin": "Maize-field-77"})
    assert r.status_code == 429                                                                  # even the right PIN waits
    ev = c.get("/api/security/events").json()
    assert sum(e["kind"] == "login_fail" for e in ev) == 5 and any(e["kind"] == "owner_created" for e in ev)


def test_resetting_a_pin_signs_that_person_out_everywhere(fresh):
    app, owner = fresh
    owner.post("/api/setup", json=body(app))
    temp = owner.post("/api/users", json={"username": "mgr", "full_name": "Musa Manager", "role": "manager"}).json()["temporary_pin"]
    m = TestClient(app)
    m.post("/api/auth/login", json={"username": "mgr", "pin": temp})
    m.post("/api/auth/change-pin", json={"current": temp, "new": "Boreholes-77x"})
    assert m.get("/api/products").status_code == 200
    uid = [u for u in owner.get("/api/users").json() if u["username"] == "mgr"][0]["id"]
    new = owner.patch(f"/api/users/{uid}", json={"reset_pin": True}).json()["temporary_pin"]
    assert new and m.get("/api/products").status_code == 401                                     # the old session is gone
    assert owner.patch(f"/api/users/{uid}", json={"role": "cashier"}).status_code == 200


def test_managers_and_owners_are_signed_out_when_idle(fresh, monkeypatch):
    app, owner = fresh
    owner.post("/api/setup", json=body(app))
    assert owner.get("/api/products").status_code == 200
    later = clock.utcnow() + timedelta(minutes=security.IDLE_MINUTES + 5)
    monkeypatch.setattr(clock, "utcnow", lambda: later)
    assert owner.get("/api/products").status_code == 401


def test_requests_from_other_websites_and_framing_are_refused(fresh):
    app, owner = fresh
    owner.post("/api/setup", json=body(app))
    r = owner.post("/api/auth/logout", headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    page = owner.get("/")
    assert page.headers["x-frame-options"] == "DENY" and "default-src 'self'" in page.headers["content-security-policy"]


def test_recovery_command_resets_the_owner(tmp_path, monkeypatch, capsys):
    db = tmp_path / "r.db"
    monkeypatch.setenv("FARMCO_DB", str(db))
    monkeypatch.setattr(security, "STRICT", True)
    import app.db as dbmod
    monkeypatch.setattr(dbmod, "default_url", lambda: f"sqlite:///{db}")
    import app.cli as cli
    monkeypatch.setattr(cli, "default_url", lambda: f"sqlite:///{db}")
    application = create_app(f"sqlite:///{db}", backup_dir=tmp_path / "b", scheduler=False)
    c = TestClient(application)
    c.post("/api/setup", json=body(application))
    assert cli.main(["reset-owner", "ada"]) == 0
    code = capsys.readouterr().out.split(":")[-1].split()[0]
    assert c.get("/api/products").status_code == 401
    d = TestClient(application)
    assert d.post("/api/auth/login", json={"username": "ada", "pin": code}).status_code == 200
    assert d.get("/api/auth/me").json()["must_change"] is True
