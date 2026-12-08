"""One image per source (an article's lead image, a video's thumbnail), kept in the vault.

The URL comes from vault-extract's meta.image, i.e. from the page: it is
fetched like any link (public addresses only, redirects checked) with a
small size cap, and kept only if its bytes are an image every Obsidian
client shows. The file is named after the extraction id, so capturing a
source again reuses its image, and it is journaled like a note: the
capture's commit includes it and vault-undo removes it.
"""

from __future__ import annotations

import re
from typing import Any

from . import history, vault
from .common import INVALID, Config, ToolError, fetch

ATTACHMENTS = "Sources/attachments"
MAX_IMAGE_BYTES = 2 * 1024 * 1024
# Smaller is a spacer or tracking pixel, not a picture worth keeping.
MIN_IMAGE_BYTES = 1024
EXTRACT_ID = re.compile(r"[0-9a-f]{12}")


def sniff(data: bytes) -> str | None:
    """The extension of an image format every Obsidian client renders, from its magic bytes.

    No SVG (a document that can carry scripts and external references) and
    no AVIF/HEIC (not shown everywhere).
    """
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _result(rel: str, size: int, existing: bool) -> dict[str, Any]:
    return {"path": rel, "embed": f"![[{rel}]]", "bytes": size, "existing": existing}


def attach(cfg: Config, url: str, rid: str) -> dict[str, Any]:
    if not EXTRACT_ID.fullmatch(rid):
        raise ToolError("--id must be the 12-character id that vault-extract printed", code=INVALID)
    got = fetch(url, max_bytes=MAX_IMAGE_BYTES)
    ext = sniff(got.body)
    if ext is None:
        raise ToolError(
            f"not a JPEG, PNG, GIF or WebP image ({got.content_type or 'no content type'}): {url}",
            code=INVALID,
        )
    if len(got.body) < MIN_IMAGE_BYTES:
        raise ToolError(f"image too small to be worth keeping ({len(got.body)} bytes): {url}", code=INVALID)
    rel = f"{ATTACHMENTS}/{rid}.{ext}"
    with history.locked(cfg):
        path = cfg.vault_dir / rel
        if path.is_file() and not path.is_symlink():  # an earlier capture of this source
            return _result(rel, path.stat().st_size, existing=True)
        vault.write(cfg, rel, got.body, exclusive=True)
    return _result(rel, len(got.body), existing=False)
