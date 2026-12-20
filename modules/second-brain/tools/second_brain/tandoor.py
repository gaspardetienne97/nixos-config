"""The owner's recipes through Tandoor's scoped REST API: search, read, and
import from a web page (Tandoor's own importer does the scraping)."""

import copy
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import requests

from . import common
from .common import INVALID, ToolError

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


def _fetch_page(url: str) -> str | None:
    """The page's HTML from the first client the site serves; None if it refuses them all."""
    for agent in FETCH_AGENTS:
        try:
            page = common.fetch(url, PAGE_MAX_BYTES, user_agent=agent)
        except ToolError:
            continue
        if "html" in page.content_type or not page.content_type:
            return page.body.decode(page.encoding or "utf-8", errors="replace")
    return None


def _numbered(recipe: dict[str, Any]) -> dict[str, Any]:
    """Tandoor's parser leaves step and ingredient `order` null and its create
    endpoint refuses null; number them as its web importer does."""
    recipe = copy.deepcopy(recipe)
    for i, step in enumerate(recipe.get("steps") or []):
        if step.get("order") is None:
            step["order"] = i
        for j, ingredient in enumerate(step.get("ingredients") or []):
            if ingredient.get("order") is None:
                ingredient["order"] = j
    return recipe

IMPORT_TIMEOUT = 60  # Tandoor fetches and parses the page itself
# Tandoor fetches the page with the caller's User-Agent; recipe sites refuse
# python-requests (403 from Allrecipes, Serious Eats) but serve a browser.
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


class Tandoor:
    def __init__(self, url: str, token_file: Path, public_url: str):
        self.url = url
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
            raise ToolError(f"Tandoor returned HTTP {response.status_code}.")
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

    def import_url(self, url: str, again: bool = False) -> dict[str, Any]:
        """Save the recipe on a web page (or a YouTube video) into Tandoor.
        A page already imported is not saved twice unless `again`."""
        url = (url or "").strip()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ToolError("Give the recipe's http(s) link.", code=INVALID)

        body = self._parse({"url": url})
        if _blocked(body):
            # The site refused Tandoor's fetch. Sites block different clients
            # (Budget Bytes refuses browser UAs, Allrecipes refuses curl), so
            # fetch the page here with each in turn and let Tandoor parse it.
            html = _fetch_page(url)
            if html is None:
                raise ToolError("The recipe site refused the server's requests (bot protection), so nothing was imported.")
            body = self._parse({"url": url, "data": quote(html)})  # Tandoor unquotes `data`
            if body.get("recipe"):
                body["recipe"]["source_url"] = url  # parsed from HTML, Tandoor does not know the page
        if body.get("error") or not body.get("recipe"):
            msg = body.get("msg") if isinstance(body.get("msg"), str) else None
            raise ToolError(f"Tandoor could not read a recipe from that page{': ' + msg if msg else ''}.")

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

        image = recipe.get("image_url") or next(iter(body.get("images") or []), None)
        picture = False
        if image:
            # Best effort: the recipe is saved either way.
            try:
                picture = self._call("PUT", f"recipe/{created['id']}/image/", files={"image_url": (None, image)},
                                     timeout=IMPORT_TIMEOUT).status_code == 200  # fmt: skip
            except ToolError:
                picture = False
        return {
            "imported": True,
            **self._summary(created),
            "ingredients": sum(len(s.get("ingredients") or []) for s in created.get("steps") or []),
            "steps": len(created.get("steps") or []),
            "picture": picture,
            "source": url,
        }
