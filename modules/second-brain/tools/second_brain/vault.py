"""Vault access: a write policy, compare-and-swap, atomic writes.

Paths are vault-relative POSIX strings. Every successful write is recorded in
the pending-paths journal; vault-commit turns the journal into one commit.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .common import CONFLICT, INVALID, Config, ToolError

# Everything else (Templates/, 40-Archive/, .obsidian/, root notes, 00-Inbox/)
# is read-only to the agent. The Hermes unit also mounts .obsidian, Templates
# and 40-Archive read-only, so this is enforced twice.
WRITABLE = ("Sources/", "Periodic Notes/Daily/", "10-Projects/", "20-Areas/", "30-Resources/", "_meta/")
LEARNED = "## Learned"
ABSENT = "absent"

META_SEED = {
    "_meta/index.md": (
        "---\nmaintained_by: agent\n---\n# Index\n\n"
        "One line per source and agent-maintained note: `- [[path]] — summary`.\n"
    ),
    "_meta/log.md": (
        "---\nmaintained_by: agent\n---\n# Log\n\n"
        "Newest last: `- YYYY-MM-DD HH:MM <action> <what>`.\n"
    ),
}


def normalize(rel: str) -> str:
    p = PurePosixPath(rel.strip())
    if not rel.strip() or p.is_absolute() or any(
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
    path = cfg.vault_dir / rel
    return path.read_text(encoding="utf-8") if path.is_file() else None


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


def _check_writable(rel: str) -> None:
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


def write(cfg: Config, rel: str, text: str) -> dict[str, Any]:
    """Atomic write (temp file + rename in the same directory), then journal."""
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sb-tmp-", suffix=".md", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o660)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with cfg.pending_file.open("a", encoding="utf-8") as f:
        f.write(rel + "\n")
    return {"path": rel, "hash": digest(text)}


def create(cfg: Config, rel: str, text: str) -> dict[str, Any]:
    rel = normalize(rel)
    _check_writable(rel)
    if current(cfg, rel) is not None:
        raise ToolError(f"{rel} already exists; read it and append instead", code=CONFLICT)
    return write(cfg, rel, text)


def insert_under_heading(text: str, heading: str, line: str) -> str:
    """Add `line` at the end of `heading`'s section (created at the end if missing)."""
    lines = text.rstrip("\n").split("\n")
    try:
        start = lines.index(heading)
    except ValueError:
        return "\n".join(lines) + f"\n\n{heading}\n{line}\n"
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## ") and lines[end] != "---":
        end += 1
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    lines.insert(at, line)
    return "\n".join(lines) + "\n"


def append_learned(cfg: Config, rel: str, bullet: str, expected: str) -> dict[str, Any]:
    rel = normalize(rel)
    _check_writable(rel)
    text = _check_hash(cfg, rel, expected)
    if text is None:
        raise ToolError(f"no such note: {rel}; create it instead", code=INVALID)
    line = bullet if bullet.startswith("- ") else f"- {bullet}"
    if line in text.split("\n"):
        return {"path": rel, "hash": digest(text), "unchanged": True}
    return write(cfg, rel, insert_under_heading(text, LEARNED, line))


def replace(cfg: Config, rel: str, text: str, expected: str) -> dict[str, Any]:
    rel = normalize(rel)
    _check_writable(rel)
    old = _check_hash(cfg, rel, expected)
    if old is None:
        raise ToolError(f"no such note: {rel}; create it instead", code=INVALID)
    if frontmatter(old).get("maintained_by") != "agent":
        raise ToolError(f"{rel} is not agent-maintained; append under {LEARNED} instead", code=INVALID)
    if frontmatter(text).get("maintained_by") != "agent":
        raise ToolError("the new text must keep maintained_by: agent in its frontmatter", code=INVALID)
    return write(cfg, rel, text)


def seed_meta(cfg: Config) -> list[str]:
    created = []
    for rel, text in META_SEED.items():
        if current(cfg, rel) is None:
            write(cfg, rel, text)
            created.append(rel)
    return created


def search(cfg: Config, query: str, limit: int = 30) -> dict[str, Any]:
    """All terms must appear (path or body); filename matches rank higher."""
    terms = [t.lower() for t in query.split()]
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
