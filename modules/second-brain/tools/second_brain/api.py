"""What every client can do, by caller. The MCP server and the local CLIs
both call these; no write takes a vault path. Work callers see only shared
notes outside the private folders, and whatever they write is work-scoped."""

from __future__ import annotations

import dataclasses
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import PurePosixPath
from typing import Any, Literal

from . import access, embed, history, inbox, lists, search_index, tasks, vault
from .common import INVALID, Config, ToolError

BRIEFS = "_meta/briefs"
ABOUT_SHARED, ABOUT_PERSONAL = "30-Resources/About me.md", "30-Resources/About me (personal).md"
AGENT_NAME = re.compile(r"[A-Za-z0-9 ._@-]{1,40}")
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
RECENT_SKIP = ("_meta/", "Periodic Notes/")
RECENT_MAX = 50


@dataclass(frozen=True)
class Caller:
    client: str  # OAuth client or bearer-token name, e.g. "sba-work"
    scope: Literal["personal", "work"]
    agent: str | None = None  # self-reported, e.g. "al": recorded, never trusted for access

    @property
    def label(self) -> str:
        return f"{self.client} ({self.agent})" if self.agent else self.client


def with_agent(caller: Caller, agent: str | None) -> Caller:
    if agent and not AGENT_NAME.fullmatch(agent):
        raise ToolError("agent: 1 to 40 letters, digits, spaces and . _ @ -", code=INVALID)
    return dataclasses.replace(caller, agent=agent or None)


def _scope(caller: Caller, asked: str) -> str:
    if asked not in ("personal", "work"):
        raise ToolError("scope must be personal or work", code=INVALID)
    return "work" if caller.scope == "work" else asked  # work tokens are forced to work


def _visible_text(cfg: Config, caller: Caller, rel: str) -> str | None:
    """The note's text if it exists and the caller may read it, else None."""
    try:
        text = vault.current(cfg, rel)
    except ToolError:  # not UTF-8: not a note anyone reads here
        return None
    return text if text is not None and access.visible(cfg, rel, text, caller.scope) else None


def _folder(folder: str | None) -> str:
    """'' for the whole vault, else 'a/b/' (no .., no hidden parts)."""
    if not folder or not folder.strip("/ "):
        return ""
    p = PurePosixPath(folder.strip().strip("/"))
    if p.is_absolute() or any(part in ("..", "") or part.startswith(".") for part in p.parts):
        raise ToolError(f"invalid folder: {folder!r}", code=INVALID)
    return f"{p}/"


def _write(cfg: Config, caller: Caller, message: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """One write and its own commit. The lock spans both, so a concurrent
    request's write never lands in this commit."""
    with history.locked(cfg):
        out = fn()
        return {**out, **history.commit(cfg, message, client=caller.label)}


# --- reads -----------------------------------------------------------------


def briefing(cfg: Config, caller: Caller) -> dict[str, Any]:
    """The latest brief and About me: work sees the shared halves only."""
    d = cfg.vault_dir / BRIEFS
    days = sorted({s for p in d.glob("*.md") if _DAY.fullmatch(s := p.stem.removesuffix(" work"))}) if d.is_dir() else []
    out: dict[str, Any] = {"date": days[-1] if days else None, "stale": True, "brief": [], "about_me": []}
    if days:
        out["stale"] = days[-1] < date.today().isoformat()
        names = [f"{days[-1]} work.md"] + ([f"{days[-1]}.md"] if caller.scope == "personal" else [])
        out["brief"] = [t for n in names if (t := _visible_text(cfg, caller, f"{BRIEFS}/{n}"))]
    abouts = [ABOUT_SHARED] + ([ABOUT_PERSONAL] if caller.scope == "personal" else [])
    out["about_me"] = [t for rel in abouts if (t := _visible_text(cfg, caller, rel))]
    return out


def read(cfg: Config, caller: Caller, rel: str) -> dict[str, Any]:
    rel = vault.normalize(rel)
    text = _visible_text(cfg, caller, rel)
    if text is None:
        raise ToolError(f"no such note: {rel}", code=INVALID)  # one answer: no existence leak
    return {"path": rel, "hash": vault.digest(text), "text": text}


def search(cfg: Config, caller: Caller, words: str, folder: str | None = None) -> dict[str, Any]:
    return search_index.query(cfg, words, caller.scope, embed.from_config(cfg), folder=_folder(folder) or None)


def recent(cfg: Config, caller: Caller, days: int = 7, folder: str | None = None) -> list[dict[str, Any]]:
    """Notes changed in the last `days` days that the caller may read, newest
    first: what the owner has been learning lately (sources, topic notes, lists)."""
    if not 1 <= days <= 90:
        raise ToolError("days must be 1 to 90", code=INVALID)
    since = time.time() - days * 86400
    out = []
    for p in (cfg.vault_dir / _folder(folder)).rglob("*.md"):
        rel = p.relative_to(cfg.vault_dir).as_posix()
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if rel.startswith(RECENT_SKIP) or mtime < since or (text := _visible_text(cfg, caller, rel)) is None:
            continue
        fm = vault.frontmatter(text)
        changed = datetime.fromtimestamp(mtime).isoformat(timespec="minutes")
        out.append({"path": rel, "changed": changed, "type": fm.get("type"), "tags": fm.get("tags")})
    return sorted(out, key=lambda r: r["changed"], reverse=True)[:RECENT_MAX]


def list_names(cfg: Config, caller: Caller) -> list[str]:
    return [n for n in lists.names(cfg) if _visible_text(cfg, caller, f"{lists.FOLDER}/{n}.md") is not None]


# --- writes (one commit each) ----------------------------------------------


def remember(cfg: Config, caller: Caller, text: str, scope: str, topic: str | None = None) -> dict[str, Any]:
    s = _scope(caller, scope)
    return _write(cfg, caller, f"Inbox: fact from {caller.label}",
                  lambda: inbox.add(cfg, kind="fact", text=text, scope=s, client=caller.label, topic=topic))  # fmt: skip


def capture(cfg: Config, caller: Caller, url: str, scope: str, comment: str = "") -> dict[str, Any]:
    s = _scope(caller, scope)
    return _write(cfg, caller, f"Inbox: link from {caller.label}",
                  lambda: inbox.add(cfg, kind="link", text=comment, url=url, scope=s, client=caller.label))  # fmt: skip


def dump(cfg: Config, caller: Caller, text: str, scope: str) -> dict[str, Any]:
    s = _scope(caller, scope)
    return _write(cfg, caller, f"Inbox: dump from {caller.label}",
                  lambda: inbox.add(cfg, kind="dump", text=text, scope=s, client=caller.label))  # fmt: skip


def add_to_list(cfg: Config, caller: Caller, name: str, item: str, note: str | None = None) -> dict[str, Any]:
    with history.locked(cfg):
        name = lists.resolve(cfg, name)  # the list lists.add will write, whatever the case typed
        rel = f"{lists.FOLDER}/{name}.md"
        if caller.scope == "work" and vault.current(cfg, rel) is not None and _visible_text(cfg, caller, rel) is None:
            raise ToolError(f"no such list: {name}", code=INVALID)
        out = lists.add(cfg, name, item, client=caller.label, note=note,
                        access="shared" if caller.scope == "work" else "personal")  # fmt: skip
        if out.get("duplicate"):
            return out
        return {**out, **history.commit(cfg, f"List: {out['list']} + {' '.join(item.split())[:60]}", client=caller.label)}


def undo(cfg: Config, caller: Caller, rev: str) -> dict[str, Any]:
    if not history.HASH.fullmatch(rev):
        raise ToolError("not a commit hash", code=INVALID)
    try:
        who = history.commit_client(cfg, rev)
    except ToolError:
        who = None
    if who is None or who.split(" (")[0] != caller.client:
        raise ToolError("only writes made by this client can be undone here", code=INVALID)
    return history.undo(cfg, rev)


# --- tasks -----------------------------------------------------------------


def add_task(
    cfg: Config, caller: Caller, store: tasks.Store, title: str, notes: str = "",
    due: str | None = None, scope: str = "personal",
) -> dict[str, Any]:  # fmt: skip
    return tasks.create(store, title, notes=notes, due=due, scope=_scope(caller, scope), source=caller.label)


def list_tasks(cfg: Config, caller: Caller, store: tasks.Store, status: str = "open") -> list[dict[str, Any]]:
    return tasks.listing(store, status, caller.scope)


def update_task(
    cfg: Config, caller: Caller, store: tasks.Store, task_id: str, title: str | None = None,
    due: str | None = None, clear_due: bool = False, note: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    return tasks.update(store, task_id, caller.scope, caller.label, title=title, due=due, clear_due=clear_due, note=note)


def complete_task(
    cfg: Config, caller: Caller, store: tasks.Store, task_id: str, note: str | None = None
) -> dict[str, Any]:
    return tasks.complete(store, task_id, caller.scope, note=note)
