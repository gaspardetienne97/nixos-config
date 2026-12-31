import json
from urllib.parse import urlsplit

import pytest

from second_brain import common, tandoor
from second_brain.common import INVALID, ToolError

BASE = "http://127.0.0.1:8785"
PAGE = "https://cooking.example.com/recipes/lentil-soup"


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeTandoor:
    def __init__(self):
        self.calls = []
        self.scrape = {
            "recipe": {"name": "Lentil soup", "servings": 4, "source_url": PAGE,
                       "image_url": "https://cooking.example.com/soup.jpg",
                       "steps": [{"instruction": "Simmer.", "ingredients": [{"food": {"name": "lentils"}}]}]},
            "images": ["https://cooking.example.com/other.jpg"],
            "duplicates": [],
        }  # fmt: skip
        self.scope = "read write"
        self.providers = True

    def __call__(self, method, url, params=None, json=None, files=None, headers=None, timeout=None, allow_redirects=None):
        parts = urlsplit(url)
        self.calls.append((method, parts.path, json, files))
        self.user_agent = headers.get("User-Agent", "")
        if headers["Authorization"] != "Bearer tda_k3y":
            return _Resp(401, {})
        write = method != "GET"
        if write and self.scope != "read write":
            return _Resp(403, {"detail": "scope"})
        if (method, parts.path) == ("GET", "/api/recipe/"):
            return _Resp(200, {"results": [{"id": 7, "name": "Lentil soup", "description": "", "servings": 4}]})
        if (method, parts.path) == ("POST", "/api/recipe-from-source/"):
            if json["url"].endswith("/broken"):
                return _Resp(400, {"error": True, "msg": "No usable data could be found."})
            if json["url"].endswith("/guarded") and "data" not in json:
                return _Resp(400, {"error": True, "msg": "The requested page could not be loaded. The server returned 403."})
            self.data = json.get("data")
            return _Resp(200, self.scrape)
        if (method, parts.path) == ("GET", "/api/ai-provider/"):
            return _Resp(200, {"results": [{"id": 3, "name": "Homelab LiteLLM"}]} if self.providers else {"results": []})
        if (method, parts.path) == ("POST", "/api/ai-import/"):
            self.ai = files
            if files.get("text", (None, ""))[1].startswith("not a recipe"):
                return _Resp(400, {"error": True, "msg": "The AI could not process your request. \n\nno recipe"})
            return _Resp(200, {**self.scrape, "recipe": {**self.scrape["recipe"], "source_url": ""}})
        if (method, parts.path) == ("POST", "/api/recipe/"):
            if "servings" in json and json["servings"] is None:
                return _Resp(400, {"servings": ["This field may not be null."]})
            return _Resp(201, {"id": 42, "servings": 1, **json})
        if (method, parts.path) == ("GET", "/api/recipe/8/"):
            return _Resp(200, {"id": 8, "name": "Fajitas", "description": "", "servings": 4, "steps": []})
        if method == "PUT" and parts.path in ("/api/recipe/42/image/", "/api/recipe/8/image/"):
            return _Resp(200, {})
        return _Resp(404, {})


@pytest.fixture
def tan(tmp_path, monkeypatch):
    fake = FakeTandoor()
    monkeypatch.setattr(tandoor.requests, "request", fake)
    tok = tmp_path / "tok"
    tok.write_text("tda_k3y\n")
    return tandoor.Tandoor(BASE, tok, "https://recipes.example.com"), fake


def test_search_links_to_tandoor(tan):
    t, _ = tan
    assert t.search("lentil", 5) == [{"id": 7, "name": "Lentil soup", "description": "", "servings": 4,
                                      "url": "https://recipes.example.com/view/recipe/7"}]  # fmt: skip


def test_import_saves_the_scraped_recipe_and_its_picture(tan):
    t, fake = tan
    out = t.import_url(f"  {PAGE} ")
    assert out["imported"] is True and out["id"] == 42 and out["name"] == "Lentil soup"
    assert out["url"] == "https://recipes.example.com/view/recipe/42"
    assert (out["steps"], out["ingredients"], out["picture"]) == (1, 1, True)
    methods = [(m, p) for m, p, _, _ in fake.calls]
    assert methods == [("POST", "/api/recipe-from-source/"), ("POST", "/api/recipe/"), ("PUT", "/api/recipe/42/image/")]
    assert fake.calls[0][2] == {"url": PAGE}
    assert fake.user_agent.startswith("Mozilla/")  # Tandoor fetches the page with it
    saved = fake.calls[1][2]  # what Tandoor parsed, with the order numbers it requires
    assert saved["name"] == "Lentil soup" and saved["steps"][0]["order"] == 0
    assert saved["steps"][0]["ingredients"][0]["order"] == 0
    assert "order" not in fake.scrape["recipe"]["steps"][0]  # the parse itself is left alone
    assert fake.calls[2][3] == {"image_url": (None, "https://cooking.example.com/soup.jpg")}


def test_a_page_imported_before_is_not_saved_twice(tan):
    t, fake = tan
    fake.scrape["duplicates"] = [{"id": 9, "name": "Lentil soup"}]
    out = t.import_url(PAGE)
    assert out == {"imported": False, "already_saved": [
        {"id": 9, "name": "Lentil soup", "url": "https://recipes.example.com/view/recipe/9"}]}  # fmt: skip
    assert [p for _, p, _, _ in fake.calls] == ["/api/recipe-from-source/"]
    assert t.import_url(PAGE, again=True)["imported"] is True


def test_unreadable_page_says_why(tan):
    t, fake = tan
    with pytest.raises(ToolError, match="could not read a recipe.*No usable data"):
        t.import_url("https://cooking.example.com/broken")
    assert len(fake.calls) == 1


def test_only_web_links(tan):
    t, fake = tan
    for bad in ("", "file:///etc/passwd", "lentil soup", "ftp://x/y"):
        with pytest.raises(ToolError) as e:
            t.import_url(bad)
        assert e.value.code == INVALID
    assert fake.calls == []


def test_read_only_token_is_explained(tan):
    t, fake = tan
    fake.scope = "read"
    with pytest.raises(ToolError, match="read write to import"):
        t.import_url(PAGE)


def test_never_deletes(tan):
    t, _ = tan
    with pytest.raises(AssertionError):
        t._call("DELETE", "recipe/1/")


def test_no_token_yet(tmp_path, monkeypatch):
    monkeypatch.setattr(tandoor.requests, "request", FakeTandoor())
    empty = tmp_path / "tok"
    empty.write_text("")
    with pytest.raises(ToolError, match="waiting for an API token"):
        tandoor.Tandoor(BASE, empty, "").search("x", 1)


def test_scraped_recipe_json_round_trips():
    # The scrape result is passed through unchanged; keep it JSON-serialisable.
    json.dumps(FakeTandoor().scrape)


def test_a_site_that_blocks_tandoor_is_fetched_here_and_parsed(tan, monkeypatch):
    t, fake = tan
    agents = []

    def fetch(url, max_bytes, user_agent=None):
        agents.append(user_agent)
        if user_agent.startswith("Mozilla/5.0 (X11; Linux x86_64; rv"):
            raise ToolError("fetch failed: 403")  # this site refuses browsers
        return common.Fetched(body=b"<html>50% off lentils</html>", content_type="text/html", final_url=url, encoding="utf-8")

    monkeypatch.setattr(tandoor.common, "fetch", fetch)
    url = "https://cooking.example.com/guarded"
    out = t.import_url(url)
    assert out["imported"] is True and out["source"] == url
    assert agents == [tandoor.FETCH_AGENTS[0], "curl/8.11.1"]  # tried in order, stopped at the first served
    assert fake.data == "%3Chtml%3E50%25%20off%20lentils%3C/html%3E"  # quoted: Tandoor unquotes it
    assert fake.calls[2][2]["source_url"] == url


def test_a_site_that_refuses_everyone_is_reported(tan, monkeypatch):
    t, fake = tan
    monkeypatch.setattr(tandoor.common, "fetch", lambda *a, **k: (_ for _ in ()).throw(ToolError("fetch failed: 403")))
    with pytest.raises(ToolError, match="refused the server"):
        t.import_url("https://cooking.example.com/guarded")
    assert [p for _, p, _, _ in fake.calls] == ["/api/recipe-from-source/"]


def test_the_browser_helper_is_the_last_resort(tan, monkeypatch):
    t, fake = tan
    t.solver_url = "http://127.0.0.1:8191"
    monkeypatch.setattr(tandoor.common, "fetch", lambda *a, **k: (_ for _ in ()).throw(ToolError("fetch failed: 403")))
    page = common.Fetched(body=b"<html>lentils</html>", content_type="text/html", final_url=PAGE, encoding="utf-8")
    monkeypatch.setattr(tandoor.solver, "fetch", lambda base, url: page)
    assert t.import_url("https://cooking.example.com/guarded")["imported"] is True
    assert fake.data == "%3Chtml%3Elentils%3C/html%3E"


def test_pasted_text_goes_through_tandoors_ai_import(tan):
    t, fake = tan
    out = t.import_ai(text="  Lentil soup\n1 cup lentils\nSimmer. ")
    assert out["imported"] is True and out["id"] == 42 and "source" not in out
    assert fake.ai == {"ai_provider_id": (None, "3"), "recipe_id": (None, ""), "file": (None, ""),
                       "text": (None, "Lentil soup\n1 cup lentils\nSimmer.")}  # fmt: skip
    assert [(m, p) for m, p, _, _ in fake.calls][:3] == [
        ("GET", "/api/ai-provider/"), ("POST", "/api/ai-import/"), ("POST", "/api/recipe/")]
    assert fake.calls[2][2]["steps"][0]["order"] == 0  # saved the same way as a page


def test_a_photo_is_uploaded_to_the_ai_import(tan, tmp_path):
    t, fake = tan
    photo = tmp_path / "card.jpg"
    photo.write_bytes(b"\xff\xd8jpeg")
    assert t.import_ai(file=photo)["imported"] is True
    assert fake.ai["file"] == ("card.jpg", b"\xff\xd8jpeg") and "text" not in fake.ai


def test_ai_import_errors_are_explained(tan):
    t, fake = tan
    with pytest.raises(ToolError, match="could not read a recipe from that: The AI could not process"):
        t.import_ai(text="not a recipe at all")
    fake.providers = False
    with pytest.raises(ToolError, match="no AI provider"):
        t.import_ai(text="Lentil soup")
    with pytest.raises(ToolError) as err:
        t.import_ai(text="   ")
    assert err.value.code == INVALID


@pytest.fixture
def web(monkeypatch):
    """Picture links: .jpg answers as an image; pages carry og:image unless /bare."""
    def content_type(url):
        return "image/jpeg" if url.endswith(".jpg") else "text/html"

    def fetch(url, max_bytes=None, user_agent=None):
        if url.endswith("/gone"):
            raise ToolError("fetch failed: 404")
        meta = "" if url.endswith("/bare") else '<meta property="og:image" content="/wp/fajitas-1200.jpg">'
        html = f"<html><head><title>Fajitas</title>{meta}</head><body>Fajitas</body></html>"
        return common.Fetched(body=html.encode(), content_type="text/html; charset=utf-8", final_url=url, encoding="utf-8")

    monkeypatch.setattr(common, "content_type", content_type)
    monkeypatch.setattr(common, "fetch", fetch)


def test_a_picture_link_replaces_the_found_one(tan, web):
    t, fake = tan
    t.import_ai(text="Fajitas\n1 lb steak\nSear.", image=" https://pics.example.com/fajitas.jpg ")
    assert fake.calls[-1][3] == {"image_url": (None, "https://pics.example.com/fajitas.jpg")}
    with pytest.raises(ToolError) as err:
        t.import_url(PAGE, again=True, image="file:///etc/passwd")
    assert err.value.code == INVALID


def test_text_longer_than_tandoors_columns_is_cut_to_fit():
    recipe = {"name": "n" * 300, "description": "d" * 900, "servings_text": "4 generous servings, or 6 as a side",
              "keywords": [{"name": "k" * 80}],
              "steps": [{"name": "s" * 200, "instruction": "i" * 5000,
                         "ingredients": [{"note": "x" * 400, "food": {"name": "f" * 200}, "unit": {"name": "cup"}}]}]}  # fmt: skip
    out = tandoor._numbered(recipe)
    assert (len(out["name"]), len(out["description"])) == (128, 512) and len(out["servings_text"]) <= 32
    assert out["description"].endswith("…") and len(out["keywords"][0]["name"]) == 64
    step = out["steps"][0]
    assert len(step["name"]) == 128 and len(step["instruction"]) == 5000  # instructions have no limit
    ing = step["ingredients"][0]
    assert (len(ing["note"]), len(ing["food"]["name"]), ing["unit"]["name"]) == (256, 128, "cup")
    assert len(recipe["name"]) == 300  # the parse itself is left alone


def test_a_recipe_without_a_serving_count_is_saved_and_says_so(tan):
    t, fake = tan
    fake.scrape["recipe"]["servings"] = None
    out = t.import_url(PAGE)
    assert out["imported"] is True and out["servings"] == 1 and "no serving count" in out["servings_note"]
    fake.scrape["recipe"]["servings_text"] = "Serves 4-6"
    out = t.import_url(PAGE)
    assert out["servings"] == 4 and "servings_note" not in out


def test_nulls_tandoor_refuses_are_left_to_its_defaults():
    out = tandoor._numbered({
        "name": "Soup", "description": None, "servings": None, "servings_text": None, "working_time": None,
        "waiting_time": None, "keywords": None,
        "steps": [{"name": None, "instruction": "Simmer.", "time": None, "ingredients": None},
                  {"instruction": "Eat.", "ingredients": [
                      {"food": {"name": "salt"}, "unit": {"name": None}, "amount": None, "note": None}]}],
    })  # fmt: skip
    assert out == {
        "name": "Soup", "description": None,
        "steps": [{"instruction": "Simmer.", "ingredients": [], "order": 0},
                  {"instruction": "Eat.", "order": 1, "ingredients": [
                      {"food": {"name": "salt"}, "unit": None, "amount": 0, "note": None, "order": 0}]}],
    }  # fmt: skip


def test_a_recipe_page_link_gives_the_pages_own_picture(tan, web):
    t, fake = tan
    out = t.import_ai(text="Fajitas\n1 lb steak\nSear.", image="https://blog.example.com/sheet-pan-fajitas/")
    assert fake.calls[-1][3] == {"image_url": (None, "https://blog.example.com/wp/fajitas-1200.jpg")}
    assert out["picture"] is True


def test_a_picture_that_cannot_be_found_still_saves_the_recipe(tan, web):
    t, fake = tan
    out = t.import_ai(text="Fajitas\n1 lb steak\nSear.", image="https://blog.example.com/bare")
    assert out["imported"] is True and out["picture"] is False
    assert "direct image link" in out["picture_error"]
    assert not any(c[0] == "PUT" for c in fake.calls)


def test_a_saved_recipe_gets_a_picture(tan, web):
    t, fake = tan
    out = t.set_picture(8, "https://blog.example.com/sheet-pan-fajitas/")
    assert (out["id"], out["picture"], out["image"]) == (8, True, "https://blog.example.com/wp/fajitas-1200.jpg")
    assert fake.calls[-1][:2] == ("PUT", "/api/recipe/8/image/")
    t.set_picture(8, "https://pics.example.com/f.jpg")
    assert fake.calls[-1][3] == {"image_url": (None, "https://pics.example.com/f.jpg")}
    for bad, code in (("file:///etc/passwd", INVALID), ("https://blog.example.com/gone", None)):
        with pytest.raises(ToolError) as err:
            t.set_picture(8, bad)
        assert code is None or err.value.code == code
    with pytest.raises(ToolError):
        t.set_picture(99, "https://pics.example.com/f.jpg")  # no such recipe
