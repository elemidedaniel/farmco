import json

import pytest
from conftest import freeze, sell

from app import advisor, grounding


def _data(catalogue, staff, monkeypatch):
    freeze(monkeypatch, "2026-04-10T09:00:00")
    for _ in range(3):
        assert sell(staff["tola"], catalogue["Chicken - Dressed"], 2).status_code == 200
    freeze(monkeypatch, "2026-04-20T09:00:00")


def _call(name, args=None, cid="c1"):
    return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args or {})}}]}}]}


def _say(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _tool_text(payload):
    return [m["content"] for m in payload["messages"] if m["role"] == "tool"][-1]


def test_owner_only_and_needs_key(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    assert staff["owner"].get("/api/advisor/findings").status_code == 200
    for who in ("manager", "tola"):
        assert staff[who].get("/api/advisor/findings").status_code == 403
        assert staff[who].post("/api/advisor/chat", json={"message": "hello there"}).status_code == 403
    r = staff["owner"].post("/api/advisor/chat", json={"message": "How are sales?"})
    assert r.status_code == 400 and "Groq" in r.json()["detail"]


def test_answer_comes_from_a_tool_and_names_stay_private(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    c = owner.post("/api/customers", json={"name": "Hotel Royale", "phone": "08031234567"}).json()
    owner.put(f"/api/customers/{c['id']}/credit", json={"credit_limit_kobo": 100_000_00})
    p = catalogue["Chicken - Dressed"]
    owner.post("/api/orders", json={"customer_id": c["id"], "items": [{"product_id": p["id"], "quantity": 5}], "payments": []})
    freeze(monkeypatch, "2026-05-30T09:00:00")
    seen = {"payloads": []}

    def fake(key, payload):
        seen["key"] = key
        seen["payloads"].append(json.loads(json.dumps(payload)))
        if not any(m["role"] == "tool" for m in payload["messages"]):
            return _call("get_money_owed")
        data = json.loads(_tool_text(payload))
        d = data["money"]["customer_debts"][0]
        return _say(f"{d['customer']} owes ₦{d['owes_naira']:,.0f} and is overdue.")

    monkeypatch.setattr(advisor, "_post", fake)
    assert owner.put("/api/advisor/key", json={"key": "gsk_test_1234"}).json()["key_hint"] == "…1234"
    r = owner.post("/api/advisor/chat", json={"message": "Who owes us money?"})
    assert r.status_code == 200, r.text
    out = r.json()
    sent = json.dumps(seen["payloads"])
    assert "Hotel Royale" not in sent and "08031234567" not in sent and "Customer-01" in sent
    assert out["answer"].startswith("Hotel Royale owes ₦") and out["warnings"] == []
    assert out["sources"][0]["tool"] == "get_money_owed" and seen["key"] == "gsk_test_1234"
    assert seen["payloads"][0]["temperature"] <= 0.2 and seen["payloads"][0]["tools"]
    assert "gsk_test" not in json.dumps(owner.get("/api/settings").json())
    saved = owner.get(f"/api/advisor/chats/{out['chat_id']}").json()
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"] and saved["messages"][1]["sources"]


def test_invented_figures_are_caught_and_corrected(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    state = {"n": 0}

    def fake(key, payload):
        state["n"] += 1
        msgs = payload["messages"]
        if not any(m["role"] == "tool" for m in msgs):
            return _call("get_business_overview")
        if any("not in the data you retrieved" in (m.get("content") or "") for m in msgs if m["role"] == "user"):
            real = json.loads(_tool_text(payload))["sales"]["revenue_naira"]
            return _say(f"Sales were ₦{real:,.0f}.")
        return _say("Sales were ₦9,876,543 and profit was 77.7%.")        # invented

    monkeypatch.setattr(advisor, "_post", fake)
    out = owner.post("/api/advisor/chat", json={"message": "How were sales this month?"}).json()
    assert "9,876,543" not in out["answer"] and out["warnings"] == []


def test_stubborn_invention_is_flagged_not_hidden(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    monkeypatch.setattr(advisor, "_post", lambda k, p: _call("get_business_overview") if not any(m["role"] == "tool" for m in p["messages"]) else _say("Profit was 77.7% and sales ₦9,876,543."))
    out = owner.post("/api/advisor/chat", json={"message": "How were sales?"}).json()
    assert "₦9,876,543" in out["warnings"][0] or any("9,876,543" in w for w in out["warnings"])
    assert any("77.7%" in w for w in out["warnings"])


def test_figures_without_lookup_are_challenged(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    calls = {"n": 0}

    def fake(key, payload):
        calls["n"] += 1
        if calls["n"] == 1:
            return _say("You made ₦5,000,000 last month.")                   # no tool used
        if not any(m["role"] == "tool" for m in payload["messages"]):
            return _call("get_business_overview")
        real = json.loads(_tool_text(payload))["sales"]["revenue_naira"]
        return _say(f"Sales were ₦{real:,.0f}.")

    monkeypatch.setattr(advisor, "_post", fake)
    out = owner.post("/api/advisor/chat", json={"message": "How much did I make?"}).json()
    assert "5,000,000" not in out["answer"] and out["sources"]


def test_malformed_tool_calls_fall_back_to_digest(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})

    def fake(key, payload):
        if payload.get("tools"):
            raise advisor.ToolCallFailed("bad", 502)
        user_msg = payload["messages"][-1]["content"]
        assert "FARM FIGURES" in user_msg
        rev = json.loads(user_msg.split("\n", 1)[1].split("\nAnswer the question")[0])["sales"]["revenue_naira"]
        return _say(f"Sales were ₦{rev:,.0f}.")

    monkeypatch.setattr(advisor, "_post", fake)
    out = owner.post("/api/advisor/chat", json={"message": "How were sales?"}).json()
    assert out["answer"].startswith("Sales were") and out["sources"][0]["tool"] == "digest"


def test_chat_memory_ownership_and_delete(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    seen = []
    monkeypatch.setattr(advisor, "_post", lambda k, p: (seen.append(p), _say("Hello. Ask me about your farm."))[1])
    a = owner.post("/api/advisor/chat", json={"message": "Hi there"}).json()
    owner.post("/api/advisor/chat", json={"message": "What can you do?", "chat_id": a["chat_id"]})
    assert any("Hi there" in (m.get("content") or "") for m in seen[-1]["messages"])      # earlier turns are remembered
    assert len(owner.get("/api/advisor/chats").json()) == 1
    assert owner.post("/api/advisor/chat", json={"message": "x y", "chat_id": 9999}).status_code == 404
    assert owner.delete(f"/api/advisor/chats/{a['chat_id']}").status_code == 200
    assert owner.get("/api/advisor/chats").json() == []


def test_tools_return_naira_and_unknown_tool_is_safe(catalogue, staff, app, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    from app import advisor_tools

    with app.state.SessionLocal() as db:
        box = advisor_tools.Toolbox(db)
        r = box.run("get_business_overview", {"days": 60})
        assert "revenue_naira" in r["sales"] and "revenue_kobo" not in r["sales"]
        assert "error" in box.run("drop_database", {})
        assert box.run("get_business_overview", {"date_from": "garbage", "date_to": "x"})["sales"]


def test_grounding_rules():
    data = [10438100.0, 33.9, 366458.34, 12.5]
    assert grounding.unverified("Sales were ₦10,438,100 (33.9%).", data) == []
    assert grounding.unverified("About ₦10.4 million, a 34% margin.", data) == []
    assert grounding.unverified("You owe ₦366,458.", data) == []
    assert grounding.unverified("Sales were ₦9,000,000.", data) == ["₦9,000,000"]
    assert grounding.unverified("Margin is 50%.", data) == ["50%"]
    assert grounding.unverified("Weight 12.5 kg and 99 kg.", data) == ["99 kg"]
    assert grounding.unverified("It sold on 3 days.", data) == []


def test_old_claude_model_setting_is_ignored_and_api_reason_is_shown(catalogue, staff, monkeypatch):
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    owner.put("/api/settings", json={"values": {"advisor_model": "claude-sonnet-5-5"}})   # a stale key from older versions is simply ignored
    seen = {}
    monkeypatch.setattr(advisor, "_post", lambda k, p: (seen.update(model=p["model"]), _say("Hello."))[1])
    assert owner.post("/api/advisor/chat", json={"message": "Hi there"}).status_code == 200
    assert seen["model"] == "openai/gpt-oss-120b"

    class R:
        status_code = 404
        text = "x"
        def json(self): return {"error": {"message": "The model `nope` does not exist."}}

    monkeypatch.undo()
    monkeypatch.setattr(advisor.httpx, "post", lambda *a, **k: R())
    from app.errors import BusinessError

    with pytest.raises(BusinessError, match="does not exist"):
        advisor._post("k", {})


def test_followups_are_split_off_and_spaces_cleaned(catalogue, staff, monkeypatch):
    assert advisor.clean("lost 8.3 % of stock today\n\n\n\nok") == "lost 8.3% of stock today\n\nok"
    body, qs = advisor.split_followups("Sales are fine.\n\n**Next step**\n- Chase debts\n\nFOLLOW-UPS: Who owes us money? | Which batch is weakest? | ok")
    assert body.endswith("Chase debts") and qs == ["Who owes us money?", "Which batch is weakest?"]
    assert advisor.split_followups("Plain answer.") == ("Plain answer.", [])
    _data(catalogue, staff, monkeypatch)
    owner = staff["owner"]
    owner.put("/api/advisor/key", json={"key": "k"})
    monkeypatch.setattr(advisor, "_post", lambda k, p: _say("Hi.\n\nFOLLOW-UPS: How are sales this month? | Who owes us money?"))
    out = owner.post("/api/advisor/chat", json={"message": "hello there"}).json()
    assert out["answer"] == "Hi." and out["followups"] == ["How are sales this month?", "Who owes us money?"]
    saved = owner.get(f"/api/advisor/chats/{out['chat_id']}").json()["messages"][1]
    assert saved["followups"] == out["followups"]
