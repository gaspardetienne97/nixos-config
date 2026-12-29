"""The owner's saved links in Linkwarden: save a page (it archives a copy by
itself, in the background) and search. Nothing here changes or deletes a link."""

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from .common import INVALID, ToolError

SAVE_TIMEOUT = 60  # Linkwarden reads the page's title before it answers
# Its limits (PostLinkSchema, 2.16.2); longer text is refused with a 400.
URL_MAX, TEXT_MAX, TAG_MAX = 2048, 2048, 50


def _key(url: str) -> str:
    """Two links with the same key are the same page: `www.` and a trailing slash aside."""
    return url.strip().rstrip("/").replace("://www.", "://", 1)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class Linkwarden:
    def __init__(self, url: str, token_file: Path, public_url: str):
        self.url = url
        self.token_file = token_file
        self.public_url = public_url

    def _call(self, method: str, path: str, *, timeout: int = 15, **kw: Any) -> tuple[int, dict[str, Any]]:
        assert method in ("GET", "POST"), method  # nothing here changes or deletes
        try:
            token = self.token_file.read_text().strip()
        except OSError:
            token = ""
        if not token:
            raise ToolError("Linkwarden has no API token yet (linkwarden-owner.service makes it).")
        try:
            r = requests.request(method, f"{self.url}/api/v1/{path}", timeout=timeout, allow_redirects=False,
                                 headers={"Authorization": f"Bearer {token}"}, **kw)  # fmt: skip
        except requests.RequestException:
            raise ToolError("Linkwarden did not answer.") from None
        if r.status_code == 401:
            raise ToolError("Linkwarden refused the API token.")
        try:
            body = r.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ToolError(f"Linkwarden returned HTTP {r.status_code} without an answer.")
        return r.status_code, body

    def _summary(self, link: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": link["id"],
            "title": link.get("name"),
            "source_url": link.get("url"),
            "tags": [t["name"] for t in link.get("tags") or []],
            "saved_on": (link.get("createdAt") or "")[:10],
            "url": f"{self.public_url}/links/{link['id']}",
        }

    def _find(self, query: str) -> list[dict[str, Any]]:
        code, body = self._call("GET", "search", params={"searchQueryString": query, "sort": 0})
        if code != 200:
            raise ToolError(f"Linkwarden search returned HTTP {code}.")
        return body["data"]["links"]

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 25:
            raise ToolError("limit must be between 1 and 25", code=INVALID)
        return [self._summary(link) for link in self._find(query.strip())[:limit]]

    def _saved_before(self, url: str) -> dict[str, Any] | None:
        for link in self._find(_key(url).split("://", 1)[1]):
            if _key(link.get("url") or "") == _key(url):
                return {"saved": False, **self._summary(link)}
        return None

    def save(
        self, url: str, title: str | None = None, tags: list[str] | None = None, description: str | None = None
    ) -> dict[str, Any]:
        url = url.strip()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or len(url) > URL_MAX:
            raise ToolError("a link must be an http(s) URL", code=INVALID)
        new: dict[str, Any] = {"url": url}
        if title and title.strip():
            new["name"] = _clip(title, TEXT_MAX)
        if description and description.strip():
            new["description"] = _clip(description, TEXT_MAX)
        if names := list(dict.fromkeys(_clip(t, TAG_MAX) for t in tags or [] if t.strip())):
            new["tags"] = [{"name": n} for n in names]
        # Linkwarden's own duplicate check (its 409) misses a link that was saved
        # with a trailing slash, so look first.
        if before := self._saved_before(url):
            return before
        code, body = self._call("POST", "links", json=new, timeout=SAVE_TIMEOUT)
        if code == 200:
            return {"saved": True, **self._summary(body["response"])}
        if code == 409:
            return {"saved": False, "source_url": url}
        raise ToolError(f"Linkwarden returned HTTP {code}: {str(body.get('response'))[:300]}")
