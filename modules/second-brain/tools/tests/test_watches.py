import json
import pytest

from second_brain import watches
from second_brain.common import INVALID, ToolError

UUID = "0b6e7a9c-1d2e-4f3a-8b4c-5d6e7f8a9b0c"


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body
        self.content = json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


@pytest.fixture
def server(tmp_path, monkeypatch):
    seen = []

    def fake(method, url, headers=None, timeout=None, json=None):
        path = url.split("127.0.0.1:5000", 1)[1]
        seen.append((method, path, json))
        if headers.get("x-api-key") != "k3y":
            return _Resp(403, {"message": "bad key"})
        if method == "POST":
            return _Resp(201, {"uuid": UUID})
        if method == "GET":
            return _Resp(200, {UUID: {"title": "Lego", "url": "https://shop.example/x", "last_changed": 0}})
        return _Resp(200, {})

    monkeypatch.setattr(watches.requests, "request", fake)
    db = tmp_path / "changedetection.json"
    db.write_text(json.dumps({"settings": {"application": {"api_access_token": "k3y"}}}))
    tok, chat = tmp_path / "tok", tmp_path / "chat"
    tok.write_text("123:ABC\n")
    chat.write_text("42\n")
    return watches.Watches("http://127.0.0.1:5000", db, tok, chat), seen, db


def test_add_list_remove(server):
    w, seen, _ = server
    out = w.add("https://shop.example/x", title="Lego  10316", every_minutes=60, tag="deals")
    assert out["uuid"] == UUID
    method, path, body = seen[0]
    assert (method, path) == ("POST", "/api/v1/watch")
    assert body == {
        "url": "https://shop.example/x", "title": "Lego 10316", "tag": "deals",
        "time_between_check": {"minutes": 60}, "notification_urls": ["tgram://123:ABC/42"],
    }  # fmt: skip
    assert w.listing() == [{"uuid": UUID, "title": "Lego", "url": "https://shop.example/x", "last_changed": 0, "last_error": None}]
    assert w.remove(UUID) == {"removed": UUID}
    assert seen[-1][:2] == ("DELETE", f"/api/v1/watch/{UUID}")


@pytest.mark.parametrize(("url", "every"), [("ftp://x", 60), ("https://ok.example", 5), ("https://ok.example", 99999)])
def test_refusals(server, url, every):
    w, seen, _ = server
    with pytest.raises(ToolError) as err:
        w.add(url, every_minutes=every)
    assert err.value.code == INVALID and seen == []


def test_bad_uuid_and_missing_key(server):
    w, _, db = server
    with pytest.raises(ToolError):
        w.remove("../etc")
    db.write_text("{}")
    with pytest.raises(ToolError) as err:
        w.listing()
    assert "API key" in str(err.value)
