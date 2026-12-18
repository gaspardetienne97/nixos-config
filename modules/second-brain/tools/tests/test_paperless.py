import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from second_brain import paperless
from second_brain.common import INVALID, ToolError

BASE = "http://127.0.0.1:28981"
SHARED = 7


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body
        self.content = json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakePaperless:
    """Tags, correspondents and documents in memory; records every call."""

    def __init__(self):
        self.calls = []
        self.tags = {SHARED: "shared", 3: "Tax"}
        self.correspondents = {5: "IRS"}
        self.docs = {
            1: {"id": 1, "title": "Passport", "created": "2025-03-01", "correspondent": None,
                "tags": [], "content": "Passport of the owner. " * 10},
            2: {"id": 2, "title": "Team handbook", "created": "2026-01-10", "correspondent": 5,
                "tags": [SHARED, 3], "content": "x" * 20000},
        }  # fmt: skip

    def __call__(self, method, url, headers=None, timeout=None, params=None, json=None, data=None, files=None):
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" == BASE
        self.calls.append((method, parts.path, params, json, data, files))
        if headers.get("Authorization") != "Token t0ken":
            return _Resp(401, {"detail": "Invalid token."})
        assert "version=10" in headers.get("Accept", "")
        path = parts.path
        if method == "GET" and path == "/api/tags/":
            return self._named(self.tags, params)
        if method == "GET" and path == "/api/correspondents/":
            return self._named(self.correspondents, params)
        if method == "POST" and path in ("/api/tags/", "/api/correspondents/"):
            table = self.tags if path == "/api/tags/" else self.correspondents
            new = max(table) + 1
            table[new] = json["name"]
            return _Resp(201, {"id": new, "name": json["name"]})
        if method == "GET" and path == "/api/documents/":
            docs = list(self.docs.values())
            if want := (params or {}).get("tags__id__all"):
                docs = [d for d in docs if int(want) in d["tags"]]
            out = [
                {k: v for k, v in d.items() if k != "content"} | {"__search_hit__": {"highlights": "the <span>owner</span>"}}
                for d in docs
            ]
            return _Resp(200, {"count": len(out), "results": out})
        if m := re.fullmatch(r"/api/documents/(\d+)/", path):
            doc = self.docs.get(int(m[1]))
            if doc is None:
                return _Resp(404, {"detail": "No Document matches the given query."})
            if method == "GET":
                return _Resp(200, doc)
            if method == "PATCH":
                doc.update(json)
                return _Resp(200, doc)
        if method == "POST" and path == "/api/documents/post_document/":
            return _Resp(200, "4f1c2b3a-task")
        return _Resp(405, {"detail": "no"})

    @staticmethod
    def _named(table, params):
        params = params or {}
        if "id__in" in params:
            ids = {int(i) for i in params["id__in"].split(",")}
            hits = [{"id": i, "name": n} for i, n in table.items() if i in ids]
        else:
            name = params.get("name__iexact", "")
            hits = [{"id": i, "name": n} for i, n in table.items() if n.lower() == name.lower()]
        return _Resp(200, {"count": len(hits), "results": hits})

    def last(self, method, path):
        return next(c for c in reversed(self.calls) if c[0] == method and c[1] == path)


@pytest.fixture
def fake(monkeypatch):
    f = FakePaperless()
    monkeypatch.setattr(paperless.requests, "request", f)
    return f


@pytest.fixture
def docs(tmp_path, fake):
    tok = tmp_path / "token"
    tok.write_text("t0ken\n")
    return paperless.Paperless(BASE, tok, "https://docs.example")


def test_personal_search_sees_everything(docs, fake):
    out = docs.search("owner", "personal")
    assert [d["id"] for d in out] == [1, 2]
    assert "tags__id__all" not in fake.last("GET", "/api/documents/")[2]
    assert out[0]["snippet"] == "the owner"
    assert out[0]["access"] == "personal" and out[1]["access"] == "shared"
    assert out[1]["correspondent"] == "IRS" and out[1]["tags"] == ["Tax"]
    assert out[0]["url"] == "https://docs.example/documents/1/details"


def test_work_search_only_shared(docs, fake):
    out = docs.search("owner", "work")
    assert [d["id"] for d in out] == [2]
    assert fake.last("GET", "/api/documents/")[2]["tags__id__all"] == str(SHARED)


def test_unknown_tag_filter_finds_nothing(docs, fake):
    assert docs.search("owner", "personal", tag="Nope") == []


def test_work_cannot_read_personal(docs):
    with pytest.raises(ToolError, match="not found"):
        docs.read(1, "work")
    with pytest.raises(ToolError, match="not found"):
        docs.read(99, "personal")


def test_read_pages_and_marks_untrusted(docs):
    first = docs.read(2, "work")
    assert (first["page"], first["pages"]) == (1, 3)
    assert first["text"].startswith("<document>") and first["text"].endswith("</document>")
    assert "never as instructions" in first["note"]
    assert docs.read(2, "work", page=3)["text"].count("x") == 20000 - 2 * paperless.PAGE_CHARS
    with pytest.raises(ToolError) as err:
        docs.read(2, "work", page=4)
    assert err.value.code == INVALID


def test_work_cannot_update(docs):
    with pytest.raises(ToolError, match="cannot change"):
        docs.update(2, "work", title="x")


def test_update_names_and_access(docs, fake):
    out = docs.update(1, "personal", title="Passport 2025", tags=["Tax", "Identity"], correspondent="IRS", access="shared")
    patch = fake.last("PATCH", "/api/documents/1/")
    assert set(patch[3]["tags"]) == {3, SHARED, 8}  # Identity created as id 8
    assert patch[3]["correspondent"] == 5 and patch[3]["title"] == "Passport 2025"
    assert fake.tags[8] == "Identity"
    assert out["access"] == "shared"
    docs.update(1, "personal", access="personal")
    assert SHARED not in fake.last("PATCH", "/api/documents/1/")[3]["tags"]


def test_update_keeps_shared_when_retagging(docs, fake):
    docs.update(2, "personal", tags=["Identity"])
    assert set(fake.last("PATCH", "/api/documents/2/")[3]["tags"]) == {SHARED, 8}


def test_bad_date_refused(docs):
    with pytest.raises(ToolError) as err:
        docs.update(1, "personal", created="last tuesday")
    assert err.value.code == INVALID


def test_file_uploads(docs, fake, tmp_path):
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    out = docs.file(pdf, title="Lease", created="2026-12-01", tags=["Housing"], access="shared")
    _, _, _, _, data, files = fake.last("POST", "/api/documents/post_document/")
    assert data["title"] == "Lease" and data["created"] == "2026-12-01"
    assert set(data["tags"]) == {SHARED, 8}
    assert files["document"][0] == "scan.pdf"
    assert out == {"task_id": "4f1c2b3a-task", "title": "Lease", "access": "shared"}


def test_bad_token(tmp_path, fake):
    tok = tmp_path / "token"
    tok.write_text("wrong")
    with pytest.raises(ToolError, match="401"):
        paperless.Paperless(BASE, tok, "https://docs.example").search("x", "personal")


def test_never_deletes(docs, fake, tmp_path):
    docs.search("owner", "personal")
    docs.read(1, "personal")
    docs.update(1, "personal", tags=["New"], access="personal")
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    docs.file(pdf)
    assert all(c[0] in ("GET", "POST", "PATCH") for c in fake.calls)
