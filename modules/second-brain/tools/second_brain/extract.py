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
from .common import INVALID, Config, ToolError, content_type, is_url, strip_cache_prefix, without_tracking

YOUTUBE_HOSTS = {"youtube.com", "youtu.be", "music.youtube.com"}


def detect_kind(source: str) -> str:
    if not is_url(source):
        return "pdf" if source.lower().endswith(".pdf") else "text"
    url = urlparse(source)
    host = (url.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host in YOUTUBE_HOSTS:
        return "video"
    if url.path.lower().endswith(".pdf"):
        return "pdf"
    return "pdf" if "pdf" in content_type(source) else "article"


def _cached_document(cfg: Config, source: str) -> Path:
    """Local files only from Hermes' Telegram document cache, never elsewhere on the server."""
    path = Path(source)
    if not path.is_file():
        raise ToolError("not a URL (missing https://) or a file from the document cache", code=INVALID)
    resolved = path.resolve()
    if not resolved.is_relative_to(cfg.document_dir.resolve()):
        raise ToolError("files must come from the Telegram document cache", code=INVALID)
    return resolved


def _local_file(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    if pdf.is_pdf(data) or path.suffix.lower() == ".pdf":
        return pdf.extract_pdf(str(path))
    unsupported = ToolError(
        f"unsupported file type {path.suffix or '(none)'}; send a PDF or plain text", code=INVALID
    )
    if b"\x00" in data:
        raise unsupported
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        raise unsupported from None
    if not text:
        raise ToolError(f"{path.name} is empty", code=INVALID)
    title = strip_cache_prefix(path.stem)
    return {"title": title, "text": text, "meta": {"type": "text", "source_url": ""}}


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
    if not is_url(source):
        path = _cached_document(cfg, source)
        kind, got = "text", _local_file(path)
        source = str(path)
    elif (kind := detect_kind(source)) == "video":
        got = youtube.extract_video(source, cfg)
    elif kind == "pdf":
        got = pdf.extract_pdf(source)  # may turn out to be HTML
    else:
        got = article.extract_article(source, cfg.solver_url)  # may turn out to be a PDF
    for key in ("source_url", "requested_url", "canonical_url"):  # one page, one address: how a repeat is found
        if found := got["meta"].get(key):
            got["meta"][key] = without_tracking(found)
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
