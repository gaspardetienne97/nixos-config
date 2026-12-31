import hashlib
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client

from second_brain import mcp_server, vault

pytestmark = pytest.mark.anyio

TOOLS = {
    "briefing", "search", "read", "recent", "lists", "remember", "add_to_list", "capture", "dump",
    "add_task", "list_tasks", "update_task", "complete_task", "undo",
}  # fmt: skip


@pytest.fixture
def anyio_backend():
    return "asyncio"


def text_of(result):
    return " ".join(getattr(c, "text", "") for c in result.content)


async def test_tools_and_a_write(cfg):
    vault.seed_meta(cfg)
    async with Client(mcp_server.build(cfg, local=True)) as c:
        assert {t.name for t in (await c.list_tools()).tools} == TOOLS
        r = await c.call_tool("add_to_list", {"list": "Date places", "item": "Bar Mercurio", "agent": "test"})
        assert not r.is_error, text_of(r)
        assert r.structured_content["commit"]
        assert "Bar Mercurio" in vault.current(cfg, "30-Resources/Lists/Date places.md")


async def test_office_tools_stay_on_the_local_socket(cfg, tmp_path):
    cfg = replace(cfg, calendar_id="personal", office_credentials=(
        ("outlook", tmp_path / "outlook"), ("outlook-hotmail", tmp_path / "hotmail"),
    ))
    office = {"calendar_agenda", "mail_accounts", "mail_search", "mail_read", "mail_draft", "mail_organize"}
    async with Client(mcp_server.build(cfg, local=True)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS | office
        result = await client.call_tool("mail_accounts", {})
        assert result.structured_content["result"] == ["outlook", "outlook-hotmail"]
    public = mcp_server.build(cfg, local=False, issuer="https://auth.test", public_url="https://mcp.test/mcp")
    async with Client(public) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS


async def test_docs_tools_when_paperless_is_configured(cfg, tmp_path, monkeypatch):
    tok = tmp_path / "paperless-token"
    tok.write_text("t0ken")
    cfg = replace(cfg, paperless_token_file=tok, paperless_link="https://docs.test",
                  document_dir=tmp_path / "documents", image_dir=tmp_path / "images")  # fmt: skip
    shared = {"docs_search", "docs_read", "docs_update"}
    async with Client(mcp_server.build(cfg, local=True)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS | shared | {"docs_file"}
        (tmp_path / "documents").mkdir(exist_ok=True)
        outside = tmp_path / "secret.pdf"
        outside.write_bytes(b"%PDF")
        for path in (str(outside), str(tmp_path / "documents" / ".." / "secret.pdf"), "/etc/passwd"):
            r = await client.call_tool("docs_file", {"path": path})
            assert r.is_error and "only files the owner sent" in text_of(r)
        sent = tmp_path / "images" / "photo.jpg"
        sent.parent.mkdir(exist_ok=True)
        sent.write_bytes(b"\xff\xd8")
        uploads = []
        monkeypatch.setattr(mcp_server.paperless.Paperless, "file", lambda self, path, *a: uploads.append(path) or {"task_id": "t"})
        r = await client.call_tool("docs_file", {"path": str(sent)})
        assert not r.is_error, text_of(r)
        assert uploads == [sent.resolve()]
    public = mcp_server.build(cfg, local=False, issuer="https://auth.test", public_url="https://mcp.test/mcp")
    async with Client(public) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS | shared


async def test_recipe_tools_are_hermes_only(cfg, tmp_path):
    token = tmp_path / "tandoor-token"
    token.touch()
    cfg = replace(cfg, tandoor_token_file=token)
    async with Client(mcp_server.build(cfg, local=True)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS | {"recipes_search", "recipes_read", "recipes_edit", "recipes_import", "recipes_picture"}
        result = await client.call_tool("recipes_search", {"query": "bread"})
        assert result.is_error and "waiting for an API token" in text_of(result)
    public = mcp_server.build(cfg, local=False, issuer="https://auth.test", public_url="https://mcp.test/mcp")
    async with Client(public) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS


async def test_link_tools_are_hermes_only(cfg, tmp_path):
    token = tmp_path / "linkwarden-token"
    token.touch()
    cfg = replace(cfg, linkwarden_token_file=token)
    async with Client(mcp_server.build(cfg, local=True)) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS | {"links_save", "links_search", "links_queue_new"}
        result = await client.call_tool("links_save", {"url": "https://example.com/a"})
        assert result.is_error and "no API token" in text_of(result)
    public = mcp_server.build(cfg, local=False, issuer="https://auth.test", public_url="https://mcp.test/mcp")
    async with Client(public) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS


async def test_errors_reach_the_client_with_their_message(cfg):
    async with Client(mcp_server.build(cfg, local=True)) as c:
        r = await c.call_tool("read", {"path": "../etc/passwd"})
        assert r.is_error and "invalid vault path" in text_of(r)
        r = await c.call_tool("read", {"path": "30-Resources/Nope.md"})
        assert r.is_error and "no such note" in text_of(r)


async def test_rate_limit(cfg):
    vault.seed_meta(cfg)
    app = mcp_server.build(cfg, local=True, limit=mcp_server.RateLimit(per_10_min=2))
    async with Client(app) as c:
        for _ in range(2):
            assert not (await c.call_tool("remember", {"text": "x", "scope": "personal"})).is_error
        r = await c.call_tool("remember", {"text": "x", "scope": "personal"})
        assert r.is_error and "too many writes" in text_of(r)
        assert not (await c.call_tool("lists", {})).is_error  # reads are not limited


async def test_tasks_through_the_server(cfg):
    from tests.test_tasks import FakeStore

    store = FakeStore()
    async with Client(mcp_server.build(cfg, local=True, store=lambda: store)) as c:
        r = await c.call_tool("add_task", {"title": "Call the luthier", "due": "2026-12-19"})
        assert not r.is_error, text_of(r)
        listed = await c.call_tool("list_tasks", {})
        assert [t["title"] for t in listed.structured_content["result"]] == ["Call the luthier"]


# --- the token verifier ------------------------------------------------------

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CLIENTS = {
    "cid-personal": {"name": "sba", "scope": "personal", "issuer": "https://auth.test/application/o/sba-mcp/"},
    "cid-work": {"name": "sba-work", "scope": "work", "issuer": "https://auth.test/application/o/sba-work/"},
}


@pytest.fixture
def verifier(monkeypatch, tmp_path):
    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", lambda self, t: SimpleNamespace(key=KEY.public_key()))
    static = tmp_path / "tokens.json"
    static.write_text(json.dumps({hashlib.sha256(b"s3cret").hexdigest(): {"client": "al-bearer", "scope": "work"}}))
    return mcp_server.Verifier(CLIENTS, static)


def token(aud, iss, exp_in=600, key=KEY):
    now = int(time.time())
    return jwt.encode({"aud": aud, "iss": iss, "sub": "u", "iat": now, "exp": now + exp_in}, key, algorithm="RS256")


async def test_verifier_maps_clients_to_their_scope(verifier):
    w = await verifier.verify_token(token("cid-work", CLIENTS["cid-work"]["issuer"]))
    assert (w.client_id, w.scopes) == ("sba-work", ["work"])
    p = await verifier.verify_token(token(["cid-personal", "other"], CLIENTS["cid-personal"]["issuer"]))
    assert (p.client_id, p.scopes) == ("sba", ["personal"])
    s = await verifier.verify_token("s3cret")
    assert (s.client_id, s.scopes) == ("al-bearer", ["work"])


@pytest.mark.parametrize(
    "tok",
    [
        lambda: token("someone-else", CLIENTS["cid-work"]["issuer"]),  # unknown audience
        lambda: token("cid-work", CLIENTS["cid-personal"]["issuer"]),  # work client under the personal issuer
        lambda: token("cid-work", CLIENTS["cid-work"]["issuer"], exp_in=-120),  # expired
        lambda: token("cid-work", CLIENTS["cid-work"]["issuer"], key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
        lambda: "not-a-jwt",
    ],
)
async def test_verifier_rejects(verifier, tok):
    assert await verifier.verify_token(tok()) is None


def test_client_config_is_checked():
    with pytest.raises(ValueError):
        mcp_server.load_clients(json.dumps({"x": {"name": "n", "scope": "admin", "issuer": "i"}}))
    assert mcp_server.load_clients(json.dumps(CLIENTS)) == CLIENTS


async def test_the_public_app_asks_for_a_token(cfg, verifier):
    import httpx

    app = mcp_server.public_app(
        cfg, clients=CLIENTS, issuer="https://auth.test/application/o/sba-mcp/",
        public_url="https://mcp.example.com/mcp",
    )  # fmt: skip
    transport = httpx.ASGITransport(app=app)
    accept = {"Accept": "application/json, text/event-stream"}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="https://mcp.example.com") as h:
            meta = (await h.get("/.well-known/oauth-protected-resource/mcp")).json()
            assert meta["authorization_servers"] == ["https://auth.test/application/o/sba-mcp/"]
            assert meta["resource"] == "https://mcp.example.com/mcp"
            r = await h.post("/mcp", json={}, headers=accept)
            assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
        async with httpx.AsyncClient(transport=transport, base_url="https://evil.example") as h:
            good = token("cid-personal", CLIENTS["cid-personal"]["issuer"])
            r = await h.post("/mcp", json={}, headers={"Authorization": f"Bearer {good}", **accept})
            assert r.status_code in (400, 403, 421)  # a Host this server does not serve


def test_keys_are_fetched_with_our_user_agent(verifier):
    # Cloudflare refuses Python-urllib's default User-Agent with 403.
    for client in verifier._jwks.values():
        assert not client.headers["User-Agent"].startswith("Python-urllib")
