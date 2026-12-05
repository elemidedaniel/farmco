from conftest import freeze


def _rec(owner, **kw):
    body = {"label": "Borehole diesel", "category": "utilities", "amount_kobo": 20_000_00, "frequency": "monthly", "first_due": "2026-01-31", **kw}
    return owner.post("/api/recurring", json=body)


def test_recurring_posts_once_per_date_and_catches_up(staff, monkeypatch):
    owner = staff["owner"]
    freeze(monkeypatch, "2026-04-10T09:00:00")
    r = _rec(owner)
    assert r.status_code == 200, r.text
    ex = [e for e in owner.get("/api/expenses?from=2026-01-01&to=2026-12-31").json()["expenses"] if "(repeating)" in e["description"]]
    assert [e["spent_on"] for e in ex].count("2026-01-31") == 1
    days = sorted(e["spent_on"] for e in ex)
    assert days == ["2026-01-31", "2026-02-28", "2026-03-31"]           # month ends are kept
    owner.get("/api/recurring"); owner.get("/api/todo")                  # asking again never double-posts
    assert len([e for e in owner.get("/api/expenses?from=2026-01-01&to=2026-12-31").json()["expenses"] if "(repeating)" in e["description"]]) == 3
    freeze(monkeypatch, "2026-05-01T09:00:00")
    owner.get("/api/recurring")
    assert len([e for e in owner.get("/api/expenses?from=2026-01-01&to=2026-12-31").json()["expenses"] if "(repeating)" in e["description"]]) == 4
    owner.post(f"/api/recurring/{r.json()['id']}/stop")
    freeze(monkeypatch, "2026-07-01T09:00:00")
    owner.get("/api/recurring")
    assert len([e for e in owner.get("/api/expenses?from=2026-01-01&to=2026-12-31").json()["expenses"] if "(repeating)" in e["description"]]) == 4


def test_recurring_rules(staff):
    assert _rec(staff["owner"], amount_kobo=0).status_code == 400
    assert _rec(staff["owner"], frequency="daily").status_code == 400
    assert staff["tola"].post("/api/recurring", json={"label": "x", "category": "utilities", "amount_kobo": 1, "frequency": "weekly", "first_due": "2026-01-01"}).status_code == 403
    assert staff["tola"].get("/api/todo").status_code == 403


def test_todo_vaccines_and_ticking(staff, monkeypatch):
    owner = staff["owner"]
    freeze(monkeypatch, "2026-03-01T09:00:00")
    b = owner.post("/api/batches", json={"kind": "broiler", "started_on": "2026-03-01", "start_count": 200, "chicks_cost_kobo": 300_000_00})
    assert b.status_code == 200, b.text
    serial = b.json()["serial"]
    assert not [i for i in owner.get("/api/todo").json()["items"] if i["kind"] == "vaccine"]
    freeze(monkeypatch, "2026-03-08T09:00:00")
    vac = [i for i in owner.get("/api/todo").json()["items"] if i["kind"] == "vaccine"]
    assert len(vac) == 1 and serial in vac[0]["title"] and "Newcastle" in vac[0]["title"]
    assert owner.post("/api/todo/done", json={"key": vac[0]["key"]}).status_code == 200
    assert not [i for i in owner.get("/api/todo").json()["items"] if i["kind"] == "vaccine"]
    assert owner.post("/api/todo/done", json={"key": "other:thing"}).status_code == 400
    freeze(monkeypatch, "2026-03-16T09:00:00")
    assert any("Gumboro" in i["title"] for i in owner.get("/api/todo").json()["items"])
