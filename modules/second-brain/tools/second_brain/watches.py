"""Page and price watches in changedetection.io, for Hermes (through sba-mcp's
local socket only). The API key is read from changedetection's own datastore,
handed to sba-mcp as a credential; new watches notify the owner on Telegram."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import requests

from .common import INVALID, ToolError

TIMEOUT = 20
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MIN_MINUTES, MAX_MINUTES = 15, 7 * 24 * 60


class Watches:
    def __init__(self, base_url: str, db_file: Path, alert_token_file: Path | None = None,
                 alert_chat_file: Path | None = None):  # fmt: skip
        self.base = base_url.rstrip("/") + "/api/v1"
        self.db_file = db_file
        self.alert_token_file = alert_token_file
        self.alert_chat_file = alert_chat_file

    def _key(self) -> str:
        try:
            data = json.loads(self.db_file.read_text())
            return data["settings"]["application"]["api_access_token"]
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise ToolError(f"changedetection's API key is unavailable: {type(err).__name__}") from err

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            r = requests.request(method, self.base + path, headers={"x-api-key": self._key()}, timeout=TIMEOUT, **kwargs)
        except requests.RequestException as err:
            raise ToolError(f"changedetection is not reachable: {type(err).__name__}") from err
        if r.status_code >= 400:
            raise ToolError(f"changedetection refused it: HTTP {r.status_code} {r.text[:200]}")
        return r.json() if r.content else {}

    def _notify_url(self) -> list[str]:
        if not (self.alert_token_file and self.alert_chat_file):
            return []
        try:
            token = self.alert_token_file.read_text().strip()
            chat = self.alert_chat_file.read_text().strip()
        except OSError:
            return []
        return [f"tgram://{token}/{chat}"] if token and chat else []

    def add(self, url: str, title: str | None = None, every_minutes: int = 360, tag: str | None = None) -> dict[str, Any]:
        if not re.fullmatch(r"https?://\S{1,2000}", url or ""):
            raise ToolError("a watch needs an http(s) URL", code=INVALID)
        if not MIN_MINUTES <= every_minutes <= MAX_MINUTES:
            raise ToolError(f"check every {MIN_MINUTES} minutes to 7 days", code=INVALID)
        body: dict[str, Any] = {
            "url": url,
            "time_between_check": {"minutes": every_minutes},
            "notification_urls": self._notify_url(),
        }
        if title := " ".join((title or "").split())[:200]:
            body["title"] = title
        if tag := " ".join((tag or "").split())[:60]:
            body["tag"] = tag
        out = self._call("POST", "/watch", json=body)
        return {"uuid": out.get("uuid"), "url": url, "title": title or None, "every_minutes": every_minutes}

    def listing(self) -> list[dict[str, Any]]:
        data = self._call("GET", "/watch")
        rows = [
            {
                "uuid": uuid,
                "title": w.get("title") or w.get("page_title"),
                "url": w.get("url"),
                "last_changed": w.get("last_changed"),
                "last_error": w.get("last_error") or None,
            }
            for uuid, w in (data or {}).items()
        ]
        return sorted(rows, key=lambda r: (r["title"] or r["url"] or "").lower())

    def remove(self, uuid: str) -> dict[str, Any]:
        if not _UUID.fullmatch(uuid or ""):
            raise ToolError("not a watch id (from watch_list)", code=INVALID)
        self._call("DELETE", f"/watch/{uuid}")
        return {"removed": uuid}
