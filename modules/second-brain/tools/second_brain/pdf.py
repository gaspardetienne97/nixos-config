"""PDF extraction: PyMuPDF text layer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf

from . import article
from .common import INVALID, ToolError, fetch, is_url, strip_cache_prefix

MAX_PAGES = 500
MIN_TEXT_CHARS = 100


def is_pdf(data: bytes) -> bool:
    # Readers accept the header anywhere in the first 1024 bytes.
    return b"%PDF-" in data[:1024]


def extract_pdf(source: str) -> dict[str, Any]:
    if is_url(source):
        got = fetch(source)
        return extract_pdf_bytes(got.body, got.final_url, got.encoding)
    path = Path(source)
    if not path.is_file():
        raise ToolError(f"no such file: {source}", code=INVALID)
    data, name = path.read_bytes(), strip_cache_prefix(path.name)
    if not is_pdf(data):
        raise ToolError(f"not a PDF: {name}", code=INVALID)
    return _extract(_open(data), "", name)


def extract_pdf_bytes(body: bytes, source_url: str, encoding: str | None = None) -> dict[str, Any]:
    """A document already downloaded from `source_url` that claimed to be a PDF."""
    if not is_pdf(body):
        # A login or error page behind a .pdf link: read it as the HTML it is,
        # so the error says "paywall" rather than "scanned".
        return article.extract_html(body, source_url, encoding)
    return _extract(_open(body), source_url, Path(source_url.split("?")[0]).name)


def _open(data: bytes) -> pymupdf.Document:
    try:
        return pymupdf.open(stream=data, filetype="pdf")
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
