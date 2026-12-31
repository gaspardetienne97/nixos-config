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
                                      "picture": False, "url": "https://recipes.example.com/view/recipe/7"}]  # fmt: skip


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


FLAGS = {"fail_after": 0, "ignore": False}
SOUP = {
    "id": 8, "name": "Soup", "description": "", "servings": 1, "servings_text": "", "image": None,
    "steps": [
        {"id": 80, "instruction": "Simmer.", "step_recipe": None, "ingredients": [
            {"id": 800, "food": {"id": 1, "name": "flour"}, "unit": {"id": 2, "name": "cup"}, "amount": 20.0,
             "note": "sifted", "order": 0, "is_header": False, "no_amount": False},
            {"id": 801, "food": {"id": 3, "name": "For the sauce"}, "unit": None, "amount": 0.0,
             "note": "", "order": 1, "is_header": False, "no_amount": True},
        ]},
        {"id": 81, "instruction": "Serve.", "step_recipe": None, "ingredients": []},
    ],
}  # fmt: skip


@pytest.fixture
def book(tmp_path, monkeypatch):
    """A Tandoor holding SOUP that applies PATCHes; `writes` is what was sent."""
    recipe, writes = json.loads(json.dumps(SOUP)), []

    def request(method, url, params=None, json=None, **_):
        kind, pk = urlsplit(url).path.strip("/").split("/")[1:3]
        if method == "GET":
            return _Resp(200, recipe)
        assert method == "PATCH"
        if FLAGS["fail_after"] and len(writes) == FLAGS["fail_after"]:
            return _Resp(500, None)
        writes.append((f"{kind}/{pk}", json))
        if FLAGS["ignore"]:
            return _Resp(200, {})
        if kind == "recipe":
            recipe.update(json)
        elif kind == "step":
            step = next(s for s in recipe["steps"] if s["id"] == int(pk))
            step.update({**json, **({"ingredients": [{"id": 900 + n, **i} for n, i in enumerate(json["ingredients"])]}
                                    if "ingredients" in json else {})})  # fmt: skip
        else:
            next(i for s in recipe["steps"] for i in s["ingredients"] if i["id"] == int(pk)).update(json)
        return _Resp(200, {})

    FLAGS.update(fail_after=0, ignore=False)
    monkeypatch.setattr(tandoor.requests, "request", request)
    tok = tmp_path / "tok"
    tok.write_text("tda_k3y")
    return tandoor.Tandoor(BASE, tok, "https://recipes.example.com"), writes


def test_an_edit_writes_only_what_changes_and_shows_old_and_new(book):
    t, writes = book
    out = t.edit(8, {"name": "Soup", "servings": 6, "steps": [{"id": 80, "ingredients": [{"id": 800, "amount": 2, "unit": "cup"}]}]})
    assert writes == [("recipe/8", {"servings": 6}), ("ingredient/800", {"amount": 2, "no_amount": False})]
    assert out["edited"] is True and "not_saved" not in out and out["servings"] == 6
    assert out["changed"] == [
        {"field": "servings", "before": 1, "after": 6},
        {"field": "ingredient", "id": 800, "before": {"amount": 20.0}, "after": {"amount": 2}},
    ]
    assert out["steps"][0]["ingredients"][0] == {"id": 800, "food": "flour", "amount": 2, "unit": "cup", "note": "sifted"}


def test_changing_a_food_never_renames_it_for_other_recipes(book):
    t, writes = book
    t.edit(8, {"steps": [{"id": 80, "ingredients": [{"id": 800, "food": "rice flour", "unit": None}]}]})
    assert writes == [("ingredient/800", {"food": {"name": "rice flour"}, "unit": None})]


def test_ingredients_are_added_and_removed_before_single_edits(book):
    t, writes = book
    out = t.edit(8, {"steps": [{"id": 80, "instruction": "Simmer 1 hour.", "ingredients": [
        {"id": 800, "amount": 2}, {"id": 801, "remove": True}, {"food": "salt", "amount": 1, "unit": "tsp"}]}]})  # fmt: skip
    assert [w[0] for w in writes] == ["step/80", "ingredient/800"]
    sent = writes[0][1]
    assert sent["instruction"] == "Simmer 1 hour."
    assert [(i.get("id"), i["food"], i["order"]) for i in sent["ingredients"]] == [
        (800, {"id": 1, "name": "flour"}, 0), (None, {"name": "salt"}, 2)]  # fmt: skip
    assert [i["food"] for i in out["steps"][0]["ingredients"]] == ["flour", "salt"] and "not_saved" not in out


def test_an_edit_that_says_the_same_writes_nothing(book):
    t, writes = book
    assert t.edit(8, {"servings": 1, "steps": [{"id": 80, "ingredients": [{"id": 800, "amount": 20}]}]})["edited"] is False
    assert writes == []


@pytest.mark.parametrize("changes", [
    {"private": True}, {"name": " "}, {"servings": 0}, {"servings": 2.5}, {"servings": True}, {"name": "x" * 129}, {"steps": {}},
    {"steps": [{"id": 99, "instruction": "x"}]}, {"steps": [{"id": 80}, {"id": 80}]},
    {"steps": [{"id": 81, "ingredients": [{"id": 800, "amount": 1}]}]},
    {"steps": [{"id": 80, "ingredients": [{"amount": 1}]}]},
    {"steps": [{"id": 80, "ingredients": [{"id": 800, "amount": "2"}]}]},
    {"steps": [{"id": 80, "ingredients": [{"id": 800, "amount": -1}]}]},
    {"steps": [{"id": 80, "ingredients": [{"id": 800, "remove": True, "amount": 1}]}]},
])  # fmt: skip
def test_a_bad_edit_is_refused_before_anything_is_written(book, changes):
    t, writes = book
    with pytest.raises(ToolError) as err:
        t.edit(8, {"description": "new", **changes})
    assert err.value.code == INVALID and writes == []


def test_a_failure_midway_says_how_far_it_got(book):
    t, writes = book
    FLAGS["fail_after"] = 1
    with pytest.raises(ToolError, match="1 of 2 writes were made"):
        t.edit(8, {"servings": 6, "steps": [{"id": 81, "instruction": "Eat."}]})


def test_a_change_tandoor_ignores_is_reported(book):
    t, _ = book
    FLAGS["ignore"] = True
    assert t.edit(8, {"servings": 6})["not_saved"] == [{"field": "servings", "before": 1, "after": 6}]


def test_every_recipe_without_a_picture_is_found(tmp_path, monkeypatch):
    pages = {1: ([{"id": 1, "name": "A", "image": "/a.jpg"}, {"id": 2, "name": "B", "image": None}], "more"),
             2: ([{"id": 3, "name": "C", "image": None}], None)}  # fmt: skip
    monkeypatch.setattr(tandoor.requests, "request", lambda *a, params=None, **k: _Resp(
        200, {"results": pages[params["page"]][0], "next": pages[params["page"]][1]}))  # fmt: skip
    tok = tmp_path / "tok"
    tok.write_text("tda_k3y")
    found = tandoor.Tandoor(BASE, tok, "https://recipes.example.com").search("", 10, no_picture=True)
    assert [r["id"] for r in found] == [2, 3]
