"""The agents' inbox: one line per item in _meta/inbox.md, filed by the
librarian into notes, lists and tasks, then archived verbatim.

    - 2026-12-14 21:03 · personal · claude-app · fact · topic: guitars · <text>
    - 2026-12-14 21:05 · work · sba-work (al) · link · https://… · <comment>

An item's id is the first 10 hex characters of its line's SHA-256: stable
while the line exists. The text is last and kept as sent (on one line), so it
may hold " · "; the client and topic fields may not.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from . import history, vault
from .common import INVALID, Config, ToolError, clean_links, without_tracking

INBOX = "_meta/inbox.md"
ARCHIVE = "_meta/inbox-archive/{month}.md"
ARCHIVE_HEAD = "---\nmaintained_by: agent\naccess: personal\n---\n# Inbox archive\n"
KINDS = {"fact": 4000, "link": 4000, "dump": 20000}  # kind -> max characters of text
SCOPES = ("personal", "work")
SEP = " · "
_LINE = re.compile(r"^- (\d{4}-\d\d-\d\d \d\d:\d\d) · (personal|work) · ([^·]+?) · (fact|link|dump)(?: · (.*))?$")
_TOPIC = re.compile(r"^topic: ([^·]+?)(?: · (.*))?$")
_URL = re.compile(r"^(https?://\S+)(?: · (.*))?$")
_ID = re.compile(r"[0-9a-f]{10}")


def _one_line(s: str) -> str:
    return " ".join(s.split())


def _field(s: str, limit: int) -> str:
    return _one_line(s.replace("·", "-"))[:limit].strip()


def _id(line: str) -> str:
    return hashlib.sha256(line.encode()).hexdigest()[:10]


def add(
    cfg: Config, *, kind: str, text: str, scope: str, client: str,
    topic: str | None = None, url: str | None = None, now: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    if kind not in KINDS:
        raise ToolError(f"kind must be one of {', '.join(sorted(KINDS))}", code=INVALID)
    if scope not in SCOPES:
        raise ToolError("scope must be personal or work", code=INVALID)
    body = _one_line(text)
    if kind == "link":
        if not (url and re.fullmatch(r"https?://[^\s·]{1,2000}", url)):
            raise ToolError("a link needs an http(s) url", code=INVALID)
    elif not body:
        raise ToolError("empty text", code=INVALID)
    if len(body) > KINDS[kind]:
        raise ToolError(f"{kind} text is over {KINDS[kind]} characters", code=INVALID)
    parts = [now or datetime.now().strftime("%Y-%m-%d %H:%M"), scope, _field(client, 80) or "unknown", kind]
    if topic and (t := _field(topic, 60)):
        parts.append("topic: " + t)
    if kind == "link":
        parts.append(without_tracking(url))
    if body:
        parts.append(body)
    line = clean_links("- " + SEP.join(parts))  # already clean and one line: add_line stores it as is
    vault.add_line(cfg, INBOX, line)
    return {"id": _id(line)}


def _parse(line: str) -> dict[str, Any] | None:
    m = _LINE.match(line)
    if not m:
        return None
    when, scope, client, kind, rest = m.groups()
    item: dict[str, Any] = {
        "id": _id(line), "time": when, "scope": scope, "client": client, "kind": kind, "topic": None, "url": None,
    }  # fmt: skip
    rest = rest or ""
    if t := _TOPIC.match(rest):
        item["topic"], rest = t.group(1), t.group(2) or ""
    if kind == "link" and (u := _URL.match(rest)):
        item["url"], rest = u.group(1), u.group(2) or ""
    item["text"] = rest
    return item


def pending(cfg: Config, kinds: set[str] | None = None) -> list[dict[str, Any]]:
    text = vault.current(cfg, INBOX) or ""
    items = [i for ln in text.splitlines() if (i := _parse(ln))]
    return [i for i in items if kinds is None or i["kind"] in kinds]


def done(cfg: Config, ids: list[str], outcome: str, now: str | None = None) -> dict[str, Any]:
    """Move items from the inbox, verbatim, to this month's archive with their outcome.

    Archive first: if the inbox rewrite then fails, an item is filed twice
    rather than lost."""
    wanted = set(ids)
    if bad := sorted(i for i in wanted if not _ID.fullmatch(i)):
        raise ToolError(f"not an inbox id: {', '.join(bad)}", code=INVALID)
    stamp = now or datetime.now().strftime("%Y-%m-%d %H:%M")
    with history.locked(cfg):
        text = vault.current(cfg, INBOX) or ""
        keep, moved = [], []
        for ln in text.splitlines(keepends=True):
            (moved if _id(ln.rstrip("\r\n")) in wanted and _LINE.match(ln.rstrip("\r\n")) else keep).append(ln)
        found = {_id(m.rstrip("\r\n")) for m in moved}
        if missing := sorted(wanted - found):
            raise ToolError(f"not in the inbox: {', '.join(missing)}", code=INVALID)
        rel = ARCHIVE.format(month=stamp[:7])
        if vault.current(cfg, rel) is None:
            vault.write(cfg, rel, ARCHIVE_HEAD, exclusive=True, expected=vault.ABSENT)
        for m in moved:
            vault.add_line(cfg, rel, f"{m.rstrip()} — filed {stamp} {_one_line(outcome)}".rstrip())
        vault.write(cfg, INBOX, "".join(keep), expected=vault.digest(text))
    return {"done": sorted(found)}
