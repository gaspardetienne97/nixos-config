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


def test_tracking_does_not_make_a_link_new(lw):
    client, calls, answers = lw
    answers.append((200, {"data": {"links": [{**SAVED, "url": PAGE + "?gi=0a1b2c3d4e5f"}]}}))
    assert client.save(PAGE)["id"] == 4
    answers += [NONE, (200, {"data": {"links": [{**SAVED, "url": "https://example.com/p?utm_source=x&id=7"}]}})]
    assert client.save("https://example.com/p?id=7")["id"] == 4
    assert [c[2]["params"]["searchQueryString"] for c in calls[1:]] == ["example.com/p?id=7", "example.com/p"]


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


def _link(i, url=None, **kw):
    return {"id": i, "url": url or f"https://example.com/{i}", "collectionId": 1, "description": "", "tags": [], **kw}


def _page(*links, cursor=None):
    return (200, {"data": {"links": list(links), "nextCursor": cursor}})


NO_FEEDS = (200, {"response": []})


@pytest.fixture
def feed(lw, tmp_path):
    client, calls, answers = lw
    got = []
    f = linkwarden.Feed(client, tmp_path / "state" / "feed.json")
    return f, answers, got, lambda url, comment: got.append((url, comment))


def test_feed_starts_from_now_and_queues_each_new_link_once(feed):
    f, answers, got, queue = feed
    answers.append(_page(_link(3), _link(2)))
    assert f.queue_new(queue) == {"queued": 0, "skipped": 0} and not got
    answers += [_page(_link(5, description="read  this"), _link(4), _link(3)), NO_FEEDS]
    assert f.queue_new(queue) == {"queued": 2, "skipped": 0}
    assert got == [("https://example.com/4", ""), ("https://example.com/5", "read this")]
    answers.append(_page(_link(5), _link(4)))
    assert f.queue_new(queue)["queued"] == 0 and len(got) == 2


def test_feed_queues_the_address_without_tracking(feed):
    f, answers, got, queue = feed
    f._store(1, set())
    answers += [_page(_link(2, url="https://example.com/a?gi=0a1b2c3d4e5f")), NO_FEEDS]
    f.queue_new(queue)
    assert got == [("https://example.com/a", "")]


def test_feed_reads_every_page(feed):
    f, answers, got, queue = feed
    f._store(1, set())
    answers += [_page(_link(4), _link(3), cursor=3), _page(_link(2), _link(1)), NO_FEEDS]
    assert f.queue_new(queue)["queued"] == 3


def test_feed_leaves_out_what_the_owner_did_not_pick(feed):
    f, answers, got, queue = feed
    f._store(1, set())
    answers += [NONE, (200, {"response": {**SAVED, "id": 2}})]
    f.save(PAGE)  # the assistant's own
    new = [
        _link(8), _link(7, url="https://example.com/a b·c"), _link(6, tags=[{"name": "No-Note"}]),
        _link(5, collectionId=9), _link(4, importDate="2020-01-01T00:00:00Z"), {**_link(3), "url": None}, _link(2),
    ]  # fmt: skip
    answers += [_page(*new), (200, {"response": [{"id": 1, "collectionId": 9}]})]
    assert f.queue_new(queue) == {"queued": 2, "skipped": 5}
    assert [u for u, _ in got] == ["https://example.com/a%20b%C2%B7c", "https://example.com/8"]


def test_feed_ignores_a_bulk_import(feed):
    f, answers, got, queue = feed
    f._store(0, set())
    many = [_link(i) for i in range(linkwarden.BULK + 1, 0, -1)]
    answers += [_page(*many), NO_FEEDS]
    assert f.queue_new(queue)["queued"] == 0 and not got
    assert f._load() == (linkwarden.BULK + 1, set())


def test_feed_retries_after_a_failure_and_passes_over_a_refused_url(feed):
    f, answers, got, _ = feed
    f._store(0, set())

    def queue(url, comment):
        if url.endswith("/1"):
            raise ToolError("a link needs an http(s) url", code=INVALID)
        if url.endswith("/3") and len(got) == 1:
            got.append("busy")
            raise ToolError("vault is busy")
        got.append(url)

    page = _page(_link(3), _link(2), _link(1))
    answers += [page, NO_FEEDS]
    with pytest.raises(ToolError, match="busy"):
        f.queue_new(queue)
    answers += [page, NO_FEEDS]
    f.queue_new(queue)
    assert got == ["https://example.com/2", "busy", "https://example.com/3"]
