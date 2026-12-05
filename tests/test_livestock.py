import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import backdate, freeze
from app.factory import create_app

FIXTURE2 = Path(__file__).parent / "fixtures" / "phase2_sample.db"
TODAY = "2026-12-03"


def setup_day(app, monkeypatch):
    backdate(app)
    freeze(monkeypatch, f"{TODAY}T12:00:00")


def animal(m, prod, **kw):
    body = {"product_id": prod["id"], "sex": "male", "source": "bought", "acquired_on": "2026-11-01", "purchase_cost_kobo": 2000000, **kw}
    r = m.post("/api/animals", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def weigh(client, a, kg, on):
    r = client.post(f"/api/animals/{a['id']}/weights", json={"weighed_on": on, "weight_kg": kg})
    assert r.status_code == 200, r.text


def asking(client, a):
    """What the manager's profit % says this animal should sell for (advice only: the counter charges price per kg x weight)."""
    return client.get(f"/api/animals/{a['id']}").json()["asking_price_kobo"]


def by_weight(m, prod, markup=0):
    r = m.patch(f"/api/herd/kinds/{prod['id']}/pricing", json={"method": "weight", "markup_pct": markup})
    assert r.status_code == 200, r.text


def sale(client, prod, a, kg):
    """Sell one animal the way the counter does: the price is whatever the animal's tag card shows."""
    card = client.get(f"/api/animals/lookup?q={a['tag']}").json()[0]
    total = (card["price_per_kg_kobo"] * round(kg * 1000) + 500) // 1000
    return client.post("/api/orders", json={"items": [{"product_id": prod["id"], "quantity": kg, "animal_id": a["id"]}], "payments": [{"method": "cash", "amount_kobo": total}]})


# ---------------------------------------------------------------- the register
def test_serial_numbers_are_generated_and_never_repeat(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow, goat = staff["manager"], livestock["Cow"], livestock["Goat"]
    a, b, g = animal(m, cow), animal(m, cow), animal(m, goat)
    assert (a["tag"], b["tag"], g["tag"]) == ("COW-0001", "COW-0002", "GOA-0001")
    assert m.post("/api/animals", json={"product_id": cow["id"], "sex": "male", "source": "bought", "acquired_on": "2026-11-01", "tag": "cow-0001"}).status_code == 400
    assert m.post("/api/animals", json={"product_id": cow["id"], "sex": "male", "source": "bought", "acquired_on": "2027-01-01"}).status_code == 400            # future
    assert m.post("/api/animals", json={"product_id": cow["id"], "sex": "other", "source": "bought", "acquired_on": "2026-11-01"}).status_code == 400
    chicken = [p for p in m.get("/api/products").json() if p["name"] == "Chicken - Dressed"][0]
    assert m.post("/api/animals", json={"product_id": chicken["id"], "sex": "male", "source": "bought", "acquired_on": "2026-11-01"}).status_code == 400    # not livestock


def test_born_animals_start_at_birth_weight_times_price_and_females_are_held_back(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow = staff["manager"], livestock["Cow"]
    assert m.post("/api/animals", json={"product_id": cow["id"], "sex": "male", "source": "born", "acquired_on": "2026-11-20"}).status_code == 400          # no birth weight
    dam = animal(m, cow, sex="female")
    assert dam["for_sale"] is False and animal(m, cow)["for_sale"] is True
    calf = animal(m, cow, source="born", dob="2026-11-20", weight_kg=30, mother_id=dam["id"], acquired_on="2026-11-20")
    assert calf["start_value_kobo"] == 7500000 and calf["purchase_cost_kobo"] == 0 and calf["mother_tag"] == dam["tag"] and calf["acquired_on"] == "2026-11-20"
    assert calf["age"] == "13 days"
    bull = animal(m, cow)
    assert m.post("/api/animals", json={"product_id": cow["id"], "sex": "male", "source": "born", "dob": "2026-11-20", "weight_kg": 30, "mother_id": bull["id"], "acquired_on": "2026-11-20"}).status_code == 400   # father is not a mother


def test_who_can_see_what(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    a = animal(m, cow)
    weigh(m, a, 250, "2026-12-01")
    assert t.post("/api/animals", json={"product_id": cow["id"], "sex": "male", "source": "bought", "acquired_on": "2026-11-01"}).status_code == 403
    assert t.get("/api/animals").status_code == 403 and t.get(f"/api/animals/{a['id']}").status_code == 403
    assert t.get("/api/herd/costs").status_code == 403 and t.get("/api/herd/signals").status_code == 403
    card = t.get("/api/animals/lookup?q=cow-0001").json()[0]
    assert card["tag"] == "COW-0001" and card["latest_weight"] == 250 and card["price_per_kg_kobo"] == 250000 and card["estimated_price_kobo"] == 62500000 and "asking_price_kobo" not in card
    for secret in ("carried_cost_kobo", "purchase_cost_kobo", "upkeep_kobo", "health", "profit", "break_even_per_kg_kobo", "start_value_kobo", "markup"):
        assert not any(secret in k for k in card), secret
    assert t.get("/api/animals/lookup?q=zzz").json() == []
    assert "carried_cost_kobo" in m.get(f"/api/animals/{a['id']}").json()


# ---------------------------------------------------------------- weigh-in and health
def test_weigh_in_day(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    a, b, c = animal(m, cow), animal(m, cow), animal(m, cow)
    weigh(m, a, 200, "2026-11-20")
    weigh(m, b, 210, "2026-11-28")
    order = [r["tag"] for r in t.get("/api/animals/weigh-in").json()]
    assert order == [c["tag"], a["tag"], b["tag"]]                     # never weighed first, then longest ago
    r = t.post("/api/animals/weigh-in", json={"weighed_on": TODAY, "entries": [{"animal_id": a["id"], "weight_kg": 205}, {"animal_id": b["id"], "weight_kg": None}, {"animal_id": c["id"], "weight_kg": 190}]})
    assert r.json() == {"saved": 2}
    rows = {r["tag"]: r for r in t.get("/api/animals/weigh-in").json()}
    assert rows[a["tag"]]["last_weight"] == 205 and rows[a["tag"]]["days_since"] == 0 and rows[b["tag"]]["days_since"] == 5 and rows[b["tag"]]["due"] is False
    assert t.post(f"/api/animals/{a['id']}/weights", json={"weighed_on": TODAY, "weight_kg": 2000}).status_code == 400          # no cow weighs 2 tonnes
    assert t.post(f"/api/animals/{a['id']}/weights", json={"weighed_on": "2026-10-01", "weight_kg": 100}).status_code == 400     # before it arrived
    assert t.post(f"/api/animals/{a['id']}/weights", json={"weighed_on": "2026-12-30", "weight_kg": 100}).status_code == 400


def test_health_records_are_added_by_staff_read_by_managers_and_corrected_not_deleted(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    a = animal(m, cow)
    r = t.post(f"/api/animals/{a['id']}/health", json={"recorded_on": TODAY, "problem": "Limping on the left leg", "treatment": "Antibiotic injection"})
    assert r.status_code == 200 and r.json()["health"] is None                              # staff do not read the record
    assert t.post(f"/api/animals/{a['id']}/health", json={"recorded_on": TODAY, "problem": "Cough", "cost_kobo": 500000}).status_code == 403   # staff do not enter costs
    assert m.post(f"/api/animals/{a['id']}/health", json={"recorded_on": TODAY, "problem": "Ticks", "treatment": "Spray", "cost_kobo": 500000}).status_code == 200
    full = m.get(f"/api/animals/{a['id']}").json()
    assert [h["problem"] for h in full["health"]] == ["Ticks", "Limping on the left leg"] or {h["problem"] for h in full["health"]} == {"Ticks", "Limping on the left leg"}
    assert full["direct_costs_kobo"] == 500000 and full["by"] if False else full["direct_costs_kobo"] == 500000
    ticks = [h for h in full["health"] if h["problem"] == "Ticks"][0]
    assert m.post(f"/api/health/{ticks['id']}/correct", json={"recorded_on": TODAY, "problem": "Ticks and mange", "treatment": "Spray", "cost_kobo": 700000, "reason": ""}).status_code == 400
    ok = m.post(f"/api/health/{ticks['id']}/correct", json={"recorded_on": TODAY, "problem": "Ticks and mange", "treatment": "Spray", "cost_kobo": 700000, "reason": "Vet receipt was N7,000"})
    assert ok.status_code == 200
    after = m.get(f"/api/animals/{a['id']}").json()
    assert after["direct_costs_kobo"] == 700000                                              # the old cost was voided, the new one counts
    assert len(after["health"]) == 3 and [h for h in after["health"] if h["id"] == ticks["id"]][0]["corrected"] is True
    assert m.post(f"/api/health/{ticks['id']}/correct", json={"recorded_on": TODAY, "problem": "x y z", "reason": "again"}).status_code == 400   # already corrected
    assert t.post(f"/api/health/{ticks['id']}/correct", json={"recorded_on": TODAY, "problem": "x y z", "reason": "again"}).status_code == 403


# ---------------------------------------------------------------- selling
def test_selling_a_live_animal_priced_by_weight_at_sale(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow, goat = staff["manager"], staff["tola"], livestock["Cow"], livestock["Goat"]
    by_weight(m, cow); by_weight(m, goat)
    bull, dam = animal(m, cow), animal(m, cow, sex="female")
    weigh(m, bull, 240, "2026-12-01")
    one = {"items": [{"product_id": cow["id"], "quantity": 250}], "payments": [{"method": "cash", "amount_kobo": 62500000}]}   # 250 kg x N2,500
    assert t.post("/api/orders", json=one).status_code == 400                                           # no animal picked
    assert "tag" in t.post("/api/orders", json=one).json()["detail"].lower()
    assert [x["tag"] for x in t.get(f"/api/animals/available?product_id={cow['id']}").json()] == [bull["tag"]]     # the female is not offered
    assert sale(t, cow, dam, 250).status_code == 400
    assert sale(t, goat, bull, 250).status_code == 400                                                  # a cow tag on a goat sale
    assert t.post(f"/api/animals/{dam['id']}/for-sale", json={"for_sale": True, "reason": "culled, too old"}).status_code == 403
    assert m.post(f"/api/animals/{dam['id']}/for-sale", json={"for_sale": True, "reason": ""}).status_code == 400
    assert m.post(f"/api/animals/{dam['id']}/for-sale", json={"for_sale": True, "reason": "culled, too old"}).json()["for_sale"] is True
    assert m.get(f"/api/animals/{dam['id']}").json()["sale_log"][0]["reason"] == "culled, too old"
    r = sale(t, cow, bull, 250.5)                                                                       # weighed at the counter: 250.5 kg, not the weekly 240
    assert r.status_code == 200, r.text
    assert r.json()["total_kobo"] == 62625000 and r.json()["items"][0]["quantity"] == 250.5
    done = m.get(f"/api/animals/{bull['id']}").json()
    assert done["status"] == "sold" and done["sold_weight"] == 250.5 and done["sold_for_kobo"] == 62625000
    assert sale(t, cow, bull, 250).status_code == 400                                                   # already sold
    assert m.post(f"/api/orders/{r.json()['id']}/void", json={"reason": "customer backed out"}).status_code == 200
    assert m.get(f"/api/animals/{bull['id']}").json()["status"] == "alive"
    assert m.post(f"/api/animals/{bull['id']}/for-sale", json={"for_sale": False, "reason": "keep as sire"}).json()["for_sale"] is False
    assert sale(t, cow, bull, 250).status_code == 400                                                   # held back


def test_cows_and_goats_cannot_be_preordered_or_put_on_a_standing_order(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    t, m, cow = staff["tola"], staff["manager"], livestock["Cow"]
    r = t.post("/api/preorders", json={"customer_name": "Chief", "customer_phone": "08011111111", "pickup_at": "2026-12-10T10:00:00",
                                      "items": [{"product_id": cow["id"], "quantity": 200}], "deposit": {"amount_kobo": 1000000, "method": "cash"}})
    assert r.status_code == 400 and "pre-order" in r.json()["detail"].lower()
    cust = m.post("/api/customers", json={"name": "Mama", "phone": "0803"}).json()
    assert m.post("/api/standing-orders", json={"name": "Weekly cow", "customer_id": cust["id"], "weekday": 4, "items": [{"product_id": cow["id"], "quantity": 200}]}).status_code == 400


# ---------------------------------------------------------------- shared upkeep
def dept_id(m, prod):
    return [d for d in m.get("/api/departments").json() if d["product_id"] == prod["id"]][0]["id"]


def pool(m, prod, amount_naira, on, **kw):
    """Shared upkeep of ONE department (the cow herd, the goat herd...)."""
    r = m.post("/api/expenses", json={"spent_on": on, "category": "feed", "amount_kobo": amount_naira * 100, "department_id": dept_id(m, prod), **kw})
    assert r.status_code == 200, r.text


def test_shared_herd_costs_are_split_by_weight_days(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow, goat = staff["manager"], livestock["Cow"], livestock["Goat"]
    big, small = animal(m, cow), animal(m, cow)
    weigh(m, big, 300, "2026-11-01"); weigh(m, small, 100, "2026-11-01")
    pool(m, cow, 400000, "2026-11-15")                                 # N400,000 of feed and electricity for the cow herd in November
    f = m.get(f"/api/animals/{big['id']}").json(); g = m.get(f"/api/animals/{small['id']}").json()
    assert f["upkeep_kobo"] == 30000000 and g["upkeep_kobo"] == 10000000       # 300:100 in weight, same 30 days
    assert f["carried_cost_kobo"] == 2000000 + 30000000
    costs = m.get(f"/api/herd/costs?product_id={cow['id']}").json()
    nov = [x for x in costs["months"] if x["month"] == "2026-11"][0]
    assert nov["pool_kobo"] == 40000000 and sum(s["amount_kobo"] for s in nov["shares"]) == 40000000 and nov["animals"] == 2
    assert costs["overview"]["unallocated_kobo"] == 0
    # a department cost may not also be pinned to an animal, and the department must exist
    assert m.post("/api/expenses", json={"spent_on": TODAY, "category": "feed", "amount_kobo": 1000, "department_id": dept_id(m, cow), "animal_id": big["id"]}).status_code == 400
    assert m.post("/api/expenses", json={"spent_on": TODAY, "category": "feed", "amount_kobo": 1000, "department_id": 9999}).status_code == 400


def test_a_late_arrival_pays_only_for_the_days_it_was_here_and_shares_add_up_exactly(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow = staff["manager"], livestock["Cow"]
    a, b, c = animal(m, cow), animal(m, cow, acquired_on="2026-11-16"), animal(m, cow, acquired_on="2026-11-16")
    weigh(m, a, 300, "2026-11-01"); weigh(m, b, 100, "2026-11-16"); weigh(m, c, 100, "2026-11-16")
    pool(m, cow, 100001, "2026-11-20")                                 # an amount that does not divide evenly
    tot = sum(m.get(f"/api/animals/{x['id']}").json()["upkeep_kobo"] for x in (a, b, c))
    assert tot == 100001 * 100                                         # not one kobo lost or invented
    ua = m.get(f"/api/animals/{a['id']}").json()["upkeep_kobo"]
    ub = m.get(f"/api/animals/{b['id']}").json()["upkeep_kobo"]
    assert ua > ub * 4 and abs(ub - m.get(f"/api/animals/{c['id']}").json()["upkeep_kobo"]) <= 1      # 30 days x 300kg vs 15 days x 100kg


def test_upkeep_keeps_adding_up_for_an_animal_that_stays_for_years_and_females_not_for_sale_carry_none(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow = staff["manager"], livestock["Cow"]
    freeze(monkeypatch, "2027-12-02T12:00:00")
    backdate(app, "2026-01-01")
    dam = animal(m, cow, sex="female", acquired_on="2026-12-03")
    steer = animal(m, cow, acquired_on="2026-12-03")
    weigh(m, dam, 400, "2026-12-03"); weigh(m, steer, 200, "2026-12-03")
    for ym in ("2026-12-15", "2027-06-15", "2027-11-15"):
        pool(m, cow, 60000, ym)
    s = m.get(f"/api/animals/{steer['id']}").json(); d = m.get(f"/api/animals/{dam['id']}").json()
    assert s["upkeep_kobo"] == 6000000 and d["upkeep_kobo"] == 0   # the steer pays for his own third; the dam (not for sale) carries none on her price
    assert d["carried_cost_kobo"] == d["start_value_kobo"]
    ov = m.get(f"/api/herd/costs?product_id={cow['id']}").json()["overview"]
    assert ov["held_upkeep_kobo"] == 12000000 and ov["to_animals_for_sale_kobo"] == s["upkeep_kobo"]     # her two thirds is shown as its own line: upkeep of animals not for sale
    # once she is put up for sale she starts carrying a share, from that day on
    assert m.post(f"/api/animals/{dam['id']}/for-sale", json={"for_sale": True, "reason": "culling"}).status_code == 200


def test_pool_money_with_no_animals_is_reported_not_lost(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, cow = staff["manager"], livestock["Cow"]
    pool(m, cow, 50000, "2026-10-10")
    ov = m.get(f"/api/herd/costs?product_id={cow['id']}").json()["overview"]
    assert ov["unallocated_kobo"] == 5000000


# ---------------------------------------------------------------- profit and signals
def test_cash_profit_and_growth_profit_for_a_home_born_animal(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    dam = animal(m, cow, sex="female")
    calf = animal(m, cow, source="born", dob="2026-11-01", acquired_on="2026-11-01", weight_kg=30, mother_id=dam["id"])
    weigh(m, calf, 150, "2026-12-01")
    pool(m, cow, 40000, "2026-11-20")
    by_weight(m, cow)
    r = sale(t, cow, calf, 152)
    assert r.status_code == 200, r.text
    f = m.get(f"/api/animals/{calf['id']}").json()
    assert f["sold_for_kobo"] == 38000000
    assert f["growth_profit_kobo"] == 38000000 - 7500000 - f["upkeep_kobo"]
    assert f["cash_profit_kobo"] == f["growth_profit_kobo"] + 7500000          # the calf's starting value was never paid in cash
    assert f["break_even_per_kg_kobo"] == round(f["carried_cost_kobo"] * 1000 / 152000)


def test_signals_slow_gainers_underwater_and_keep_or_sell(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, goat, cow = staff["manager"], livestock["Goat"], livestock["Cow"]
    slow = animal(m, cow, purchase_cost_kobo=10000000)
    cheap = animal(m, goat, purchase_cost_kobo=10000000)                         # paid N100,000 for a 20 kg goat worth N70,000
    grower = animal(m, cow, purchase_cost_kobo=10000000)
    weigh(m, slow, 300, "2026-11-01"); weigh(m, slow, 300.5, "2026-12-02")
    weigh(m, cheap, 20, "2026-11-01"); weigh(m, cheap, 20, "2026-12-02")
    weigh(m, grower, 200, "2026-11-01"); weigh(m, grower, 260, "2026-12-02")
    pool(m, cow, 30000, "2026-11-15"); pool(m, goat, 3000, "2026-11-15")
    sig = {s["tag"]: s for s in m.get("/api/herd/signals").json()}
    assert {s["tag"] for s in m.get(f"/api/herd/signals?product_id={goat['id']}").json()} == {cheap["tag"]}      # each kind has its own list
    assert sig[slow["tag"]]["slow_gainer"] is True and sig[cheap["tag"]]["underwater"] is True
    assert grower["tag"] not in sig
    g = m.get(f"/api/animals/{grower['id']}").json()
    assert g["slow_gainer"] is False and g["gain_28d_kg"] == 60 and g["keep_month"]["verdict"] in ("keep", "sell soon") and g["keep_month"]["cost_kobo"] > 0
    assert g["break_even_per_kg_kobo"] == round(g["carried_cost_kobo"] / 260)
    msgs = " ".join(a["message"] for a in m.get("/api/attention").json())
    assert slow["tag"] in msgs and cheap["tag"] in msgs and "barely gained" in msgs


# ---------------------------------------------------------------- fish samples
def test_fish_batch_sample_weights(app, staff, monkeypatch):
    setup_day(app, monkeypatch)
    m, t = staff["manager"], staff["tola"]
    b = m.post("/api/batches", json={"kind": "fish", "name": "Pond 1", "started_on": "2026-11-01", "start_count": 500}).json()
    assert t.post(f"/api/batches/{b['id']}/samples", json={"sampled_on": TODAY, "sample_size": 10, "avg_weight_kg": 0.85}).status_code == 200
    assert t.post(f"/api/batches/{b['id']}/samples", json={"sampled_on": TODAY, "sample_size": 0, "avg_weight_kg": 0.85}).status_code == 422
    assert m.get(f"/api/batches/{b['id']}").json()["samples"] == [{"on": TODAY, "sample_size": 10, "avg_weight_kg": 0.85}]


# ---------------------------------------------------------------- upgrading real Phase 2 data
def test_phase2_database_upgrades_and_old_animals_become_bought_males(tmp_path):
    db = tmp_path / "p2.db"
    shutil.copy(FIXTURE2, db)
    app = create_app(f"sqlite:///{db}", backup_dir=tmp_path / "b", scheduler=False)
    assert len(list((tmp_path / "b").glob("before-upgrade-*.db"))) == 1
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "ada", "pin": "1234"}).status_code == 200
    a = c.get("/api/animals").json()[0]
    assert (a["tag"], a["sex"], a["source"], a["for_sale"], a["start_value_kobo"], a["purchase_cost_kobo"]) == ("G-01", "male", "bought", True, 6000000, 6000000)
    goat = [p for p in c.get("/api/products").json() if p["name"] == "Goat"][0]
    assert c.post("/api/orders", json={"items": [{"product_id": goat["id"], "quantity": 20}], "payments": [{"method": "cash", "amount_kobo": 7000000}]}).status_code == 400   # tag now required
    card = c.get("/api/animals/lookup?q=G-01").json()[0]
    assert c.get(f"/api/animals/{a['id']}").json()["asking_price_kobo"] == 6000000                      # bought at N60,000, nothing spent since, no profit % set yet: advice only
    ok = c.post("/api/orders", json={"items": [{"product_id": goat["id"], "quantity": 20, "animal_id": a["id"]}], "payments": [{"method": "cash", "amount_kobo": 7000000}]})   # 20 kg x N3,500
    assert ok.status_code == 200, ok.text
    assert c.get(f"/api/animals/{a['id']}").json()["growth_profit_kobo"] == 1000000


# ---------------------------------------------------------------- priced from what each animal has cost
def test_price_is_bought_price_plus_upkeep_plus_own_medical_plus_profit_rounded_up(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    bull = animal(m, cow, purchase_cost_kobo=20000000)                   # bought for N200,000
    weigh(m, bull, 300, "2026-11-01")
    pool(m, cow, 300000, "2026-11-15")                                   # the cow herd's November upkeep: N300,000, all of it this one cow's
    assert m.post(f"/api/animals/{bull['id']}/health", json={"recorded_on": "2026-11-10", "problem": "Worms", "treatment": "Dewormer", "cost_kobo": 500000}).status_code == 200
    assert asking(m, bull) == 50500000                                   # 200,000 + 300,000 + 5,000 = N505,000: no profit set yet
    assert m.patch(f"/api/herd/kinds/{cow['id']}/pricing", json={"method": "cost", "markup_pct": 15}).status_code == 200
    assert asking(m, bull) == 58080000                                   # +15% = N580,750, rounded UP to the next N100
    assert m.get(f"/api/animals/{bull['id']}").json()["needed_per_kg_kobo"] == round(58080000 * 1000 / 300000)    # the price per kg that would give that profit
    r = sale(t, cow, bull, 301.2)                                        # weighed at the counter: price = N2,500 per kg x 301.2 kg
    assert r.status_code == 200, r.text
    assert r.json()["total_kobo"] == 75300000 and r.json()["items"][0]["quantity"] == 301.2
    done = m.get(f"/api/animals/{bull['id']}").json()
    assert done["sold_for_kobo"] == 75300000 and done["carried_cost_kobo"] == 50500000 and done["growth_profit_kobo"] == 24800000
    # a wrong amount is refused: the price is the price
    other = animal(m, cow, purchase_cost_kobo=10000000); weigh(m, other, 200, "2026-11-01")
    assert t.post("/api/orders", json={"items": [{"product_id": cow["id"], "quantity": 200, "animal_id": other["id"]}], "payments": [{"method": "cash", "amount_kobo": 100}]}).status_code == 400
    rep = m.get("/api/reports/overview?from=2026-12-03&to=2026-12-03")
    assert rep.status_code == 200


def test_pricing_settings_are_for_managers_and_validated(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow = staff["manager"], staff["tola"], livestock["Cow"]
    assert t.patch(f"/api/herd/kinds/{cow['id']}/pricing", json={"method": "cost", "markup_pct": 10}).status_code == 403
    assert m.patch(f"/api/herd/kinds/{cow['id']}/pricing", json={"method": "vibes", "markup_pct": 10}).status_code == 400
    assert m.patch(f"/api/herd/kinds/{cow['id']}/pricing", json={"method": "cost", "markup_pct": -5}).status_code == 400
    chicken = [p for p in m.get("/api/products").json() if p["name"] == "Chicken - Dressed"][0]
    assert m.patch(f"/api/herd/kinds/{chicken['id']}/pricing", json={"method": "cost", "markup_pct": 10}).status_code == 400
    kinds = {k["name"]: k for k in m.get("/api/herd/kinds").json()}
    assert set(kinds) == {"Cow", "Goat", "Ram", "Pig"} and kinds["Cow"]["pricing_method"] == "cost"
    assert "pricing_method" not in t.get("/api/herd/kinds").json()[0] and "markup_pct" not in t.get("/api/herd/kinds").json()[0]      # the profit % is not for cashiers


# ---------------------------------------------------------------- cows and goats are separate herds
def test_each_kind_has_its_own_costs_weigh_in_and_overview(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t, cow, goat = staff["manager"], staff["tola"], livestock["Cow"], livestock["Goat"]
    c1, g1, g2 = animal(m, cow), animal(m, goat), animal(m, goat)
    weigh(m, c1, 300, "2026-11-01"); weigh(m, g1, 40, "2026-11-01"); weigh(m, g2, 20, "2026-11-01")
    pool(m, cow, 300000, "2026-11-10")                                   # the cow part of the farm
    pool(m, goat, 60000, "2026-11-10")                                   # the goat pens cost less
    assert m.get(f"/api/animals/{c1['id']}").json()["upkeep_kobo"] == 30000000                 # all of the cow pool, none of the goat pool
    assert m.get(f"/api/animals/{g1['id']}").json()["upkeep_kobo"] == 4000000                  # 40:20 of the goat pool
    assert m.get(f"/api/animals/{g2['id']}").json()["upkeep_kobo"] == 2000000
    co = m.get(f"/api/herd/costs?product_id={cow['id']}").json(); go = m.get(f"/api/herd/costs?product_id={goat['id']}").json()
    assert co["overview"]["pool_spent_kobo"] == 30000000 and go["overview"]["pool_spent_kobo"] == 6000000
    assert [x["pool_kobo"] for x in co["months"]] == [30000000] and [x["pool_kobo"] for x in go["months"]] == [6000000]
    assert {s["tag"] for s in co["months"][0]["shares"]} == {c1["tag"]}
    assert [r["tag"] for r in t.get(f"/api/animals/weigh-in?product_id={goat['id']}").json()] == sorted([g1["tag"], g2["tag"]]) or len(t.get(f"/api/animals/weigh-in?product_id={goat['id']}").json()) == 2
    assert [r["tag"] for r in t.get(f"/api/animals/weigh-in?product_id={cow['id']}").json()] == [c1["tag"]]
    assert [a["tag"] for a in m.get(f"/api/animals?product_id={goat['id']}").json()] == [g1["tag"], g2["tag"]]
    pnl = m.get("/api/insights/pnl?from=2026-11-01&to=2026-11-30").json()
    assert {r["batch"]: r["amount_kobo"] for r in pnl["expenses_by_batch"]} == {"Cows (department)": 30000000, "Goats (department)": 6000000}
    listing = m.get("/api/expenses?from=2026-11-01&to=2026-11-30").json()["expenses"]
    assert {e["department"] for e in listing} == {"Cows", "Goats"}


def test_a_new_kind_of_animal_can_be_added_later(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)
    m, t = staff["manager"], staff["tola"]
    r = m.post("/api/products", json={"name": "Sheep", "category": "livestock", "sale_unit": "kg"})
    assert r.status_code == 200, r.text
    sheep = r.json()
    assert sheep["category"] == "livestock"
    assert {k["name"] for k in t.get("/api/herd/kinds").json()} == {"Cow", "Goat", "Ram", "Pig", "Sheep"}
    ram = animal(m, sheep, purchase_cost_kobo=5000000)
    assert ram["tag"] == "SHE-0001" and ram["for_sale"] is True
    assert m.put(f"/api/products/{sheep['id']}/price", json={"price_kobo": 300000}).status_code == 200
    pool(m, sheep, 10000, "2026-11-10")
    weigh(m, ram, 50, "2026-11-01")
    assert m.get(f"/api/animals/{ram['id']}").json()["upkeep_kobo"] == 1000000 and m.get(f"/api/animals/{ram['id']}").json()["carried_cost_kobo"] == 6000000
    assert sale(t, sheep, ram, 52).status_code == 200


def test_this_months_shared_cost_is_spread_over_the_whole_month(app, staff, livestock, monkeypatch):
    setup_day(app, monkeypatch)                                          # today is 3 December: 3 of 31 days have passed
    m, cow = staff["manager"], livestock["Cow"]
    a, b = animal(m, cow, acquired_on="2026-12-01"), animal(m, cow, acquired_on="2026-12-01")
    weigh(m, a, 300, "2026-12-01"); weigh(m, b, 100, "2026-12-01")
    pool(m, cow, 310000, "2026-12-01")                                   # N310,000 for December, recorded on day one
    ua, ub = (m.get(f"/api/animals/{x['id']}").json()["upkeep_kobo"] for x in (a, b))
    assert ua + ub == 3000000                                            # only 3/31 of it so far, so a young animal is not charged a whole month at once
    assert ua == 3 * ub
    ov = m.get(f"/api/herd/costs?product_id={cow['id']}").json()["overview"]
    assert ov["still_to_charge_kobo"] == 28000000 and ov["pool_spent_kobo"] == 31000000


# ---------------------------------------------------------------- upgrading real Phase 2.5 data
def test_phase25_database_upgrades_and_old_shared_costs_stay_shared(tmp_path):
    db = tmp_path / "p25.db"
    shutil.copy(Path(__file__).parent / "fixtures" / "phase25_sample.db", db)
    app = create_app(f"sqlite:///{db}", backup_dir=tmp_path / "b", scheduler=False)
    assert len(list((tmp_path / "b").glob("before-upgrade-*.db"))) == 1
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "ada", "pin": "1234"}).status_code == 200
    animals = c.get("/api/animals").json()
    assert {a["tag"] for a in animals} == {"COW-0001", "COW-0002", "COW-0003", "GOA-0001"}
    assert 0 < sum(a["upkeep_kobo"] for a in animals) <= 35000000                                        # the older "whole herd" pool is now a general cost, shared across the departments
    kinds = {k["name"]: k for k in c.get("/api/herd/kinds").json()}
    assert kinds["Cow"]["pricing_method"] == "cost" and kinds["Cow"]["alive"] == 3 and kinds["Goat"]["alive"] == 1
    cow = [p for p in c.get("/api/products").json() if p["name"] == "Cow"][0]
    c.post("/api/expenses", json={"spent_on": "2026-12-01", "category": "feed", "amount_kobo": 100000, "department_id": dept_id(c, cow)})
    ov = c.get(f"/api/herd/costs?product_id={cow['id']}").json()["overview"]
    assert ov["pool_spent_kobo"] >= 100000
    gen = c.get("/api/costs/overview?from=2020-01-01&to=2030-01-01").json()
    assert gen["general_total_kobo"] == 35000000 and {d["name"] for d in gen["departments"]} >= {"Cows", "Goats", "Rams", "Pigs", "Broilers", "Layers", "Fish"}
