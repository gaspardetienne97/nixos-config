"""PDF extraction: PyMuPDF text layer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf

from .common import ToolError, fetch

MAX_PAGES = 500
MIN_TEXT_CHARS = 100


def extract_pdf(source: str) -> dict[str, Any]:
    if source.startswith(("http://", "https://")):
        got = fetch(source)
        return extract_pdf_bytes(got.body, got.final_url)
    path = Path(source)
    if not path.is_file():
        raise ToolError(f"no such file: {source}")
    return _extract(_open(path), "", path.name)


def extract_pdf_bytes(body: bytes, source_url: str) -> dict[str, Any]:
    """A PDF already downloaded from `source_url`."""
    doc = _open(stream=body, filetype="pdf")
    return _extract(doc, source_url, Path(source_url.split("?")[0]).name)


def _open(*args: Any, **kwargs: Any) -> pymupdf.Document:
    try:
        return pymupdf.open(*args, **kwargs)
    except Exception as err:  # pymupdf raises its own FileDataError & co.
        raise ToolError(f"not a readable PDF: {err}") from err


def _extract(doc: pymupdf.Document, source_url: str, file_name: str) -> dict[str, Any]:
    with doc:
        pages = [doc[i].get_text("text") for i in range(min(doc.page_count, MAX_PAGES))]
        page_count = doc.page_count
        info = doc.metadata or {}
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if len(text) < MIN_TEXT_CHARS:
        raise ToolError("PDF has no text layer (scanned?); OCR is not set up")

    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    title = (info.get("title") or "").strip() or first_line[:150] or file_name
    return {
        "title": title,
        "text": text,
        "meta": {
            "type": "pdf",
            "source_url": source_url,
            "file_name": file_name,
            "author": (info.get("author") or "").strip() or None,
            "pages": page_count,
            "truncated": page_count > MAX_PAGES,
            "extractor": "pymupdf",
            "chars": len(text),
        },
    }
