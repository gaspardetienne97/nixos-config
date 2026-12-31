"""The owner's recipes through Tandoor's scoped REST API: search, read, and
import from a web page (Tandoor's own importer does the scraping)."""

import copy
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import requests
import trafilatura

from . import common, solver
from .common import INVALID, ToolError, without_tracking

# The clients tried, in order, when a site refuses Tandoor's own fetch.
FETCH_AGENTS = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
    "curl/8.11.1",
    common.USER_AGENT,
)
PAGE_MAX_BYTES = 8 * 2**20


def _blocked(body: dict[str, Any]) -> bool:
    """Tandoor's "could not be loaded / returned 403" answer: the site, not the page, failed."""
    msg = body.get("msg")
    return bool(body.get("error")) and isinstance(msg, str) and (
        "could not be loaded" in msg or "Connection Refused" in msg
    )


def _fetch_page(url: str, solver_url: str = "") -> str | None:
    """The page's HTML from the first client the site serves, a real browser
    (FlareSolverr) last; None if it refuses them all."""
    for agent in FETCH_AGENTS:
        try:
            page = common.fetch(url, PAGE_MAX_BYTES, user_agent=agent)
        except ToolError:
            continue
        if "html" in page.content_type or not page.content_type:
            return page.body.decode(page.encoding or "utf-8", errors="replace")
    if solver_url:
        try:
            return solver.fetch(solver_url, url).body.decode()
        except ToolError:
            pass
    return None


PICTURE_PAGE_MAX_BYTES = 4 * 2**20


def _picture(link: str) -> str:
    """A direct image URL for `link`: the link itself when it is a picture, else
    the picture the page names for itself (og:image or twitter:image), which is
    what sharing the page would show. Tandoor's image endpoint only takes images."""
    link = link.strip()
    if urlsplit(link).scheme not in ("http", "https"):
        raise ToolError("The picture must be an http(s) link.", code=INVALID)
    if common.content_type(link).startswith("image/"):
        return link
    try:
        page = common.fetch(link, PICTURE_PAGE_MAX_BYTES)
    except ToolError:
        raise ToolError("Could not open the picture link.") from None
    if page.content_type.startswith("image/"):
        return page.final_url
    if page.content_type and "html" not in page.content_type:
        raise ToolError("The picture link is neither an image nor a web page.")
    html = page.body.decode(page.encoding or "utf-8", errors="replace")
    meta = trafilatura.extract_metadata(html, default_url=page.final_url)
    found = urljoin(page.final_url, meta.image.strip()) if meta and meta.image and meta.image.strip() else ""
    if urlsplit(found).scheme not in ("http", "https"):
        raise ToolError("That page names no picture; send a direct image link instead.")
    return found


# Tandoor's column limits (models.py, 2.7.2). Its parsers, the AI import above
# all, can return longer text, which POST /api/recipe/ refuses with a 400.
RECIPE_LIMITS = {"name": 128, "description": 512, "servings_text": 32, "source_url": 1024}
STEP_LIMITS = {"name": 128}
INGREDIENT_LIMITS = {"note": 256, "original_text": 512}
NAME_LIMITS = {"food": 128, "unit": 128}
KEYWORD_LIMIT = 64


def _clip(obj: dict[str, Any], limits: dict[str, int]) -> None:
    for field, limit in limits.items():
        if isinstance(obj.get(field), str) and len(obj[field]) > limit:
            obj[field] = obj[field][: limit - 1].rstrip() + "…"


# Fields that have a default in Tandoor but refuse null ("may not be null"):
# left out, they get that default. Its parsers return null for what a page
# does not say.
RECIPE_DEFAULTED = ("servings", "servings_text", "working_time", "waiting_time", "diameter", "diameter_text",
                    "internal", "show_ingredient_overview", "private", "keywords", "properties")  # fmt: skip
STEP_DEFAULTED = ("name", "instruction", "time", "show_as_header", "show_ingredients_table")
INGREDIENT_DEFAULTED = ("is_header", "no_amount")


def _drop_nulls(obj: dict[str, Any], fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in obj and obj[field] is None:
            del obj[field]


def _fill_servings(recipe: dict[str, Any]) -> None:
    """A missing serving count is read from its text ("Serves 4-6" is 4)."""
    if recipe.get("servings") is None and (found := re.search(r"\d+", recipe.get("servings_text") or "")):
        if 0 < int(found.group()) <= 1000:
            recipe["servings"] = int(found.group())


def _numbered(recipe: dict[str, Any]) -> dict[str, Any]:
    """Ready for Tandoor's create endpoint, which refuses what its own parsers
    return: null step and ingredient `order` (numbered as its web importer
    does), text longer than its columns (cut to fit), and null where it wants
    a value (left to Tandoor's default)."""
    recipe = copy.deepcopy(recipe)
    _fill_servings(recipe)
    _drop_nulls(recipe, RECIPE_DEFAULTED)
    _clip(recipe, RECIPE_LIMITS)
    for keyword in recipe.get("keywords") or []:
        if isinstance(keyword, dict):
            _clip(keyword, {"name": KEYWORD_LIMIT})
    for i, step in enumerate(recipe.get("steps") or []):
        _clip(step, STEP_LIMITS)
        _drop_nulls(step, STEP_DEFAULTED)
        if step.get("ingredients") is None:
            step["ingredients"] = []
        if step.get("order") is None:
            step["order"] = i
        for j, ingredient in enumerate(step["ingredients"]):
            _clip(ingredient, INGREDIENT_LIMITS)
            _drop_nulls(ingredient, INGREDIENT_DEFAULTED)
            if ingredient.get("amount") is None:
                ingredient["amount"] = 0  # required, and 0 is Tandoor's "no amount"
            for field, limit in NAME_LIMITS.items():
                if isinstance(ingredient.get(field), dict):
                    _clip(ingredient[field], {"name": limit})
                    if not ingredient[field].get("name"):
                        ingredient[field] = None
            if ingredient.get("order") is None:
                ingredient["order"] = j
    return recipe

IMPORT_TIMEOUT = 60  # Tandoor fetches and parses the page itself
AI_TIMEOUT = 180  # the AI import waits on the model (ChatGPT through the gateway)
TEXT_MAX = 50_000
# Tandoor fetches the page with the caller's User-Agent; recipe sites refuse
# python-requests (403 from Allrecipes, Serious Eats) but serve a browser.
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


class Tandoor:
    def __init__(self, url: str, token_file: Path, public_url: str, solver_url: str = ""):
        self.url = url
        self.solver_url = solver_url
        self.token_file = token_file
        self.public_url = public_url

    def _call(self, method: str, path: str, *, params: dict[str, Any] | None = None,
              json: Any = None, files: Any = None, timeout: int = 15) -> requests.Response:  # fmt: skip
        assert method in ("GET", "POST", "PUT"), method  # nothing here deletes
        try:
            token = self.token_file.read_text().strip()
        except OSError:
            token = ""
        if not token:
            raise ToolError("Tandoor is waiting for an API token.")
        try:
            response = requests.request(
                method,
                f"{self.url}/api/{path}",
                params=params,
                json=json,
                files=files,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": BROWSER_UA},
                timeout=timeout,
                allow_redirects=False,
            )
        except requests.RequestException:
            raise ToolError("Tandoor did not answer.") from None
        if response.status_code in (401, 403):
            raise ToolError("Tandoor denied access. Check the API token, its scope (read write to import) and its active space.")
        if response.status_code == 404:
            raise ToolError("Recipe not found.")
        return response

    def _json(self, response: requests.Response, *ok: int) -> dict[str, Any]:
        if response.status_code not in ok:
            why = ""
            if response.status_code == 400:  # validation errors: which field Tandoor refused
                try:
                    why = ": " + json.dumps(response.json(), ensure_ascii=False)[:500]
                except ValueError:
                    pass
            raise ToolError(f"Tandoor returned HTTP {response.status_code}{why}.")
        try:
            return response.json()
        except ValueError:
            raise ToolError("Tandoor did not return a recipe response.") from None

    def _get(self, recipe_path: str, **params: Any) -> dict[str, Any]:
        return self._json(self._call("GET", f"recipe/{recipe_path}", params=params), 200)

    def _summary(self, recipe: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": recipe["id"],
            "name": recipe["name"],
            "description": recipe.get("description"),
            "servings": recipe.get("servings"),
            "url": f"{self.public_url}/view/recipe/{recipe['id']}",
        }

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 25:
            raise ToolError("Recipe search limit must be between 1 and 25.", code=INVALID)
        page = self._get("", query=query, page_size=limit)
        return [self._summary(recipe) for recipe in page["results"][:limit]]

    def read(self, recipe_id: int) -> dict[str, Any]:
        if recipe_id < 1:
            raise ToolError("A recipe ID must be positive.", code=INVALID)
        recipe = self._get(f"{recipe_id}/")
        steps = [
            {
                "instruction": step["instruction"],
                "ingredients": [
                    {
                        "food": (ingredient.get("food") or {}).get("name"),
                        "amount": ingredient.get("amount"),
                        "unit": (ingredient.get("unit") or {}).get("name"),
                        "note": ingredient.get("note"),
                    }
                    for ingredient in step["ingredients"]
                ],
            }
            for step in recipe["steps"]
        ]
        return {**self._summary(recipe), "steps": steps}

    def _parse(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Tandoor's importer: {"url"} fetches the page itself, {"url", "data"} parses given HTML."""
        response = self._call("POST", "recipe-from-source/", json=payload, timeout=IMPORT_TIMEOUT)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code != 200 and not body.get("error"):
            body = {"error": True, "msg": f"HTTP {response.status_code}"}
        return body

    def _ai_provider(self) -> int:
        """The space's AI provider for imports (the homelab's LiteLLM gateway)."""
        providers = self._json(self._call("GET", "ai-provider/"), 200)
        items = providers.get("results", providers) if isinstance(providers, dict) else providers
        if not items:
            raise ToolError("Tandoor has no AI provider set up, so it cannot read recipes from text or photos.")
        return int(items[0]["id"])

    def import_ai(self, *, text: str | None = None, file: Path | None = None, again: bool = False,
                  image: str | None = None) -> dict[str, Any]:  # fmt: skip
        """Save a recipe written out in text, or shown in a photo or PDF, into
        Tandoor: its AI import reads it into a structured recipe."""
        if (text is None) == (file is None):
            raise ToolError("Give the recipe's text or a file, not both.", code=INVALID)
        if text is not None:
            text = text.strip()
            if not 0 < len(text) <= TEXT_MAX:
                raise ToolError(f"The recipe text must be 1 to {TEXT_MAX} characters.", code=INVALID)
        data = {"ai_provider_id": str(self._ai_provider()), "recipe_id": ""}
        if text is not None:
            # Tandoor reads validated_data["file"] even for text (KeyError, HTTP 500
            # in 2.7.2); an empty form field validates to None.
            files: Any = {**{k: (None, v) for k, v in data.items()}, "text": (None, text), "file": (None, "")}
        else:
            assert file is not None
            files = {**{k: (None, v) for k, v in data.items()}, "file": (file.name, file.read_bytes())}
        response = self._call("POST", "ai-import/", files=files, timeout=AI_TIMEOUT)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if response.status_code != 200 or body.get("error") or not body.get("recipe"):
            msg = body.get("msg") if isinstance(body.get("msg"), str) else f"HTTP {response.status_code}"
            raise ToolError(f"Tandoor's AI could not read a recipe from that: {msg.strip()}")
        return self._save(body, None, again, image)

    def import_url(self, url: str, again: bool = False, image: str | None = None) -> dict[str, Any]:
        """Save the recipe on a web page (or a YouTube video) into Tandoor.
        A page already imported is not saved twice unless `again`."""
        url = without_tracking((url or "").strip())
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ToolError("Give the recipe's http(s) link.", code=INVALID)

        body = self._parse({"url": url})
        if _blocked(body):
            # The site refused Tandoor's fetch. Sites block different clients
            # (Budget Bytes refuses browser UAs, Allrecipes refuses curl), so
            # fetch the page here with each in turn and let Tandoor parse it.
            html = _fetch_page(url, self.solver_url)
            if html is None:
                raise ToolError("The recipe site refused the server's requests (bot protection), so nothing was imported.")
            body = self._parse({"url": url, "data": quote(html)})  # Tandoor unquotes `data`
            if body.get("recipe"):
                body["recipe"]["source_url"] = url  # parsed from HTML, Tandoor does not know the page
        if body.get("error") or not body.get("recipe"):
            msg = body.get("msg") if isinstance(body.get("msg"), str) else None
            raise ToolError(f"Tandoor could not read a recipe from that page{': ' + msg if msg else ''}.")

        return self._save(body, url, again, image)

    def _save(self, body: dict[str, Any], source: str | None, again: bool, image: str | None = None) -> dict[str, Any]:
        """Create the parsed recipe; `image` (a picture, or a page showing one) replaces the one found."""
        if image is not None and urlsplit(image.strip()).scheme not in ("http", "https"):
            raise ToolError("The picture must be an http(s) link to an image.", code=INVALID)
        duplicates = body.get("duplicates") or []
        if duplicates and not again:
            return {
                "imported": False,
                "already_saved": [
                    {"id": d["id"], "name": d["name"], "url": f"{self.public_url}/view/recipe/{d['id']}"}
                    for d in duplicates
                ],
            }

        recipe = _numbered(body["recipe"])
        created = self._json(self._call("POST", "recipe/", json=recipe, timeout=IMPORT_TIMEOUT), 200, 201)

        # The recipe is saved either way; a picture that fails is reported, not raised.
        picture, why = False, None
        try:
            if image and image.strip():
                picture = self._put_picture(created["id"], _picture(image))
            elif found := recipe.get("image_url") or next(iter(body.get("images") or []), None):
                picture = self._put_picture(created["id"], found)
        except ToolError as err:
            why = str(err)
        return {
            "imported": True,
            **self._summary(created),
            "ingredients": sum(len(s.get("ingredients") or []) for s in created.get("steps") or []),
            "steps": len(created.get("steps") or []),
            "picture": picture,
            **({} if recipe.get("servings") else {"servings_note": "The recipe gave no serving count; Tandoor's default is shown."}),
            **({"picture_error": why} if why else {}),
            **({"source": source} if source else {}),
        }

    def _put_picture(self, recipe_id: int, image_url: str) -> bool:
        """Tandoor downloads the image and keeps its own copy."""
        response = self._call("PUT", f"recipe/{recipe_id}/image/", files={"image_url": (None, image_url)},
                              timeout=IMPORT_TIMEOUT)  # fmt: skip
        return response.status_code == 200

    def set_picture(self, recipe_id: int, link: str) -> dict[str, Any]:
        """Give a saved recipe a picture (replacing any it has) from an image link,
        or from a recipe page link, whose own picture is used."""
        if recipe_id < 1:
            raise ToolError("A recipe ID must be positive.", code=INVALID)
        recipe = self._get(f"{recipe_id}/")
        image_url = _picture(link)
        if not self._put_picture(recipe_id, image_url):
            raise ToolError("Tandoor could not download that picture.")
        return {**self._summary(recipe), "picture": True, "image": image_url}
