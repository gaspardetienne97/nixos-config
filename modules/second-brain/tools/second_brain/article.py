"""Article extraction: Trafilatura, Readability fallback."""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin

import lxml.html
import trafilatura
from readability import Document
from trafilatura.utils import decode_file

from . import pdf, solver
from .common import ToolError, fetch

# Below this, trafilatura probably grabbed boilerplate rather than the article.
MIN_TRAFILATURA_CHARS = 200
MIN_TEXT_CHARS = 50


def _readability(page: str) -> tuple[str, str]:
    doc = Document(page)
    body = lxml.html.fromstring(doc.summary(html_partial=True)).text_content()
    lines = (" ".join(line.split()) for line in body.splitlines())
    return doc.short_title(), "\n\n".join(line for line in lines if line)


def _image_url(image: str | None, page_url: str) -> str | None:
    """The page's lead image (og:image) as an absolute http(s) URL, or None."""
    if not image or not image.strip():
        return None
    url = urljoin(page_url, image.strip())
    return url if url.lower().startswith(("http://", "https://")) else None


def _decode(body: bytes, encoding: str | None) -> str:
    """The charset the HTTP header declared, else trafilatura's guess (UTF-8, then charset detection)."""
    if encoding:
        try:
            return body.decode(encoding, errors="replace")
        except LookupError:  # bogus charset from the server
            pass
    return decode_file(body)


def extract_article(url: str, solver_url: str = "") -> dict[str, Any]:
    try:
        got = fetch(url)
    except ToolError as err:
        if not solver_url or err.extra.get("http_status") not in solver.BLOCKED:
            raise
        got = solver.fetch(solver_url, url)
    # Routed here when HEAD said nothing (refused, or no .pdf in the path).
    if "pdf" in got.content_type or pdf.is_pdf(got.body):
        return pdf.extract_pdf_bytes(got.body, got.final_url, got.encoding)
    return extract_html(got.body, got.final_url, got.encoding, requested_url=url)


def extract_html(
    body: bytes, final_url: str, encoding: str | None = None, requested_url: str | None = None
) -> dict[str, Any]:
    """An HTML page already downloaded from `final_url`."""
    page = _decode(body, encoding)
    meta = trafilatura.extract_metadata(page, default_url=final_url)
    text = trafilatura.extract(
        page, url=final_url, include_comments=False, include_tables=True, favor_recall=True
    )
    extractor, fallback_title = "trafilatura", None
    if not text or len(text) < MIN_TRAFILATURA_CHARS:
        fallback_title, text = _readability(page)
        extractor = "readability"
    text = (text or "").strip()
    if len(text) < MIN_TEXT_CHARS:
        raise ToolError("no readable article text (paywall or JavaScript-only page?)")

    title = (meta.title if meta and meta.title else None) or fallback_title or final_url
    # The page's canonical claim is informative only: identity is where we actually were.
    canonical = meta.url if meta and meta.url and meta.url != final_url else None
    return {
        "title": title.strip(),
        "text": text,
        "meta": {
            "type": "article",
            "source_url": final_url,
            "requested_url": requested_url or final_url,
            "canonical_url": canonical,
            "author": meta.author if meta else None,
            "published": meta.date if meta else None,
            "site": meta.sitename if meta else None,
            "image": _image_url(meta.image if meta else None, final_url),
            "extractor": extractor,
            "chars": len(text),
        },
    }
