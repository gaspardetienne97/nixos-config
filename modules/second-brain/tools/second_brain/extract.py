"""Dispatch a source to its extractor and keep the full text server-side.

The full text goes to <state>/raw/<id>.md (not the vault, not synced); the
agent reads it from there and the source note keeps only what matters.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import article, pdf, youtube
from .common import Config, ToolError, content_type

YOUTUBE_HOSTS = {"youtube.com", "youtu.be", "music.youtube.com"}


def detect_kind(source: str) -> str:
    if not source.startswith(("http://", "https://")):
        return "pdf" if source.lower().endswith(".pdf") else "text"
    url = urlparse(source)
    host = (url.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host in YOUTUBE_HOSTS:
        return "video"
    if url.path.lower().endswith(".pdf"):
        return "pdf"
    return "pdf" if "pdf" in content_type(source) else "article"


def _local_text(source: str) -> dict[str, Any]:
    path = Path(source)
    if not path.is_file():
        raise ToolError(f"no such file: {source}")
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        raise ToolError(f"{path.name} is empty")
    return {"title": path.stem, "text": text, "meta": {"type": "text", "source_url": ""}}


def _write_atomically(path: Path, content: str) -> None:
    """The agent may be reading the previous version; never show it a torn file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def extract(cfg: Config, source: str) -> dict[str, Any]:
    kind = detect_kind(source)
    if kind == "video":
        got = youtube.extract_video(source, cfg)
    elif kind == "pdf":
        got = pdf.extract_pdf(source)
    elif kind == "article":
        got = article.extract_article(source)  # may turn out to be a PDF
    else:
        got = _local_text(source)
    origin = got["meta"].get("source_url") or source
    rid = hashlib.sha256(origin.encode()).hexdigest()[:12]
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    raw = cfg.raw_dir / f"{rid}.md"
    _write_atomically(raw, f"# {got['title']}\n\nSource: {origin}\n\n{got['text']}\n")
    return {
        "id": rid,
        "kind": got["meta"].get("type") or kind,
        "title": got["title"],
        "meta": got["meta"],
        "raw_path": str(raw),
        "chars": len(got["text"]),
    }
