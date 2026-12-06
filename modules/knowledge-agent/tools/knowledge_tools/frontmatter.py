"""Surgical frontmatter edits that never clobber a concurrent edit.

Only the given keys' lines change (or are appended to the frontmatter); the
rest of the note is kept byte for byte, so whatever I changed by hand
survives. The write is compare-and-swap: if the file changed between reading
and replacing it (Obsidian, Syncthing, me), nothing is written and the caller
retries on its next run.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

NOTE_MODE = 0o660


def _line(key: str, value: Any) -> str:
    # Block style: flow style would write the line as `{key: value}`.
    return yaml.safe_dump({key: value}, allow_unicode=True, width=10_000, default_flow_style=False).rstrip("\n")


def _bounds(lines: list[str]) -> tuple[int, int] | None:
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") in ("---", "..."):
            return 0, i
    return None


def read_field(path: Path, key: str) -> str | None:
    """A top-level scalar from the frontmatter (first 8 KiB), or None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(8192)
    except OSError:
        return None
    lines = head.splitlines(keepends=True)
    b = _bounds(lines)
    if b is None:
        return None
    pattern = re.compile(rf"^{re.escape(key)}:\s*(.*?)\s*$")
    for line in lines[b[0] + 1 : b[1]]:
        m = pattern.match(line.rstrip("\r\n"))
        if m:
            return m.group(1).strip("'\"")
    return None


def update(path: Path, updates: dict[str, Any]) -> bool:
    """Set top-level scalar keys. True if written, False if the note changed
    underneath us or has no frontmatter."""
    before = path.stat()
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    b = _bounds(lines)
    if b is None:
        return False
    start, end = b
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    body = lines[start + 1 : end]
    for key, value in updates.items():
        new = _line(key, value) + newline
        pattern = re.compile(rf"^{re.escape(key)}:")
        for i, line in enumerate(body):
            if pattern.match(line):
                body[i] = new
                break
        else:
            body.append(new)
    content = "".join(lines[: start + 1] + body + lines[end:])
    if content == text:
        return True

    fd, tmp = tempfile.mkstemp(prefix=".ka-tmp-", suffix=".md", dir=path.parent)
    try:
        os.fchmod(fd, NOTE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        now = path.stat()
        if (now.st_mtime_ns, now.st_size, now.st_ino) != (before.st_mtime_ns, before.st_size, before.st_ino):
            return False
        os.replace(tmp, path)
        tmp = None
        return True
    finally:
        if tmp is not None:
            os.unlink(tmp)
