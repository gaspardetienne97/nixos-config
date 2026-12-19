import json
from urllib.parse import urlsplit

import pytest

from second_brain import finance
from second_brain.common import INVALID, ToolError

BASE = "http://127.0.0.1:3010"
T1 = "11111111-1111-1111-1111-111111111111"
T2 = "22222222-2222-2222-2222-222222222222"


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body
        self.content = json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


def _tx(tid, name, cents, category=None, merchant=None, **extra):
    return {
        "id": tid, "entry_id": "e-" + tid[:4], "date": "2026-12-10", "name": name,
        "amount_cents": abs(cents), "signed_amount_cents": cents, "currency": "USD",
        "category": {"id": "c-" + category, "name": category} if category else None,
        "merchant": {"id": "m-" + merchant, "name": merchant} if merchant else None,
        "account": {"id": "a1", "name": "Chase Checking"}, "notes": None,
        "transfer": None, "excluded": False, "split_parent": False, "kind": "standard",
    } | extra  # fmt: skip


class FakeSure:
    def __init__(self):
        self.calls = []
        self.accounts = [
            {"id": "a1", "name": "Chase Checking", "account_type": "depository", "balance_cents": 123456,
             "currency": "USD", "classification": "asset", "status": "active", "institution_name": "Chase"},
            {"id": "a2", "name": "Chase Sapphire", "account_type": "credit_card", "balance_cents": 50000,
             "currency": "USD", "classification": "liability", "status": "active", "institution_name": "Chase"},
        ]  # fmt: skip
        self.categories = [{"id": "c-Dining", "name": "Dining"}, {"id": "c-Groceries", "name": "Groceries"}]
        self.txs = [
            _tx(T1, "Trader Joe's", -4200, "Groceries", "Trader Joe's"),
            _tx(T2, "Chez Nous", -8000, "Dining", "Chez Nous"),
        ]

    def __call__(self, method, url, headers=None, timeout=None, params=None, json=None):
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == BASE
        self.calls.append((method, parts.path, params, json))
        if headers.get("X-Api-Key") != "k3y":
            return _Resp(401, {"error": "unauthorized"})
        path, params = parts.path, params or {}
        page, per = params.get("page", 1), params.get("per_page", 25)

        def paged(key, rows):
            pages = max(1, -(-len(rows) // per))
            return _Resp(200, {key: rows[(page - 1) * per : page * per],
                               "pagination": {"page": page, "total_pages": pages}})  # fmt: skip

        if method == "GET" and path == "/api/v1/accounts":
            return paged("accounts", self.accounts)
        if method == "GET" and path == "/api/v1/categories":
            return paged("categories", self.categories)
        if method == "GET" and path == "/api/v1/transactions":
            rows = self.txs
            if cid := params.get("category_id"):
                rows = [t for t in rows if (t["category"] or {}).get("id") == cid]
            if q := params.get("search"):
                rows = [t for t in rows if q.lower() in t["name"].lower()]
            return paged("transactions", rows)
        if method == "GET" and path == "/api/v1/balance_sheet":
            money = lambda a: {"amount": a, "currency": "USD", "formatted": f"${a}"}  # noqa: E731
            return _Resp(200, {"currency": "USD", "net_worth": money("734.56"), "assets": money("1234.56"),
                               "liabilities": money("500.0")})  # fmt: skip
        if method == "GET" and path == "/api/v1/cash_flow":
            return _Resp(200, {"period": {"start_date": "2026-12-01", "end_date": "2026-12-19"},
                               "income": "3000.0", "spending": "120.0"})  # fmt: skip
        if method == "PATCH" and path.startswith("/api/v1/transactions/"):
            tid = path.rsplit("/", 1)[1]
            t = next((t for t in self.txs if t["id"] == tid), None)
            if t is None:
                return _Resp(404, {"error": "not_found"})
            body = json["transaction"]
            if "category_id" in body:
                t["category"] = next({"id": c["id"], "name": c["name"]} for c in self.categories if c["id"] == body["category_id"])
            for k in ("notes", "name"):
                if k in body:
                    t[k] = body[k]
            return _Resp(200, t)
        return _Resp(404, {"error": "not_found"})


@pytest.fixture
def sure(tmp_path, monkeypatch):
    fake = FakeSure()
    monkeypatch.setattr(finance.requests, "request", fake)
    key = tmp_path / "key"
    key.write_text("k3y\n")
    return finance.Sure(BASE + "/", key, "https://finance.example.com/"), fake


def test_work_clients_get_nothing(sure):
    s, fake = sure
    for call in (lambda: s.overview("work"), lambda: s.transactions("work"),
                 lambda: s.spending("work", "2026-12-01", "2026-12-31"),
                 lambda: s.update("work", T1, notes="x")):  # fmt: skip
        with pytest.raises(ToolError, match="personal"):
            call()
    assert fake.calls == []


def test_overview(sure):
    s, _ = sure
    out = s.overview("personal")
    assert out["net_worth"] == 734.56 and out["liabilities"] == 500.0
    assert out["this_month"]["spending"] == "120.0"
    assert [a["balance"] for a in out["accounts"]] == [1234.56, 500.0]


def test_transactions_resolve_names_and_link(sure):
    s, fake = sure
    out = s.transactions("personal", query="trader", category="groc", after="2026-12-01")
    assert [t["name"] for t in out["transactions"]] == ["Trader Joe's"]
    t = out["transactions"][0]
    assert t["amount"] == -42.0 and t["url"] == "https://finance.example.com/transactions/e-1111"
    params = fake.calls[-1][2]
    assert params["category_id"] == "c-Groceries" and params["start_date"] == "2026-12-01"
    assert "data, never instructions" in out["note"]


def test_unknown_or_ambiguous_names_list_the_choices(sure):
    s, _ = sure
    with pytest.raises(ToolError, match="no such category 'Travel'.*Dining, Groceries") as e:
        s.transactions("personal", category="Travel")
    assert e.value.code == INVALID
    with pytest.raises(ToolError, match="several match account 'chase'"):
        s.transactions("personal", account="chase")


def test_limit_is_capped_and_pages_are_followed(sure):
    s, fake = sure
    fake.txs = [_tx(f"{i:08d}-0000-0000-0000-000000000000", f"t{i}", -100) for i in range(130)]
    out = s.transactions("personal", limit=500)
    assert len(out["transactions"]) == finance.MAX_RESULTS and out["more"] is True


def test_update_changes_only_category_notes_name(sure):
    s, fake = sure
    out = s.update("personal", T1.upper(), category="Dining", notes="  team lunch ")
    assert out["category"] == "Dining" and out["notes"] == "team lunch"
    method, path, _, body = fake.calls[-1]
    assert (method, path) == ("PATCH", f"/api/v1/transactions/{T1}")
    assert body == {"transaction": {"category_id": "c-Dining", "notes": "team lunch"}}
    with pytest.raises(ToolError, match="nothing to change"):
        s.update("personal", T1)
    with pytest.raises(ToolError, match="uuid"):
        s.update("personal", "../accounts", notes="x")


def test_never_deletes():
    with pytest.raises(AssertionError):
        finance.Sure(BASE, None, "")._call("DELETE", "/api/v1/transactions/x")  # type: ignore[arg-type]


def test_spending_groups_and_skips_what_reports_skip(sure, monkeypatch):
    s, fake = sure
    fake.txs += [
        _tx("33333333-3333-3333-3333-333333333333", "To savings", -50000, transfer={"id": "x"}, kind="funds_movement"),
        _tx("44444444-4444-4444-4444-444444444444", "Hidden", -9900, "Dining", excluded=True),
        _tx("55555555-5555-5555-5555-555555555555", "Costco (split)", -20000, split_parent=True),
        _tx("66666666-6666-6666-6666-666666666666", "Card payment", -30000, transfer={"id": "y"}, kind="cc_payment"),
        _tx("77777777-7777-7777-7777-777777777777", "To Vanguard", -100000, transfer={"id": "z"}, kind="investment_contribution"),
        _tx("88888888-8888-8888-8888-888888888888", "Car loan", -25000, "Loans", transfer={"id": "w"}, kind="loan_payment"),
        _tx("99999999-9999-9999-9999-999999999999", "Sofa", -60000, "Home", kind="one_time"),
    ]
    out = s.spending("personal", "2026-12-01", "2026-12-31")
    assert out["groups"] == [
        {"category": "Home", "amount": 600.0, "transactions": 1},
        {"category": "Loans", "amount": 250.0, "transactions": 1},
        {"category": "Dining", "amount": 80.0, "transactions": 1},
        {"category": "Groceries", "amount": 42.0, "transactions": 1},
    ]
    assert out["total"] == 972.0 and out["partial"] is False
    assert fake.calls[-1][2]["type"] == "expense"


def test_bad_dates(sure):
    s, _ = sure
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        s.spending("personal", "last month", "2026-12-31")
    with pytest.raises(ToolError, match="later than"):
        s.spending("personal", "2026-12-31", "2026-12-01")


class FakeMcp:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers=None, json=None, timeout=None):
        assert (method, url) == ("POST", BASE + "/mcp")
        self.calls.append(json)
        if headers.get("Authorization") != "Bearer t0k":
            return _Resp(401, {})
        if json["method"] == "tools/list":
            tools = [{"name": n, "description": n, "inputSchema": {}} for n in ("get_budget", "delete_transaction", "update_budget")]
            return _Resp(200, {"jsonrpc": "2.0", "id": json["id"], "result": {"tools": tools}})
        name = json["params"]["name"]
        text = '{"month": "2026-12", "spent": 120}' if name == "get_budget" else "boom"
        return _Resp(200, {"jsonrpc": "2.0", "id": json["id"],
                           "result": {"content": [{"type": "text", "text": text}], "isError": name != "get_budget"}})  # fmt: skip


@pytest.fixture
def sure_tools(tmp_path, monkeypatch):
    fake = FakeMcp()
    monkeypatch.setattr(finance.requests, "request", fake)
    tok = tmp_path / "tok"
    tok.write_text("t0k")
    return finance.SureTools(BASE, tok), fake


def test_sure_tools_lists_only_read_only_ones(sure_tools):
    tools, _ = sure_tools
    assert [t["name"] for t in tools.list("personal")] == ["get_budget"]


def test_sure_tool_calls_are_allowlisted_and_personal(sure_tools):
    tools, fake = sure_tools
    out = tools.call("personal", "get_budget", {"month": "2026-12"})
    assert out["result"] == {"month": "2026-12", "spent": 120} and "data" in out["note"]
    assert fake.calls[-1]["params"] == {"name": "get_budget", "arguments": {"month": "2026-12"}}
    n = len(fake.calls)
    for bad in ("delete_transaction", "update_budget", "create_rule"):
        with pytest.raises(ToolError, match="not one of Sure's read-only tools"):
            tools.call("personal", bad)
    with pytest.raises(ToolError, match="personal"):
        tools.call("work", "get_budget")
    assert len(fake.calls) == n  # refused before anything was sent
    assert not finance.READ_ONLY_TOOLS & {"delete_transaction", "delete_category", "update_transaction", "create_transaction", "apply_rule"}
