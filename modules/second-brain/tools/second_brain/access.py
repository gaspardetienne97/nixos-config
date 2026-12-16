"""Who may read a note: personal clients everything, work clients only
`access: shared` notes outside the private folders. Missing means personal,
so a mistake hides a note instead of leaking it."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Literal

from . import history, vault
from .common import CONFLICT, INVALID, Config, ToolError

Scope = Literal["personal", "work"]
VALUES = ("shared", "personal")


def note_access(text: str) -> str:
    return "shared" if vault.frontmatter(text).get("access") == "shared" else "personal"


def in_private(cfg: Config, rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    return any(parts[: len(f)] == f for f in (PurePosixPath(p).parts for p in cfg.private_folders))


def hidden(rel: str) -> bool:
    return any(p.startswith(".") for p in PurePosixPath(rel).parts)


def visible(cfg: Config, rel: str, text: str, scope: Scope) -> bool:
    if hidden(rel):
        return False
    if scope == "personal":
        return True
    return not in_private(cfg, rel) and note_access(text) == "shared"


def set_access(cfg: Config, rel: str, value: str, expected: str) -> dict[str, Any]:
    """Add `access:` to a note that has none. Never changes an existing value."""
    if value not in VALUES:
        raise ToolError(f"access must be one of {', '.join(VALUES)}", code=INVALID)
    rel = vault.normalize(rel)
    vault.check_writable(rel)
    with history.locked(cfg):
        text = vault.current(cfg, rel)
        if text is None:
            raise ToolError(f"no such note: {rel}", code=INVALID)
        if vault.digest(text) != expected:
            raise ToolError(f"{rel} changed since it was read; read it again", code=CONFLICT, hash=vault.digest(text))
        meta = vault.frontmatter(text)
        if "access" in meta:
            raise ToolError(f"{rel} already has access: {meta['access']}; it stays", code=INVALID)
        nl = "\r\n" if text.startswith("---\r\n") else "\n"
        if meta or text.startswith(f"---{nl}{nl}---{nl}") or text.startswith(f"---{nl}---{nl}"):
            new = f"---{nl}access: {value}{nl}" + text[len(f"---{nl}") :]
        else:
            # No frontmatter we can read: a new block in front. (A broken one
            # stays as text below it; the note stays personal until fixed.)
            new = f"---\naccess: {value}\n---\n{text}"
        return vault.write(cfg, rel, new, expected=expected)
