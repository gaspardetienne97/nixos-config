import pytest
import requests

from second_brain import linkwarden
from second_brain.common import INVALID, ToolError

PAGE = "https://www.example.com/essay/"
NONE = (200, {"data": {"links": []}})
SAVED = {"id": 4, "name": "Essay", "url": PAGE, "tags": [{"id": 1, "name": "writing"}], "createdAt": "2026-12-29T10:00:00.000Z"}


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


@pytest.fixture
def lw(tmp_path, monkeypatch):
    calls, answers = [], []

    def request(method, url, headers=None, timeout=None, allow_redirects=None, **kw):
        assert headers == {"Authorization": "Bearer t0ken"}
        calls.append((method, url.removeprefix("http://127.0.0.1:8786/api/v1/"), kw))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Resp(*answer)

    monkeypatch.setattr(linkwarden.requests, "request", request)
    tok = tmp_path / "tok"
    tok.write_text("t0ken\n")
    return linkwarden.Linkwarden("http://127.0.0.1:8786", tok, "https://links.example.com"), calls, answers


def test_save_returns_the_archive_link(lw):
    client, calls, answers = lw
    answers += [NONE, (200, {"response": SAVED})]
    out = client.save(f" {PAGE} ", "Essay", ["writing", "writing", " ", "x" * 60], "On  writing")
    assert out["saved"] is True and out["url"] == "https://links.example.com/links/4" and out["tags"] == ["writing"]
    method, path, kw = calls[1]
    assert (method, path) == ("POST", "links")
    assert kw["json"]["url"] == PAGE and kw["json"]["description"] == "On writing"
    assert [t["name"] for t in kw["json"]["tags"]] == ["writing", "x" * 49 + "…"]


def test_a_link_saved_before_is_found_not_duplicated(lw):
    client, calls, answers = lw
    other = {**SAVED, "id": 9, "url": "https://example.com/essay/part-2"}
    answers.append((200, {"data": {"links": [other, SAVED]}}))
    out = client.save("https://example.com/essay")
    assert out["saved"] is False and out["id"] == 4
    assert [c[0] for c in calls] == ["GET"] and calls[0][2]["params"]["searchQueryString"] == "example.com/essay"


def test_a_duplicate_that_search_misses_is_still_no_error(lw):
    client, _, answers = lw
    answers += [NONE, (409, {"response": "Link already exists"})]
    assert client.save(PAGE) == {"saved": False, "source_url": PAGE}


@pytest.mark.parametrize("url", ["", "ftp://example.com/x", "javascript:alert(1)", "https://", "https://e.com/" + "a" * 2048])
def test_only_web_links(lw, url):
    client, calls, _ = lw
    with pytest.raises(ToolError) as e:
        client.save(url)
    assert e.value.code == INVALID and not calls


def test_failures_are_plain(lw):
    client, _, answers = lw
    for answer, says in [
        ((401, {"response": "You must be logged in."}), "refused the API token"),
        ((400, {"response": "Collection is not accessible."}), "HTTP 400: Collection is not accessible."),
        ((502, None), "HTTP 502"),
        (requests.ConnectionError(), "did not answer"),
    ]:
        answers += [NONE, answer]
        with pytest.raises(ToolError, match=says):
            client.save(PAGE)
    client.token_file.write_text("")
    with pytest.raises(ToolError, match="no API token"):
        client.save(PAGE)


def test_search(lw):
    client, _, answers = lw
    answers.append((200, {"data": {"links": [SAVED, {**SAVED, "id": 5}]}}))
    assert [x["id"] for x in client.search("essay", 1)] == [4]
    with pytest.raises(ToolError):
        client.search("essay", 0)
