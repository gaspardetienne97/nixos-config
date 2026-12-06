"""The vault note contract: validate a capture record, render it, write it.

Contract (docs/knowledge-agent.md): 00-Inbox/YYYY-MM-DD-slug.md, written
atomically, frontmatter id/type/title/source_url/captured/status/publish/
tags/category/task_uid/task_url/confidence, body H1 + summary callout + Key
points + Source line. `status` and `publish` are set here, never taken from
input: every agent-written note starts as needs-review and unpublished.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import jsonschema
import yaml

TYPES = ("article", "video", "pdf", "note", "email")
CATEGORIES = ("Project", "Area", "Resource", "Archive")
TAG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
SLUG_MAX = 60
NOTE_MODE = 0o660  # owner + group `vault` (Syncthing, me); nobody else

# What the agent's summary must look like (the only LLM-shaped input).
SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "summary", "key_points", "tasks", "confidence"],
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
        "key_points": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {"type": "string", "minLength": 1, "maxLength": 500},
        },
        "tasks": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["title", "reason"],
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "reason": {"type": "string", "minLength": 1, "maxLength": 500},
                },
            },
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

# Everything a note is rendered from: summary + classification + source.
RECORD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "type", "title", "source_url", "category", "tags",
        "summary", "key_points", "tasks", "confidence",
    ],  # fmt: skip
    "properties": {
        **SUMMARY_SCHEMA["properties"],
        "type": {"enum": list(TYPES)},
        "source_url": {"type": "string"},
        "category": {"enum": list(CATEGORIES)},
        "tags": {
            "type": "array",
            "minItems": 3,
            "maxItems": 6,
            "uniqueItems": True,
            "items": {"type": "string", "pattern": TAG_PATTERN},
        },
    },
}


def problems(instance: Any, schema: dict[str, Any]) -> list[str]:
    """Human-readable schema violations, empty when valid."""
    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.message}"
        for e in sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    ]


def slugify(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    return slug[:SLUG_MAX].rstrip("-") or "untitled"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def render(record: dict[str, Any], note_id: str, captured: datetime) -> str:
    frontmatter = {
        "id": note_id,
        "type": record["type"],
        "title": _one_line(record["title"]),
        "source_url": record["source_url"],
        # Local time without offset: Obsidian's date-time property format.
        "captured": captured.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "needs-review",
        "publish": False,
        "tags": record["tags"],
        "category": record["category"],
        "task_uid": "",
        "task_url": "",
        "confidence": round(float(record["confidence"]), 2),
    }
    title = _one_line(record["title"])
    summary = "\n".join(f"> {line}" if line else ">" for line in record["summary"].strip().splitlines())
    points = "\n".join(f"- {_one_line(p)}" for p in record["key_points"])
    url = record["source_url"]
    label = title.replace("[", "(").replace("]", ")")
    source = f"[{label}]({url})" if url else "WhatsApp"
    return (
        "---\n"
        + yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True, width=10_000)
        + "---\n\n"
        + f"# {title}\n\n"
        + f"> [!summary]\n{summary}\n\n"
        + f"## Key points\n\n{points}\n\n"
        + f"Source: {source} · captured {captured:%Y-%m-%d}\n"
    )


def write_atomic(directory: Path, stem: str, content: str) -> Path:
    """Write to a temp file, then hard-link it into place without clobbering.

    link(2) fails if the target exists, so two captures with the same title
    on the same day get -2, -3... instead of overwriting each other.
    """
    fd, tmp = tempfile.mkstemp(prefix=".ka-tmp-", suffix=".md", dir=directory)
    try:
        # mkstemp creates 0600, and on the vault's ACLs the group bits become
        # the mask: Syncthing (group `vault`) could not read the note.
        os.fchmod(fd, NOTE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        for n in range(1, 100):
            target = directory / (f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
            try:
                os.link(tmp, target)
                return target
            except FileExistsError:
                continue
        raise FileExistsError(f"too many notes named {stem}")
    finally:
        os.unlink(tmp)


def write_note(record: dict[str, Any], inbox: Path, now: datetime | None = None) -> dict[str, Any]:
    """Validate, render and write. Returns the note's id, path and title."""
    found = problems(record, RECORD_SCHEMA)
    if found:
        raise ValueError(found)
    captured = (now or datetime.now()).replace(microsecond=0)
    note_id = str(uuid.uuid4())
    path = write_atomic(
        inbox,
        f"{captured:%Y-%m-%d}-{slugify(record['title'])}",
        render(record, note_id, captured),
    )
    return {"id": note_id, "path": str(path), "file": path.name, "title": _one_line(record["title"])}
