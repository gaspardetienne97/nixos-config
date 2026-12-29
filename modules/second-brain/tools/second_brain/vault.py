"""Vault access: a write policy, compare-and-swap, atomic writes.

Paths are vault-relative POSIX strings. Every mutation holds the vault lock
(history.locked) from its compare-and-swap check to its journal entry. Every
successful write is recorded in the pending-paths journal as a JSON line
{"path": ..., "post": <git blob of the exact bytes written>}; sba-commit
turns the journal into one agent commit.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

import yaml

from . import history
from .common import CONFLICT, INVALID, Config, ToolError, clean_links

F = TypeVar("F", bound=Callable[..., Any])


def _locked(fn: F) -> F:
    """Run `fn(cfg, ...)` under the vault lock."""

    @functools.wraps(fn)
    def wrapper(cfg: Config, *args: Any, **kwargs: Any) -> Any:
        with history.locked(cfg):
            return fn(cfg, *args, **kwargs)

    return wrapper  # type: ignore[return-value]

# Everything else (Templates/, 40-Archive/, .obsidian/, root notes, 00-Inbox/)
# is read-only to the agent. The Hermes unit also mounts .obsidian, Templates
# and 40-Archive read-only, so this is enforced twice.
WRITABLE = ("Sources/", "Periodic Notes/Daily/", "10-Projects/", "20-Areas/", "30-Resources/", "_meta/")
LEARNED = "## Learned"
ABSENT = "absent"
# Break wikilinks/Obsidian (# ^ [ ] |), Windows/Nextcloud clients (\ : * ? " < >)
# or the one-path-per-line journal (control characters). "/" separates folders.
FORBIDDEN = re.compile(r'[\x00-\x1f\\:*?"<>|#^\[\]]')
FORBIDDEN_DESC = 'control characters and \\ : * ? " < > | # ^ [ ]'
SECTION_END = re.compile(r"#{1,2} ")
# add_line redoes its append on the fresh text after a concurrent device edit,
# this many times in all.
ATTEMPTS = 3

META_SEED = {
    "_meta/index.md": (
        "---\nmaintained_by: agent\n---\n# Index\n\n"
        "One line per source and agent-maintained note: `- [[path]] — summary`.\n"
    ),
    "_meta/log.md": (
        "---\nmaintained_by: agent\n---\n# Log\n\n"
        "Newest last: `- YYYY-MM-DD HH:MM <action> <what>`.\n"
    ),
    "_meta/inbox.md": (
        "---\nmaintained_by: agent\naccess: personal\n---\n# Inbox\n\n"
        "Agents add one line per item; the librarian files them nightly.\n"
    ),
}


def normalize(rel: str) -> str:
    stripped = rel.strip()
    if FORBIDDEN.search(stripped):
        raise ToolError(
            f"invalid vault path: {rel!r}; forbidden characters: {FORBIDDEN_DESC}", code=INVALID
        )
    p = PurePosixPath(stripped)
    if not stripped or p.is_absolute() or any(
        part in ("..", "") or part.startswith(".") for part in p.parts
    ):
        raise ToolError(f"invalid vault path: {rel!r}", code=INVALID)
    if p.suffix != ".md":
        raise ToolError(f"only .md notes: {rel!r}", code=INVALID)
    return str(p)


def is_writable(rel: str) -> bool:
    return rel.startswith(WRITABLE)


def digest(text: str | None) -> str:
    return ABSENT if text is None else hashlib.sha256(text.encode()).hexdigest()[:16]


def frontmatter(text: str) -> dict[str, Any]:
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    try:
        data = yaml.safe_load(text[4:end])
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def current(cfg: Config, rel: str) -> str | None:
    """The note's exact text (line endings preserved), or None if it does not exist."""
    path = cfg.vault_dir / rel
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8", newline="") as f:
            return f.read()
    except UnicodeDecodeError:
        raise ToolError(f"{rel} is not UTF-8; edit it by hand", code=INVALID) from None


def read(cfg: Config, rel: str) -> dict[str, Any]:
    rel = normalize(rel)
    text = current(cfg, rel)
    if text is None:
        raise ToolError(f"no such note: {rel}")
    return {
        "path": rel,
        "hash": digest(text),
        "maintained_by": frontmatter(text).get("maintained_by"),
        "writable": is_writable(rel),
        "text": text,
    }


def check_writable(rel: str) -> None:
    if not is_writable(rel):
        raise ToolError(f"the agent may not write {rel}; writable: {', '.join(WRITABLE)}", code=INVALID)


def _check_hash(cfg: Config, rel: str, expected: str) -> str | None:
    text = current(cfg, rel)
    if digest(text) != expected:
        raise ToolError(
            f"{rel} changed since it was read; read it again and redo the edit",
            code=CONFLICT,
            hash=digest(text),
        )
    return text


@_locked
def write(
    cfg: Config, rel: str, text: str | bytes, exclusive: bool = False, expected: str | None = None
) -> dict[str, Any]:
    """Atomic write (temp file + rename in the same directory), then journal.

    `text` is a note (written as UTF-8) or the bytes of an attachment.

    With `exclusive`, the temp file is published with link(2), which fails if
    the path exists, so a note that appeared since the caller checked is never
    clobbered.

    The note's current state is committed first if a device changed it, so
    the next agent commit holds only the agent's change.

    `expected` (the digest the caller checked) is checked again right before
    publishing: the snapshot and blob steps run several git processes, and a
    device may write the note meanwhile.
    """
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    history.snapshot_path(cfg, rel)
    post = history.store_blob(cfg, data)
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sb-tmp-", suffix=path.suffix, dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o660)
        if expected is not None:
            _check_hash(cfg, rel, expected)
        if exclusive:
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise ToolError(
                    f"{rel} already exists; read it and append instead", code=CONFLICT
                ) from None
        else:
            os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)  # gone after replace; the extra name after link
    with cfg.pending_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"path": rel, "post": post}) + "\n")  # ASCII: one line per entry
    return {"path": rel, "hash": hashlib.sha256(data).hexdigest()[:16]}  # = digest(text) for notes


@_locked
def create(cfg: Config, rel: str, text: str) -> dict[str, Any]:
    rel = normalize(rel)
    check_writable(rel)
    if current(cfg, rel) is not None:
        raise ToolError(f"{rel} already exists; read it and append instead", code=CONFLICT)
    return write(cfg, rel, clean_links(text), exclusive=True, expected=ABSENT)


def insert_under_heading(text: str, heading: str, line: str) -> str:
    """Add `line` at the end of `heading`'s section (created at the end if missing).

    The heading matches ignoring trailing whitespace. The section ends at the
    next H1/H2 or a `---` rule; the file's line endings (LF or CRLF) are kept.
    """
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.rstrip("\r\n").split(nl)
    start = next((i for i, ln in enumerate(lines) if ln.rstrip() == heading), None)
    if start is None:
        return nl.join(lines) + f"{nl}{nl}{heading}{nl}{line}{nl}"
    end = start + 1
    while end < len(lines) and not SECTION_END.match(lines[end]) and lines[end] != "---":
        end += 1
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    lines.insert(at, line)
    return nl.join(lines) + nl


@_locked
def append_learned(cfg: Config, rel: str, bullet: str, expected: str) -> dict[str, Any]:
    rel = normalize(rel)
    check_writable(rel)
    text = _check_hash(cfg, rel, expected)
    if text is None:
        raise ToolError(f"no such note: {rel}; create it instead", code=INVALID)
    body = clean_links(" ".join(bullet.removeprefix("- ").split()))  # one line: no injected headings
    if not body:
        raise ToolError("empty bullet", code=INVALID)
    line = f"- {body}"
    if line in text.splitlines():
        return {"path": rel, "hash": digest(text), "unchanged": True}
    return write(cfg, rel, insert_under_heading(text, LEARNED, line), expected=expected)


@_locked
def replace(cfg: Config, rel: str, text: str, expected: str) -> dict[str, Any]:
    rel = normalize(rel)
    check_writable(rel)
    old = _check_hash(cfg, rel, expected)
    if old is None:
        raise ToolError(f"no such note: {rel}; create it instead", code=INVALID)
    if frontmatter(old).get("maintained_by") != "agent":
        raise ToolError(f"{rel} is not agent-maintained; append under {LEARNED} instead", code=INVALID)
    if frontmatter(text).get("maintained_by") != "agent":
        raise ToolError("the new text must keep maintained_by: agent in its frontmatter", code=INVALID)
    return write(cfg, rel, clean_links(text), expected=expected)


@_locked
def add_line(cfg: Config, rel: str, line: str) -> dict[str, Any]:
    """Append one line at the end of an agent-maintained note (e.g. _meta/index.md).

    Append-only, so no --expect: the note is re-read and its hash re-checked
    right before publishing; a device edit in between (CONFLICT) is retried
    on the fresh text, ATTEMPTS times in all. Line endings (LF/CRLF) are kept.
    """
    rel = normalize(rel)
    check_writable(rel)
    body = clean_links(" ".join(line.split()))  # one line: no injected headings or frontmatter
    if not body:
        raise ToolError("empty line", code=INVALID)
    for attempt in range(ATTEMPTS):
        text = current(cfg, rel)
        if text is None:
            raise ToolError(f"no such note: {rel}; create it instead", code=INVALID)
        if frontmatter(text).get("maintained_by") != "agent":
            raise ToolError(f"{rel} is not agent-maintained; use append for the owner's notes", code=INVALID)
        nl = "\r\n" if "\r\n" in text else "\n"
        try:
            return write(cfg, rel, text.rstrip("\r\n") + nl + body + nl, expected=digest(text))
        except ToolError as err:
            if err.code != CONFLICT or attempt == ATTEMPTS - 1:
                raise
    raise AssertionError("unreachable")


@_locked
def seed_meta(cfg: Config) -> list[str]:
    created = []
    for rel, text in META_SEED.items():
        if current(cfg, rel) is None:
            try:
                write(cfg, rel, text, exclusive=True, expected=ABSENT)
            except ToolError as err:
                if err.code != CONFLICT:  # CONFLICT: it appeared meanwhile; keep it
                    raise
                continue
            created.append(rel)
    return created


def search(cfg: Config, query: str, limit: int = 30) -> dict[str, Any]:
    """All terms must appear (path or body); filename matches rank higher."""
    terms = [t.lower() for t in clean_links(query).split()]  # notes hold links without tracking
    if not terms:
        raise ToolError("empty query", code=INVALID)
    hits = []
    for path in sorted(cfg.vault_dir.rglob("*.md")):
        rel = path.relative_to(cfg.vault_dir).as_posix()
        if any(part.startswith(".") for part in PurePosixPath(rel).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hay = f"{rel}\n{text}".lower()
        if not all(t in hay for t in terms):
            continue
        score = sum(hay.count(t) for t in terms) + 5 * sum(t in rel.lower() for t in terms)
        lines = [ln.strip() for ln in text.split("\n") if any(t in ln.lower() for t in terms)][:3]
        hits.append({"path": rel, "score": score, "lines": lines})
    hits.sort(key=lambda h: -h["score"])
    return {"query": query, "results": hits[:limit]}
