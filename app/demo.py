"""Build a realistic DEMO farm to test everything with:   python -m app.demo

Creates data/demo.db (never touches data/farmco.db): 120 days of daily activity across every department (cows, goats, rams, pigs,
broilers, layers, fish), every kind of cost, sales by two cashiers, pre-orders (collected, cancelled, late, open), standing orders,
losses, deaths, weighings, price changes and closed shifts. Everything is entered through FarmCo's own rules, day by day, so the
reports, costs, alerts and batch results are exactly what real use would produce.

Start FarmCo on it with start-demo.bat (Windows) or ./start-demo.sh.
Sign in:  owner / Maize-Boss-2026   manager / Hens-Eggs-Pass-26   cashier / Till-Crate-4821   cashier2 / Till-Basket-7305
"""
from __future__ import annotations

import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from . import clock
from .db import ROOT
from .factory import create_app

DAYS = 120
LOGINS = {"owner": "Maize-Boss-2026", "manager": "Hens-Eggs-Pass-26", "cashier": "Till-Crate-4821", "cashier2": "Till-Basket-7305"}
N = 100  # kobo per naira


def naira(x: float) -> int:
    return int(round(x * N))


class Demo:
    def __init__(self, url: str, backup_dir: Path):
        from . import security

        self.rng = random.Random(2026)
        self.fail: list[str] = []
        self.today = clock.local_today()
        self.d0 = self.today - timedelta(days=DAYS - 1)
        self.day = self.d0
        self._real_utcnow = clock.utcnow
        security.STRICT = True
        self.set_time(self.d0 - timedelta(days=1))
        self.app = create_app(url, backup_dir=backup_dir, scheduler=False)
        self.cl = {}
        self.price: dict[str, int] = {}
        self.prod: dict[str, dict] = {}

    # ------------------------------------------------------------ plumbing
    def set_time(self, d: date, hour: int = 9):
        t = datetime(d.year, d.month, d.day, hour - 1, 0, 0)       # Lagos is UTC+1
        clock.utcnow = lambda: t

    def call(self, who: str, method: str, path: str, body=None, ok=True):
        c = self.cl[who]
        r = getattr(c, method)(path, json=body) if body is not None or method in ("post", "put", "patch") else getattr(c, method)(path)
        if r.status_code >= 400:
            msg = f"{self.day} {who} {method.upper()} {path} -> {r.status_code} {r.text[:160]}"
            if ok:
                self.fail.append(msg)
            return None
        return r.json() if r.content else {}

    def login_all(self):
        for who, pin in LOGINS.items():
            c = self.cl.setdefault(who, TestClient(self.app))
            r = c.post("/api/auth/login", json={"username": who, "pin": pin})
            if r.status_code != 200:
                self.fail.append(f"{self.day} login {who}: {r.status_code} {r.text[:100]}")

    # ------------------------------------------------------------ setup
    def setup(self):
        c = TestClient(self.app)
        self.cl["owner"] = c
        r = c.post("/api/setup", json={"business_name": "Greenfield Farms (DEMO)", "full_name": "Chief Adewale Bello", "username": "owner", "pin": LOGINS["owner"], "setup_code": self.app.state.setup_code})
        assert r.status_code == 200, r.text
        for who, name, role in (("manager", "Funke Adeyemi", "manager"), ("cashier", "Tolu Okafor", "cashier"), ("cashier2", "Emeka Nwosu", "cashier")):
            self.cl[who] = TestClient(self.app)
            rr = c.post("/api/users", json={"username": who, "full_name": name, "role": role, "pin": LOGINS[who], "must_change": False})
            assert rr.status_code == 200, rr.text
        self.login_all()
        for p in self.call("owner", "get", "/api/products"):
            self.prod[p["name"]] = p
        self.dept = {d["name"]: d["id"] for d in self.call("owner", "get", "/api/departments")}
        self.call("owner", "put", "/api/settings", {"values": {"business_phone": "0803 555 0142", "receipt_footer": "Thank you. Fresh from Greenfield Farms.", "preorder_hold_hours": "24"}})
        # prices: kobo per kg (per egg for eggs)
        for name, price in {"Chicken - Dressed": 4200, "Cow": 3200, "Goat": 4500, "Ram": 4800, "Pig": 2600, "Layer - Dressed": 3500, "Catfish": 3800, "Eggs - Min": 150, "Eggs - Max": 200}.items():
            self.set_price(name, price, "Opening price")
        self.customers = {}
        for name, phone, seg in (("Mama Joy Catering", "08031110001", "restaurant"), ("Bola's Kitchen", "08031110002", "restaurant"), ("Hotel Royale", "08031110003", "restaurant"), ("Alhaji Musa", "08031110004", "regular"),
                                 ("Mrs Chinwe Obi", "08031110005", "regular"), ("Pastor Ade", "08031110006", "regular"), ("Iya Basira", "08031110007", "reseller"), ("Mr Tunde Balogun", "08031110008", "regular"),
                                 ("Sisi Eko Foods", "08031110009", "reseller"), ("Dr Ngozi Eze", "08031110010", "regular"), ("Mr Peters", "08031110011", "walk-in"), ("Kemi Bakery", "08031110012", "restaurant"),
                                 ("Chief Okoro", "08031110013", "regular"), ("Auntie Ngozi Market", "08031110014", "reseller")):
            self.customers[name] = self.call("manager", "post", "/api/customers", {"name": name, "phone": phone, "segment": seg})["id"]
        # customers trusted to pay later (credit limits in naira); Bola's Kitchen stops paying after day 85 so an overdue debt shows
        self.limits = {"Mama Joy Catering": 400000, "Hotel Royale": 600000, "Bola's Kitchen": 300000, "Kemi Bakery": 150000, "Iya Basira": 200000}
        for name, lim in self.limits.items():
            self.call("manager", "put", f"/api/customers/{self.customers[name]}/credit", {"credit_limit_kobo": naira(lim)})
        self.credit_ids = {self.customers[n]: n for n in self.limits}
        self.owing, self.since = {}, {}
        self.srng = random.Random(11)
        self.sup = {}
        for n, ph in (("Grand Feed Mill", "08060001001"), ("Sunrise Hatchery", "08060001002"), ("VetCare Pharmacy", "08060001003"), ("Lagos Fuel Depot", "08060001004"), ("Agro Supplies Ltd", "08060001005")):
            self.sup[n] = self.call("manager", "post", "/api/suppliers", {"name": n, "phone": ph})["id"]
        self.restaurants = [self.customers[n] for n in ("Mama Joy Catering", "Bola's Kitchen", "Hotel Royale", "Kemi Bakery")]
        self.regulars = [self.customers[n] for n in ("Alhaji Musa", "Mrs Chinwe Obi", "Pastor Ade", "Mr Tunde Balogun", "Dr Ngozi Eze", "Chief Okoro")]
        self.resellers = [self.customers[n] for n in ("Iya Basira", "Sisi Eko Foods", "Auntie Ngozi Market")]

    def set_price(self, name: str, price_naira: float, reason: str, early: bool = False):
        if early:
            self.set_time(self.day, hour=6)           # a new price starts before the shop opens, so no sale that day uses the old one
        self.call("manager", "put", f"/api/products/{self.prod[name]['id']}/price", {"price_kobo": naira(price_naira), "reason": reason})
        self.price[name] = naira(price_naira)

    # ------------------------------------------------------------ costs
    def expense(self, cat: str, amount: float, desc: str, supplier: str = "", **kw):
        body = {"spent_on": self.day.isoformat(), "category": cat, "amount_kobo": naira(amount), "description": desc, "supplier": supplier, **kw}
        name = self.SUPMAP.get(cat)
        if name and getattr(self, "sup", None) and not kw.get("animal_id"):
            body["supplier_id"] = self.sup[name]
            body["supplier"] = ""
            if amount >= 20000 and self.srng.random() < 0.55:      # bought on credit: nothing, or a third, paid now
                body["paid_kobo"] = 0 if self.srng.random() < 0.6 else naira(amount) // 3
        return self.call("manager", "post", "/api/expenses", body)

    SUPMAP = {"feed": "Grand Feed Mill", "chicks": "Sunrise Hatchery", "vet": "VetCare Pharmacy", "utilities": "Lagos Fuel Depot", "packaging": "Agro Supplies Ltd", "sorting": "", "labour": "", "transport": ""}

    def settle_suppliers(self, i: int):
        """Pay suppliers in their own way: most after about 10 days, one stops paying, one pays in two parts."""
        a = self.call("manager", "get", "/api/payables")
        for sp in (a or {}).get("suppliers", []):
            name = sp["name"]
            if name == "Grand Feed Mill" and i > 95:
                continue
            if sp["oldest_days"] < 10:
                continue
            pay = sp["owing_kobo"] // 2 if name == "Agro Supplies Ltd" and sp["oldest_days"] < 20 else sp["owing_kobo"]
            self.call("manager", "post", f"/api/suppliers/{sp['supplier_id']}/payments", {"amount_kobo": pay, "method": "transfer", "reference": "Transfer"})

    # ------------------------------------------------------------ the farm
    def at(self, offset: int) -> date:
        return self.d0 + timedelta(days=offset)

    def run(self):
        self.setup()
        self.animals_plan()
        self.batches_plan()
        self.inv = {"Chicken - Dressed": 0.0, "Catfish": 0.0, "Layer - Dressed": 0.0, "Eggs - Min": 0, "Eggs - Max": 0}
        self.egg_left = {"Eggs - Min": 0, "Eggs - Max": 0}
        self.keep_unsold = {"Chicken - Dressed": 0.0}
        for i in range(DAYS):
            self.day = self.at(i)
            self.set_time(self.day)
            self.login_all()
            self.tick(i)
            self.sales(i)
            self.close_shifts(i)
        self.set_time(self.today, hour=18)
        self.login_all()
        self.final_touches()

    # animals ---------------------------------------------------------
    def animals_plan(self):
        # key: (kind, sex, source, day acquired, weight kg, cost naira, on_sale, breed)
        self.A: dict[str, dict] = {}
        rows = [
            ("C1", "Cow", "male", 0, 280, 720000, True, "White Fulani"), ("C2", "Cow", "male", 0, 235, 590000, True, "Sokoto Gudali"), ("C3", "Cow", "female", 0, 310, 950000, False, "White Fulani"),
            ("C4", "Cow", "female", 3, 195, 500000, True, "Red Bororo"), ("C6", "Cow", "male", 28, 250, 650000, True, "Sokoto Gudali"),
            ("G1", "Goat", "male", 0, 26, 88000, True, "West African Dwarf"), ("G2", "Goat", "male", 0, 24, 82000, True, "West African Dwarf"), ("G3", "Goat", "male", 0, 28, 96000, True, "Red Sokoto"),
            ("G4", "Goat", "female", 0, 25, 90000, False, "Red Sokoto"), ("G5", "Goat", "female", 0, 27, 95000, False, "Red Sokoto"), ("G6", "Goat", "male", 12, 22, 74000, True, "West African Dwarf"),
            ("G7", "Goat", "male", 12, 23, 78000, True, "West African Dwarf"), ("G8", "Goat", "female", 20, 21, 70000, True, "West African Dwarf"), ("G9", "Goat", "male", 40, 25, 85000, True, "Red Sokoto"),
            ("R1", "Ram", "male", 0, 42, 160000, True, "Balami"), ("R2", "Ram", "male", 0, 38, 145000, True, "Uda"), ("R3", "Ram", "male", 8, 45, 172000, True, "Balami"),
            ("R4", "Ram", "male", 8, 40, 150000, True, "Yankasa"), ("R5", "Ram", "female", 8, 36, 130000, False, "Yankasa"),
            ("P1", "Pig", "male", 15, 24, 70000, True, "Large White"), ("P2", "Pig", "female", 15, 22, 66000, True, "Large White"), ("P3", "Pig", "male", 15, 25, 72000, True, "Landrace"),
            ("P4", "Pig", "female", 15, 23, 68000, True, "Landrace"), ("P5", "Pig", "male", 15, 24, 70000, False, "Large White"), ("P6", "Pig", "female", 15, 22, 66000, True, "Large White"),
        ]
        self.rate = {"Cow": 0.72, "Goat": 0.11, "Ram": 0.16, "Pig": 0.62}
        for key, kind, sex, day, kg, cost, sale, breed in rows:
            self.A[key] = {"kind": kind, "sex": sex, "day": day, "kg": kg, "cost": cost, "sale": sale, "breed": breed, "id": None}
        # births at the farm: key -> (kind, mother, day, birth kg)
        self.births = {"C5": ("Cow", "C3", 40, 28, "male"), "G10": ("Goat", "G4", 70, 2.4, "female"), "G11": ("Goat", "G4", 70, 2.2, "male"), "G12": ("Goat", "G5", 88, 2.5, "male")}
        for key, (kind, mom, day, kg, sex) in self.births.items():
            self.A[key] = {"kind": kind, "sex": sex, "day": day, "kg": kg, "born": True, "mother": mom, "sale": False, "id": None}
        # sales: key -> (day, customer kind)
        self.animal_sales = {"C1": 68, "C2": 94, "G1": 40, "G2": 55, "G3": 72, "G6": 96, "R1": 52, "R2": 61, "R3": 101, "P1": 100, "P2": 104, "P3": 108, "C4": 112}
        self.animal_dies = {"G7": 58, "P6": 70}
        self.for_sale_on = {"C4": 50, "G8": 60, "G9": 75, "P1": 15, "P2": 15, "P3": 15, "P4": 15, "P6": 15}

    def weight_of(self, key: str, d: int) -> float:
        a = self.A[key]
        w = a["kg"] + self.rate[a["kind"]] * max(0, d - a["day"]) + self.rng.uniform(-0.4, 0.4) * (3 if a["kind"] in ("Cow", "Pig") else 0.3)
        return round(max(w, 1.0), 1)

    # batches ---------------------------------------------------------
    def batches_plan(self):
        self.B: dict[str, dict] = {}

    def make_batch(self, key: str, kind: str, start: int, count: int, chick_cost: float, **kw):
        r = self.call("manager", "post", "/api/batches", {"kind": kind, "started_on": self.at(start).isoformat(), "start_count": count, "chicks_cost_kobo": naira(chick_cost), **kw})
        self.B[key] = {"id": r["id"], "serial": r["serial"], "kind": kind, "start": start, "count": count} if r else {"id": None}
        return r

    def bexp(self, key, cat, amount, desc, kg=None, supplier=""):
        body = {"batch_id": self.B[key]["id"]}
        if self.B[key]["kind"] == "layer" and cat == "feed":
            body["covers_days"] = 30                      # a month of layer mash is eaten over a month
        if kg:
            body["quantity_kg"] = kg
        return self.expense(cat, amount, desc, supplier, **body)

    # ------------------------------------------------------------ one day
    def tick(self, i: int):
        d = self.day
        # ---- general and department costs
        if i % 30 == 0:
            self.expense("labour", 210000, "Wages: 3 farm hands", "", covers_days=30)
            self.expense("utilities", 45000, "Electricity (prepaid meter)", "PHCN", covers_days=30)
            self.expense("utilities", 22000, "Borehole pump diesel and water", "", covers_days=30)
            self.expense("transport", 28000, "Delivery and market runs", "")
            for dept, amt, what in (("Cows", 200000, "Cow feed: hay, silage, concentrate"), ("Goats", 45000, "Goat feed and browse supplement"), ("Rams", 40000, "Ram feed"), ("Pigs", 150000, "Pig grower feed")):
                if dept == "Pigs" and i < 15:
                    continue
                self.expense("feed", amt, what, "Agro Feeds Ltd", department_id=self.dept[dept], covers_days=30)
        if i == 0:
            self.expense("structure", 1800000, "Pens and fencing (built to last about 5 years)", "Builder", covers_days=1826)
            self.expense("equipment", 350000, "Feeders, drinkers, scales", "Farm Depot", covers_days=365)
        if i == 15:
            self.expense("structure", 420000, "Pig sty roofing", "Builder", department_id=self.dept["Pigs"], covers_days=1096)
        if i == 45:
            self.expense("feed", 900000, "Bulk maize and soya for everyone (NOT spread: try spreading it over 2 months)", "Grain Merchant")
        if i == 50:
            self.expense("packaging", 38000, "Egg crates and dressing bags", "")
        if i == 62:
            self.expense("other", 60000, "Generator repair", "")
        for dept, day, amt, what in (("Cows", 20, 85000, "Cattle vaccination (CBPP, anthrax)"), ("Goats", 35, 40000, "Goat deworming and PPR vaccine"), ("Pigs", 40, 55000, "Pig vaccines and iron shots"), ("Rams", 30, 36000, "Deworming rams")):
            if i == day:
                self.expense("vet", amt, what, "Vet: Dr Salami", department_id=self.dept[dept])
        # ---- animals arrive, grow, change status
        for key, a in self.A.items():
            if a["day"] == i and a["id"] is None:
                body = {"product_id": self.prod[a["kind"]]["id"], "sex": a["sex"], "source": "born" if a.get("born") else "bought", "acquired_on": d.isoformat(), "weight_kg": a["kg"]}
                if a.get("born"):
                    body.update({"dob": d.isoformat(), "mother_id": self.A[a["mother"]]["id"]})
                else:
                    body.update({"purchase_cost_kobo": naira(a["cost"]), "breed": a["breed"]})
                r = self.call("manager", "post", "/api/animals", body)
                if r:
                    a["id"], a["tag"] = r["id"], r["tag"]
                    want = bool(a.get("sale")) and key not in self.for_sale_on
                    if want != (a["sex"] == "male"):          # males start up for sale, females held back: change only when the plan differs
                        self.call("manager", "post", f"/api/animals/{r['id']}/for-sale", {"for_sale": want, "reason": "Ready for the market" if want else "Breeder or still growing"})
        for key, day in self.for_sale_on.items():
            a = self.A[key]
            if day == i and a["id"]:
                self.call("manager", "post", f"/api/animals/{a['id']}/for-sale", {"for_sale": True, "reason": "Reached selling weight"})
        if i % 14 == 7:
            entries = [{"animal_id": a["id"], "weight_kg": self.weight_of(k, i)} for k, a in self.A.items() if a["id"] and a["day"] < i and k not in self.sold and k not in self.dead]
            if entries:
                self.call("manager", "post", "/api/animals/weigh-in", {"weighed_on": d.isoformat(), "entries": entries})
        for key, day in self.animal_dies.items():
            if day == i and self.A[key]["id"]:
                self.call("manager", "post", f"/api/animals/{self.A[key]['id']}/health", {"recorded_on": d.isoformat(), "problem": "Sudden illness, lost appetite", "treatment": "Antibiotics, vet called", "cost_kobo": naira(12000)})
                self.call("manager", "post", f"/api/animals/{self.A[key]['id']}/died")
                self.dead.add(key)
        for key, day, prob, tr, cost in (("C3", 33, "Mastitis", "Antibiotic course", 18000), ("G5", 45, "Foot rot", "Hoof trimming and spray", 6500), ("P4", 60, "Skin infection", "Ivermectin", 9000), ("C2", 70, "Bloat", "Anti-bloat drench", 14000), ("R2", 25, "Cough", "Oxytetracycline", 7500)):
            if day == i and self.A[key]["id"]:
                self.call("manager", "post", f"/api/animals/{self.A[key]['id']}/health", {"recorded_on": d.isoformat(), "problem": prob, "treatment": tr, "cost_kobo": naira(cost)})
        self.batches_tick(i)

    sold: set = set()
    dead: set = set()

    # batches day by day ---------------------------------------------
    def batches_tick(self, i: int):
        d = self.day
        spec = [("BR1", "broiler", 0, 300, 195000), ("BR2", "broiler", 40, 400, 268000), ("BR3", "broiler", 85, 350, 245000),
                ("FS1", "fish", 10, 1500, 67500), ("FS2", "fish", 95, 800, 40000),
                ("LY0", "layer", -400, 150, 700000), ("LY1", "layer", 30, 200, 900000)]
        for key, kind, start, count, cost in spec:
            if start == i or (start < 0 and i == 0):
                kw = {"laying_months": 18} if kind == "layer" else {}
                r = self.call("manager", "post", "/api/batches", {"kind": kind, "started_on": self.at(start).isoformat(), "start_count": count, "chicks_cost_kobo": naira(cost), "note": "Demo batch", **kw})
                if r:
                    self.B[key] = {"id": r["id"], "serial": r["serial"], "kind": kind, "start": max(start, 0), "count": count}
        B = self.B
        def sample(key, day, size, avg):
            if key in B and i == B[key]["start"] + day:
                self.call("manager", "post", f"/api/batches/{B[key]['id']}/samples", {"sampled_on": d.isoformat(), "sample_size": size, "avg_weight_kg": avg})
        def deaths(key, day, n, cause):
            if key in B and i == B[key]["start"] + day:
                self.call("manager", "post", f"/api/batches/{B[key]['id']}/deaths", {"day": d.isoformat(), "count": n, "cause": cause})
        def cost(key, day, cat, amt, desc, kg=None, sup=""):
            if key in B and i == B[key]["start"] + day:
                self.bexp(key, cat, amt, desc, kg, sup)
        # BROILER 1: 300 chicks, 45 days
        cost("BR1", 1, "feed", 260000, "Starter feed", 250, "Agro Feeds Ltd"); cost("BR1", 18, "feed", 420000, "Grower feed", 450, "Agro Feeds Ltd"); cost("BR1", 33, "feed", 520000, "Finisher feed", 540, "Agro Feeds Ltd")
        cost("BR1", 7, "vet", 48000, "Vaccines and vitamins"); cost("BR1", 24, "vet", 22000, "Antibiotics"); cost("BR1", 5, "equipment", 30000, "Brooder gas and bulbs")
        deaths("BR1", 4, 6, "Chick mortality"); deaths("BR1", 9, 4, "Cold night"); deaths("BR1", 21, 3, "Disease"); deaths("BR1", 33, 3, "Heat")
        sample("BR1", 14, 10, 0.46); sample("BR1", 28, 10, 1.15); sample("BR1", 42, 10, 2.05)
        # BROILER 2: 400 chicks
        cost("BR2", 1, "feed", 340000, "Starter feed", 330, "Agro Feeds Ltd"); cost("BR2", 18, "feed", 590000, "Grower feed", 620, "Agro Feeds Ltd"); cost("BR2", 34, "feed", 720000, "Finisher feed", 740, "Agro Feeds Ltd")
        cost("BR2", 6, "vet", 64000, "Vaccines"); cost("BR2", 26, "vet", 30000, "Medication"); cost("BR2", 3, "equipment", 18000, "Drinkers")
        deaths("BR2", 6, 9, "Chick mortality"); deaths("BR2", 12, 5, "Disease"); deaths("BR2", 20, 4, "Crushed"); deaths("BR2", 36, 4, "Heat stress")
        sample("BR2", 12, 10, 0.38); sample("BR2", 26, 10, 1.02); sample("BR2", 40, 10, 1.95)
        # BROILER 3: still growing, only one old weighing so the "weigh a sample" alert shows
        cost("BR3", 1, "feed", 300000, "Starter feed", 290, "Agro Feeds Ltd"); cost("BR3", 17, "feed", 510000, "Grower feed", 540, "Agro Feeds Ltd"); cost("BR3", 4, "vet", 52000, "Vaccines")
        deaths("BR3", 5, 8, "Chick mortality"); deaths("BR3", 18, 4, "Disease"); deaths("BR3", 30, 12, "Sudden losses: check the house")
        sample("BR3", 12, 10, 0.41)
        # FISH 1: 1500 fingerlings, 90 days
        for off, amt, kg in ((3, 150000, 180), (30, 260000, 330), (60, 340000, 430), (88, 280000, 350)):
            cost("FS1", off, "feed", amt, "Catfish pellets", kg, "Aqua Feeds")
        cost("FS1", 10, "vet", 28000, "Pond treatment and salt"); cost("FS1", 2, "equipment", 90000, "Pump and net"); cost("FS1", 45, "utilities", 35000, "Pond pump electricity and diesel")
        deaths("FS1", 12, 60, "Stress after stocking"); deaths("FS1", 40, 40, "Low oxygen"); deaths("FS1", 70, 25, "Disease")
        sample("FS1", 30, 15, 0.17); sample("FS1", 60, 15, 0.52); sample("FS1", 85, 15, 0.92)
        cost("FS2", 2, "feed", 120000, "Catfish pellets", 140, "Aqua Feeds"); deaths("FS2", 8, 30, "Stress after stocking"); sample("FS2", 15, 10, 0.12)
        # LAYERS: LY0 old flock (daily eggs until sold off), LY1 new flock
        for key, per, amt, kg in (("LY0", 0, 250000, 360), ("LY0", 30, 130000, 185), ("LY1", 1, 360000, 520), ("LY1", 31, 480000, 690), ("LY1", 61, 490000, 700)):
            cost(key, per, "feed", amt, "Layer mash", kg, "Agro Feeds Ltd")
        cost("LY0", 14, "vet", 24000, "Vitamins and dewormer"); cost("LY1", 12, "vet", 30000, "Vaccines"); cost("LY1", 5, "equipment", 80000, "Cages and nests")
        if "LY0" in B and i == 33:
            self.call("manager", "post", f"/api/batches/{B['LY0']['id']}/deaths", {"day": d.isoformat(), "count": 4, "cause": "Old age"})
        # daily eggs
        for key, layers_from in (("LY0", 0), ("LY1", 48)):
            if key in B and i >= layers_from and not B[key].get("done"):
                if key == "LY0" and i > 44:
                    continue
                alive = B[key]["count"] - (4 if key == "LY0" and i >= 33 else 0) - (3 if key == "LY1" and i >= 80 else 0)
                rate = (0.78 - (i * 0.0016)) if key == "LY0" else min(0.88, 0.45 + (i - 48) * 0.02)
                eggs = int(alive * max(0.3, rate) * self.rng.uniform(0.93, 1.05))
                small = int(eggs * self.rng.uniform(0.32, 0.4))
                broken = self.rng.choice([0, 1, 1, 2, 3])
                dth = 3 if key == "LY1" and i == 80 else 0
                self.call("manager", "post", f"/api/batches/{B[key]['id']}/daily", {"day": d.isoformat(), "eggs_min": small, "eggs_max": eggs - small - broken, "broken": broken, "deaths": dth})
                self.egg_left["Eggs - Min"] += small; self.egg_left["Eggs - Max"] += eggs - small - broken
        # a sick-hen cluster in LY1 and egg losses
        if i == 85 and "LY1" in B:
            self.call("manager", "post", "/api/stock/movements", {"product_id": self.prod["Eggs - Max"]["id"], "kind": "loss_spoiled", "quantity": 20, "note": "Crates left in the sun"})
            self.egg_left["Eggs - Max"] -= 20
        # ---- closing batches
        def close(key, day, weight, product):
            if key in B and i == day:
                if B[key]["kind"] == "layer":
                    self.call("manager", "post", f"/api/batches/{B[key]['id']}/for-sale", {"for_sale": True})
                for cat, amt, what in (("sorting", 15000, "Sorting and dressing labour"), ("packaging", 25000, "Bags and ice")):
                    if B[key]["kind"] != "layer":
                        self.bexp(key, cat, amt, what)
                r = self.call("manager", "post", f"/api/batches/{B[key]['id']}/close", {"closed_on": d.isoformat(), "weight_kg": weight})
                if r:
                    self.inv[product] += weight
        close("BR1", 46, 480, "Chicken - Dressed")
        close("BR2", 86, 590, "Chicken - Dressed")
        close("FS1", 100, 1150, "Catfish")
        close("LY0", 45, 190, "Layer - Dressed")
        if i == 86:
            self.keep_unsold["Chicken - Dressed"] = 40.0                                # the last 40 kg is never sold: triggers the unsold stock alert
        # ---- stock counts keep the books honest
        if i in (10, 40, 70, 100):
            for name in ("Eggs - Min", "Eggs - Max"):
                if i > 48:
                    self.call("manager", "post", "/api/stock/count", {"product_id": self.prod[name]["id"], "counted": max(self.egg_left[name], 0)})
        if i == 55:
            self.call("manager", "post", "/api/stock/movements", {"product_id": self.prod["Chicken - Dressed"]["id"], "kind": "gift", "quantity": 4, "note": "Gift to the church harvest"})
            self.inv["Chicken - Dressed"] -= 4
        if i == 90:
            self.call("manager", "post", "/api/stock/movements", {"product_id": self.prod["Chicken - Dressed"]["id"], "kind": "loss_spoiled", "quantity": 3.5, "note": "Freezer failed overnight"})
            self.inv["Chicken - Dressed"] -= 3.5
        # ---- price changes
        if i == 30:
            self.set_price("Catfish", 4000, "Fish is scarce", early=True)
        if i == 60:
            self.set_price("Chicken - Dressed", 4500, "Feed prices went up", early=True)
        if i == 12:     # costs that repeat: entered once, then recorded by FarmCo on their dates
            self.call("manager", "post", "/api/recurring", {"label": "Internet and phone data", "category": "utilities", "amount_kobo": naira(9000), "frequency": "monthly", "first_due": self.day.isoformat()})
            self.call("manager", "post", "/api/recurring", {"label": "Generator diesel", "category": "utilities", "amount_kobo": naira(16000), "frequency": "weekly", "first_due": self.day.isoformat()})
        if i > 12 and i % 5 == 0:
            self.call("manager", "get", "/api/recurring")
        if i % 4 == 3:
            self.settle_suppliers(i)
        if i == 90:
            self.set_price("Eggs - Min", 170, "Egg prices rising before Christmas", early=True); self.set_price("Eggs - Max", 220, "Egg prices rising before Christmas", early=True)
        if i == 100:
            self.set_price("Goat", 5200, "Christmas demand", early=True)
        # ---- events, pre-orders, standing orders
        if i == 0:
            self.call("manager", "post", "/api/events", {"name": "Sallah rush", "kind": "festival", "start_date": self.at(56).isoformat(), "end_date": self.at(60).isoformat()})
            self.call("manager", "post", "/api/events", {"name": "Harvest promo", "kind": "promotion", "start_date": self.at(74).isoformat(), "end_date": self.at(80).isoformat()})
            self.call("manager", "post", "/api/events", {"name": "Christmas season", "kind": "festival", "start_date": (self.today + timedelta(days=14)).isoformat(), "end_date": (self.today + timedelta(days=26)).isoformat()})
        self.preorders(i)

    def preorders(self, i: int):
        d = self.day
        def local(dt: date, hour=10) -> str:
            return f"{dt.isoformat()}T{hour:02d}:00:00"
        P = self.pre
        if i == 36:     # collected on time
            r = self.call("cashier", "post", "/api/preorders", {"customer_id": self.customers["Mama Joy Catering"], "pickup_at": local(self.at(48)), "items": [{"product_id": self.prod["Chicken - Dressed"]["id"], "quantity": 40}], "deposit": {"amount_kobo": naira(60000), "method": "transfer"}})
            P["A"] = r
        if i == 48 and "A" in P and P["A"]:
            self.collect(P["A"], "cashier")
        if i == 60:     # cancelled: 10% of the deposit kept
            P["B"] = self.call("cashier2", "post", "/api/preorders", {"customer_name": "Mr Ibrahim", "customer_phone": "08037770001", "pickup_at": local(self.at(70)), "items": [{"product_id": self.prod["Eggs - Max"]["id"], "quantity": 20}], "deposit": {"amount_kobo": naira(20000), "method": "cash"}})
        if i == 63 and P.get("B"):
            self.call("manager", "post", f"/api/preorders/{P['B']['id']}/cancel", {"reason": "Customer travelled", "refund_method": "cash"})
        if i == 78:     # collected late: late fee waived by manager
            P["C"] = self.call("cashier", "post", "/api/preorders", {"customer_id": self.customers["Hotel Royale"], "pickup_at": local(self.at(82)), "items": [{"product_id": self.prod["Chicken - Dressed"]["id"], "quantity": 25}, {"product_id": self.prod["Eggs - Max"]["id"], "quantity": 10}], "deposit": {"amount_kobo": naira(50000), "method": "transfer"}})
        if i == 85 and P.get("C"):
            self.collect(P["C"], "manager", waive=True)
        if i == 105:    # collected with a late fee paid
            P["D"] = self.call("cashier2", "post", "/api/preorders", {"customer_id": self.customers["Bola's Kitchen"], "pickup_at": local(self.at(110)), "items": [{"product_id": self.prod["Catfish"]["id"], "quantity": 30}], "deposit": {"amount_kobo": naira(40000), "method": "cash"}})
        if i == 113 and P.get("D"):
            self.collect(P["D"], "cashier2")
        if i == 114:    # still open for pickup in a few days, and one overdue
            self.call("cashier", "post", "/api/preorders", {"customer_id": self.customers["Kemi Bakery"], "pickup_at": local(self.today + timedelta(days=3)), "items": [{"product_id": self.prod["Eggs - Min"]["id"], "quantity": 25}], "deposit": {"amount_kobo": naira(30000), "method": "pos"}})
        if i == 108:    # never collected: overdue, late fees building up
            self.call("cashier2", "post", "/api/preorders", {"customer_name": "Mrs Ada Johnson", "customer_phone": "08035550002", "pickup_at": local(self.at(111)), "items": [{"product_id": self.prod["Catfish"]["id"], "quantity": 12}], "deposit": {"amount_kobo": naira(20000), "method": "transfer"}})
        if i == 20:
            for name, day_ in (("Hotel Royale: weekly eggs", 1), ("Bola's Kitchen: Friday chicken", 4)):
                cust = self.customers["Hotel Royale"] if "Hotel" in name else self.customers["Bola's Kitchen"]
                item = [{"product_id": self.prod["Eggs - Max"]["id"], "quantity": 8}] if "eggs" in name else [{"product_id": self.prod["Chicken - Dressed"]["id"], "quantity": 15}]
                self.call("manager", "post", "/api/standing-orders", {"name": name, "customer_id": cust, "weekday": day_, "items": item})

    pre: dict = {}

    def collect(self, pre: dict, who: str, waive: bool = False):
        q = self.call(who, "post", f"/api/preorders/{pre['id']}/quote", {})
        if not q:
            return
        body = {"payments": [{"method": "transfer", "amount_kobo": q["balance_kobo"]}] if q["balance_kobo"] > 0 else []}
        if waive and q.get("late_fee_kobo"):
            body.update({"waive_late_fee": True, "waive_reason": "Good customer, traffic delay"})
            q2 = self.call(who, "post", f"/api/preorders/{pre['id']}/quote", {"waive_late_fee": True})
            if q2:
                body["payments"] = [{"method": "transfer", "amount_kobo": q2["balance_kobo"]}] if q2["balance_kobo"] > 0 else []
        done = self.call(who, "post", f"/api/preorders/{pre['id']}/collect", body)
        if done:
            for it in pre["items"]:
                name = it["product_name"]
                if name.startswith("Eggs"):
                    self.egg_left[name] -= 30 * int(it["quantity"])
                elif name in self.inv:
                    self.inv[name] -= float(it["quantity"])

    # ------------------------------------------------------------ sales
    def pay(self, total: int):
        roll = self.rng.random()
        if roll < 0.5:
            return [{"method": "cash", "amount_kobo": total}]
        if roll < 0.8:
            return [{"method": "transfer", "amount_kobo": total}]
        if roll < 0.92:
            return [{"method": "pos", "amount_kobo": total}]
        half = total // 2
        return [{"method": "cash", "amount_kobo": half}, {"method": "transfer", "amount_kobo": total - half}]

    def order(self, who: str, lines: list, customer: int | None = None, **extra):
        total = 0
        items = []
        for name, qty, *rest in lines:
            p = self.prod[name]
            price = self.price[name] * p["base_per_sale_unit"]
            total += (price * round(qty * 1000) + 500) // 1000
            it = {"product_id": p["id"], "quantity": qty}
            if rest:
                it["animal_id"] = rest[0]
            items.append(it)
        body = {"items": items, "payments": self.pay(total), **extra}
        if customer:
            body["customer_id"] = customer
            unpaid = 0
            if customer in self.credit_ids and not lines[0][2:] and self.rng.random() < 0.55:
                since = self.since.get(customer)
                ok = (since is None or (self.day - since).days <= 12) and self.owing.get(customer, 0) + total <= naira(self.limits[self.credit_ids[customer]])
                if ok:
                    if self.rng.random() < 0.3:        # a part-payment up front
                        body["payments"] = [{"method": "transfer", "amount_kobo": total // 3}]
                        unpaid = total - total // 3
                    else:
                        body["payments"] = []
                        unpaid = total
        else:
            unpaid = 0
        hour = self.rng.choices(range(7, 20), weights=[3, 6, 8, 7, 6, 8, 7, 5, 5, 6, 7, 5, 2])[0]      # shops are busy mid-morning and late afternoon
        self.set_time(self.day, hour=hour)
        try:
            r = self.call(who, "post", "/api/orders", body)
            if r and unpaid:
                self.owing[customer] = self.owing.get(customer, 0) + unpaid
                self.since.setdefault(customer, self.day)
            return r
        finally:
            self.set_time(self.day, hour=9)

    def pick_customer(self, big=False):
        r = self.rng.random()
        if big and r < 0.6:
            return self.rng.choice(self.restaurants + self.resellers)
        return self.rng.choice(self.regulars + self.restaurants) if r < 0.4 else None

    def collect_debts(self, i: int, who: str):
        """Customers settle what they owe, in their own way."""
        for cid, name in self.credit_ids.items():
            owed = self.owing.get(cid, 0)
            if not owed:
                continue
            age = (self.day - self.since[cid]).days
            if name == "Bola's Kitchen" and i > 85:
                continue                                   # stops paying: stays owing, goes overdue
            if name == "Hotel Royale" and age < 11:
                continue
            if name != "Hotel Royale" and age < self.rng.randint(5, 9):
                continue
            pay = owed if name != "Iya Basira" or age > 12 else owed // 2     # Iya Basira pays in two parts
            self.set_time(self.day, hour=11)
            r = self.call(who, "post", f"/api/customers/{cid}/payments", {"amount_kobo": pay, "method": self.rng.choice(["cash", "transfer", "transfer"])})
            self.set_time(self.day, hour=9)
            if r:
                self.owing[cid] = r["owing_kobo"]
                if not r["owing_kobo"]:
                    self.since.pop(cid, None)

    def sales(self, i: int):
        who = "cashier" if (self.day.weekday() % 2 == 0) else "cashier2"
        self.collect_debts(i, who)
        wk = self.day.weekday()
        busy = 1.5 if wk in (4, 5) else 0.8 if wk == 6 else 1.0
        if 56 <= i <= 60 or i >= 105:
            busy *= 1.6
        # eggs
        for name in ("Eggs - Min", "Eggs - Max"):
            if self.egg_left[name] >= 30 and i >= 1:
                crates = int(self.rng.randint(2, 8) * busy)
                for _ in range(self.rng.randint(1, 4)):
                    q = min(self.rng.randint(1, max(1, crates)), self.egg_left[name] // 30)
                    if q <= 0:
                        break
                    if self.order(who, [(name, q)], self.pick_customer(q >= 5)):
                        self.egg_left[name] -= 30 * q
        # standing order days
        if self.day.weekday() == 1 and i >= 21 and self.egg_left["Eggs - Max"] >= 240:
            pass  # standing orders are listed on the Sell screen; the demo leaves them due for you to try
        # meat and fish
        for name, lo, hi, n in (("Chicken - Dressed", 3, 22, 4), ("Layer - Dressed", 2, 12, 3), ("Catfish", 3, 25, 4)):
            floor = self.keep_unsold.get(name, 0.0)
            for _ in range(self.rng.randint(1, n)):
                avail = self.inv[name] - floor
                if avail < 1:
                    break
                q = round(min(self.rng.uniform(lo, hi) * busy, avail), 1)
                if q >= 0.5 and self.order(who, [(name, q)], self.pick_customer(q >= 12)):
                    self.inv[name] -= q
        # live animals: weighed at sale, priced per kg
        for key, day in self.animal_sales.items():
            a = self.A[key]
            if day == i and a["id"] and key not in self.sold and key not in self.dead:
                kg = self.weight_of(key, i)
                self.call("manager", "post", f"/api/animals/{a['id']}/weights", {"weighed_on": self.day.isoformat(), "weight_kg": kg})
                cust = self.rng.choice(self.regulars + self.resellers)
                if self.order(who, [(a["kind"], kg, a["id"])], cust):
                    self.sold.add(key)
        if i == 77:   # a mistake that gets voided by the manager
            r = self.order(who, [("Eggs - Min", 2)])
            if r:
                self.call("manager", "post", f"/api/orders/{r['id']}/void", {"reason": "Wrong product keyed in"})

    def close_shifts(self, i: int):
        self.set_time(self.day, hour=20)
        for who in ("cashier", "cashier2"):
            s = self.call(who, "get", "/api/shifts/current")
            if not s:
                continue
            exp = s["expected_cash_kobo"]
            counted = exp
            if self.rng.random() < 0.2 and exp > 20000:
                counted = exp - self.rng.choice([-500, 500, 1000, 2000, 5000])
            if i == self.rng.randint(0, DAYS):
                counted = max(0, exp - 15000)
            if i != DAYS - 1 or who == "cashier":       # leave the last cashier2 shift open so you can try closing it
                self.call(who, "post", "/api/shifts/close", {"counted_cash_kobo": max(0, counted), "note": ""})

    def final_touches(self):
        self.call("manager", "get", "/api/recurring")
        self.call("manager", "post", "/api/costs/refresh")
        self.set_time(self.today, hour=18)


def build(path: Path | None = None, quiet: bool = False) -> Demo:
    data = ROOT / "data"
    data.mkdir(exist_ok=True)
    path = path or data / "demo.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            p.unlink()
    from . import clock as _clock

    real = _clock.utcnow
    demo = None
    try:
        demo = Demo(f"sqlite:///{path}", data / "demo-backups")
        demo.run()
    finally:
        _clock.utcnow = real
    return demo


def main() -> int:
    print("Building the demo farm (about a minute)...")
    demo = build()
    print(f"\nDone: data/demo.db  ({len(demo.fail)} things the demo could not enter)")
    for m in demo.fail[:25]:
        print("  -", m)
    print("\nStart FarmCo on it:  start-demo.bat (Windows)  or  ./start-demo.sh")
    print("Sign in:  owner / Maize-Boss-2026   manager / Hens-Eggs-Pass-26   cashier / Till-Crate-4821   cashier2 / Till-Basket-7305")
    return 0


if __name__ == "__main__":
    sys.exit(main())
