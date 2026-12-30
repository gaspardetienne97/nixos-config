import pytest
import requests

from second_brain import article, common, solver
from second_brain.common import ToolError

URL = "https://blog.example/post"
SOLVER = "http://127.0.0.1:8191"
HTML = "<html><head><title>Post</title></head><body><article>" + "<p>A sentence worth reading in full.</p>" * 20 + "</article></body></html>"


@pytest.fixture
def solved(web, monkeypatch):
    web.host("blog.example", "93.184.216.34")
    web.page(URL, status=403)
    asked = []
    answer = {"status": "ok", "solution": {"status": 200, "url": URL, "response": HTML}}

    class Resp:
        def json(self):
            return answer

    def post(url, **kw):
        asked.append((url, kw["json"]["url"]))
        return Resp()

    monkeypatch.setattr(requests, "post", post)
    return asked, answer


def test_a_blocked_page_is_read_through_the_browser(solved):
    asked, _ = solved
    got = article.extract_article(URL, SOLVER)
    assert "worth reading" in got["text"] and got["meta"]["source_url"] == URL
    assert asked == [(SOLVER + "/v1", URL)]


def test_only_a_blocked_page_goes_to_the_browser(solved, web):
    asked, _ = solved
    with pytest.raises(ToolError, match="403"):
        article.extract_article(URL)  # no solver configured
    web.page(URL, status=404)
    with pytest.raises(ToolError, match="404"):
        article.extract_article(URL, SOLVER)
    web.page(URL, HTML.encode(), Content_Type="text/html")
    article.extract_article(URL, SOLVER)
    assert asked == []


def test_the_browser_is_never_sent_to_a_private_address(solved, web):
    asked, answer = solved
    web.host("nas.example", "192.168.1.5")
    with pytest.raises(ToolError, match="private or local"):
        solver.fetch(SOLVER, "https://nas.example/")
    assert asked == []
    answer["solution"]["url"] = "http://127.0.0.1:8080/"
    with pytest.raises(ToolError, match="private or local"):
        solver.fetch(SOLVER, URL)


def test_failures_are_plain(solved, monkeypatch):
    _, answer = solved
    answer["solution"]["status"] = 403
    with pytest.raises(ToolError, match="refused the browser too: HTTP 403"):
        solver.fetch(SOLVER, URL)
    answer.clear()
    answer.update(status="error", message="timeout")
    with pytest.raises(ToolError, match="bot check"):
        solver.fetch(SOLVER, URL)

    def down(*a, **k):
        raise requests.ConnectionError

    monkeypatch.setattr(common.requests, "post", down)
    with pytest.raises(ToolError, match="did not answer"):
        solver.fetch(SOLVER, URL)


@pytest.mark.parametrize("url", [
    "https://www.reddit.com/r/x/comments/1/t/", "https://old.reddit.com/r/x/comments/1/", "https://redd.it/1", "https://reddit.com/r/x/s/ab",
])  # fmt: skip
def test_reddit_is_refused_plainly_and_never_sent_to_the_browser(solved, url):
    asked, _ = solved
    with pytest.raises(ToolError, match="send it as a PDF"):
        article.extract_article(url, SOLVER)
    assert asked == []


def test_a_picture_on_reddits_image_host_still_loads(web):
    web.host("i.redd.it", "93.184.216.34")
    web.page("https://i.redd.it/a.png", b"png", Content_Type="image/png")
    assert common.fetch("https://i.redd.it/a.png").body == b"png"
