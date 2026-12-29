"""The owner's saved links in Linkwarden: save a page (it archives a copy by
itself, in the background) and search. Nothing here changes or deletes a link.

`Feed` hands the links the owner saves in Linkwarden itself (its app or browser
extension) to the vault's inbox, where the sweep turns them into notes."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from .common import INVALID, ToolError, without_tracking

SAVE_TIMEOUT = 60  # Linkwarden reads the page's title before it answers
# Its limits (PostLinkSchema, 2.16.2); longer text is refused with a 400.
URL_MAX, TEXT_MAX, TAG_MAX = 2048, 2048, 50
NO_NOTE = "no-note"  # a link the owner tags so gets no note
BULK = 25  # more new links than this in one check is an import, not reading
MAX_PAGES = 40


def _key(url: str) -> str:
    """Two links with the same key are the same page: tracking, `www.` and a trailing slash aside."""
    return without_tracking(url.strip()).rstrip("/").replace("://www.", "://", 1)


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

    def newer_than(self, last: int) -> list[dict[str, Any]]:
        """The links with a higher id, oldest first (as Linkwarden returns them)."""
        out: list[dict[str, Any]] = []
        cursor: int | None = None
        for _ in range(MAX_PAGES):
            params = {"sort": 0} | ({"cursor": cursor} if cursor else {})
            code, body = self._call("GET", "search", params=params)
            if code != 200:
                raise ToolError(f"Linkwarden search returned HTTP {code}.")
            page = body["data"]["links"]
            out += [link for link in page if link["id"] > last]
            cursor = body["data"].get("nextCursor")
            if not cursor or not page or page[-1]["id"] <= last:
                break
        return sorted(out, key=lambda link: link["id"])

    def newest_id(self) -> int:
        return max((link["id"] for link in self._find("")), default=0)

    def feed_collections(self) -> set[int]:
        """Collections an RSS subscription fills: their links are not the owner's picks."""
        code, body = self._call("GET", "rss")
        if code != 200:
            raise ToolError(f"Linkwarden's RSS list returned HTTP {code}.")
        return {r["collectionId"] for r in body["response"]}

    def _saved_before(self, url: str) -> dict[str, Any] | None:
        address = _key(url).split("://", 1)[1]
        # Also without the query: a tracking parameter inside the saved one hides it from the first search.
        for query in dict.fromkeys((address, address.split("?")[0])):
            for link in self._find(query):
                if _key(link.get("url") or "") == _key(url):
                    return {"saved": False, **self._summary(link)}
        return None

    def save(
        self, url: str, title: str | None = None, tags: list[str] | None = None, description: str | None = None
    ) -> dict[str, Any]:
        url = without_tracking(url.strip())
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


class Feed:
    """Queues each link the owner saved in Linkwarden once. The state file holds the
    last link id looked at, and the newer ids the assistant saved itself."""

    def __init__(self, client: Linkwarden, state_file: Path):
        self.client = client
        self.state_file = state_file
        # Held across a save, so a check never sees a link before its id is noted.
        self._lock = threading.Lock()

    def _load(self) -> tuple[int, set[int]] | None:
        try:
            state = json.loads(self.state_file.read_text())
            return int(state["last"]), {int(i) for i in state["own"]}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise ToolError(f"{self.state_file} is unreadable: {type(err).__name__}") from err

    def _store(self, last: int, own: set[int]) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"last": last, "own": sorted(i for i in own if i > last)}))
        os.replace(tmp, self.state_file)

    def save(self, *args: Any) -> dict[str, Any]:
        with self._lock:
            out = self.client.save(*args)
            if out["saved"] and (state := self._load()):
                self._store(state[0], state[1] | {out["id"]})
            return out

    def queue_new(self, queue: Callable[[str, str], Any]) -> dict[str, Any]:
        """Call `queue(url, comment)` for each new link. The first run only notes where
        Linkwarden stands: links from before it get no notes."""
        with self._lock:
            state = self._load()
            if state is None:
                self._store(self.client.newest_id(), set())
                return {"queued": 0, "skipped": 0}
            last, own = state
            new = self.client.newer_than(last)
            if not new:
                return {"queued": 0, "skipped": 0}
            feeds = self.client.feed_collections()
            wanted = [link for link in new if link["id"] not in own and self._wants_note(link, feeds)]
            if len(wanted) > BULK:
                wanted = []
            queued = 0
            # The id is stored after each link: a crash queues one twice, never loses one.
            for link in wanted:
                # The inbox's separator and spaces cannot be in its URLs.
                url = without_tracking(link["url"].strip()).replace("·", "%C2%B7").replace(" ", "%20")
                try:
                    queue(url, _clip(link.get("description") or "", TEXT_MAX))
                    queued += 1
                except ToolError as err:
                    if err.code != INVALID:  # a URL the inbox refuses must not block the rest
                        raise
                self._store(link["id"], own)
            self._store(new[-1]["id"], own)
            return {"queued": queued, "skipped": len(new) - queued}

    @staticmethod
    def _wants_note(link: dict[str, Any], feeds: set[int]) -> bool:
        return (
            (link.get("url") or "").strip().startswith(("http://", "https://"))  # not an uploaded file
            and not link.get("importDate")
            and link.get("collectionId") not in feeds
            and not any(t["name"].strip().lower() == NO_NOTE for t in link.get("tags") or [])
        )
