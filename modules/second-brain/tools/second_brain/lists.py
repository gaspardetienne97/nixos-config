"""Running lists in 30-Resources/Lists/: append-only for agents (the owner's
lists and the agents' alike), deduplicated, created on first use."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import history, vault
from .common import CONFLICT, INVALID, Config, ToolError, clean_links

FOLDER = "30-Resources/Lists"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 '’&(),.-]{0,59}")
ITEM_MAX = 300
_CHECKBOX = re.compile(r"^\s*[-*] \[.\] (.*)$")
_STAMP = re.compile(r" \(\d{4}-\d\d-\d\d, [^()]*\)$")  # what add() puts at the end


def _rel(name: str) -> str:
    if not NAME.fullmatch(name or "") or name.endswith("."):
        raise ToolError("list name: letters, digits, spaces and ' ’ & ( ) , . -, at most 60", code=INVALID)
    return f"{FOLDER}/{name}.md"


def names(cfg: Config) -> list[str]:
    d = cfg.vault_dir / FOLDER
    return sorted(p.stem for p in d.glob("*.md")) if d.is_dir() else []


def resolve(cfg: Config, name: str) -> str:
    """Case-insensitive match against existing lists, so 'guitar hunt' finds 'Guitar hunt'."""
    return next((n for n in names(cfg) if n.lower() == name.lower()), name)


def _has(text: str, item: str) -> bool:
    """An item line (open or done) for `item`, ignoring case, note and stamp."""
    want = item.lower()
    for ln in text.splitlines():
        if m := _CHECKBOX.match(ln):
            got = _STAMP.sub("", " ".join(m.group(1).split())).lower()
            if got == want or got.startswith(want + " — "):
                return True
    return False


def add(
    cfg: Config, name: str, item: str, client: str, note: str | None = None,
    today: str | None = None, access: str = "personal",
) -> dict[str, Any]:  # fmt: skip
    """`access` applies only when the list is created: work clients create
    shared lists (so they can add to them again), personal clients personal
    ones. An existing list keeps its access."""
    if access not in ("personal", "shared"):
        raise ToolError("access must be personal or shared", code=INVALID)
    _rel(name)
    name = resolve(cfg, name)
    rel = _rel(name)
    item = clean_links(" ".join(item.split()))
    if not item or len(item) > ITEM_MAX:
        raise ToolError(f"an item is 1 to {ITEM_MAX} characters", code=INVALID)
    note = clean_links(" ".join((note or "").split()))[:ITEM_MAX]
    who = " ".join(client.replace("(", "").replace(")", "").split())[:40] or "unknown"
    line = f"- [ ] {item}" + (f" — {note}" if note else "") + f" ({today or date.today().isoformat()}, {who})"
    with history.locked(cfg):
        for attempt in range(vault.ATTEMPTS):
            text = vault.current(cfg, rel)
            if text is None:
                body = f"---\nmaintained_by: agent\naccess: {access}\ntype: list\n---\n# {name}\n\n{line}\n"
                return {**vault.create(cfg, rel, body), "list": name, "created": True, "duplicate": False}
            if _has(text, item):
                return {"path": rel, "list": name, "created": False, "duplicate": True}
            nl = "\r\n" if "\r\n" in text else "\n"
            try:
                out = vault.write(cfg, rel, text.rstrip("\r\n") + nl + line + nl, expected=vault.digest(text))
                return {**out, "list": name, "created": False, "duplicate": False}
            except ToolError as err:
                if err.code != CONFLICT or attempt == vault.ATTEMPTS - 1:
                    raise
    raise AssertionError("unreachable")
