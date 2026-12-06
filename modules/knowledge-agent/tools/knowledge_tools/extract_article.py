"""extract-article URL -> {title, text, meta}. Trafilatura, Readability fallback."""

from __future__ import annotations

import argparse
from typing import Any

import lxml.html
import trafilatura
from readability import Document

from .common import ToolError, fetch, run_cli

# Below this, trafilatura probably grabbed boilerplate rather than the article.
MIN_TRAFILATURA_CHARS = 200
MIN_TEXT_CHARS = 50


def _readability(page: str) -> tuple[str, str]:
    doc = Document(page)
    body = lxml.html.fromstring(doc.summary(html_partial=True)).text_content()
    lines = (" ".join(line.split()) for line in body.splitlines())
    return doc.short_title(), "\n\n".join(line for line in lines if line)


def extract_article(url: str) -> dict[str, Any]:
    got = fetch(url)
    if "pdf" in got.content_type:
        raise ToolError("URL serves a PDF; use extract-pdf", kind="pdf")
    page = got.text()

    meta = trafilatura.extract_metadata(page, default_url=got.final_url)
    text = trafilatura.extract(
        page, url=got.final_url, include_comments=False, include_tables=True, favor_recall=True
    )
    extractor, fallback_title = "trafilatura", None
    if not text or len(text) < MIN_TRAFILATURA_CHARS:
        fallback_title, text = _readability(page)
        extractor = "readability"
    text = (text or "").strip()
    if len(text) < MIN_TEXT_CHARS:
        raise ToolError("no readable article text (paywall or JavaScript-only page?)")

    title = (meta.title if meta and meta.title else None) or fallback_title or got.final_url
    return {
        "title": title.strip(),
        "text": text,
        "meta": {
            "type": "article",
            "source_url": (meta.url if meta and meta.url else None) or got.final_url,
            "requested_url": url,
            "author": meta.author if meta else None,
            "published": meta.date if meta else None,
            "site": meta.sitename if meta else None,
            "extractor": extractor,
            "chars": len(text),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    args = parser.parse_args()
    run_cli(lambda: extract_article(args.url))
