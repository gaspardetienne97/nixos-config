"""extract-pdf URL|PATH -> {title, text, meta}. PyMuPDF text layer."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pymupdf

from .common import ToolError, fetch, run_cli

MAX_PAGES = 500
MIN_TEXT_CHARS = 100


def extract_pdf(source: str) -> dict[str, Any]:
    if source.startswith(("http://", "https://")):
        got = fetch(source)
        doc = pymupdf.open(stream=got.body, filetype="pdf")
        source_url, file_name = got.final_url, Path(got.final_url.split("?")[0]).name
    else:
        path = Path(source)
        if not path.is_file():
            raise ToolError(f"no such file: {source}")
        doc = pymupdf.open(path)
        source_url, file_name = "", path.name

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="URL or local path")
    args = parser.parse_args()
    run_cli(lambda: extract_pdf(args.source))
