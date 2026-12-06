"""URL canonicalization for duplicate detection.

Two links to the same thing should give the same key: tracking parameters
stripped, shorteners resolved, YouTube's many URL shapes reduced to one,
host and query normalized. The key is only compared, never fetched.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "twclid",
    "mc_cid", "mc_eid", "igshid", "igsh", "si", "ref", "ref_src", "ref_url",
    "_hsenc", "_hsmi", "mkt_tok", "spm", "share", "srsltid", "trk",
}  # fmt: skip
TRACKING_PREFIXES = ("utm_", "pk_", "mtm_", "at_", "oly_", "__s")

SHORTENERS = {
    "bit.ly", "t.co", "tinyurl.com", "goo.gl", "ow.ly", "buff.ly", "lnkd.in",
    "dlvr.it", "is.gd", "rebrand.ly", "t.ly", "trib.al", "shorturl.at",
    "amzn.to", "a.co", "flip.it", "tiny.cc", "cutt.ly", "shorturl.gg",
}  # fmt: skip

YOUTUBE_HOSTS = {"youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"}
_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_PATH = re.compile(r"^/(?:shorts|embed|live|v)/([A-Za-z0-9_-]{11})")


def _host(netloc: str) -> str:
    host = netloc.rsplit("@", 1)[-1].lower()
    if host.endswith(":80") or host.endswith(":443"):
        host = host.rsplit(":", 1)[0]
    return host.removeprefix("www.")


def youtube_id(url: str) -> str | None:
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = _host(parts.netloc)
    if host == "youtu.be":
        vid = parts.path.strip("/").split("/")[0]
        return vid if _YT_ID.match(vid) else None
    if host in YOUTUBE_HOSTS:
        vid = dict(parse_qsl(parts.query)).get("v", "")
        if _YT_ID.match(vid):
            return vid
        m = _YT_PATH.match(parts.path)
        return m.group(1) if m else None
    return None


def normalize(url: str) -> str:
    """Canonical key without any network access."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    vid = youtube_id(url)
    if vid:
        return f"https://www.youtube.com/watch?v={vid}"
    parts = urlsplit(url)
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith(TRACKING_PREFIXES)
    )
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit(("https", _host(parts.netloc), path, urlencode(query), ""))


def resolve_shortener(url: str, timeout: float = 10.0) -> str:
    """Follow a known shortener's redirects; other URLs are returned as-is."""
    host = _host(urlsplit(url if "://" in url else f"https://{url}").netloc)
    if host not in SHORTENERS:
        return url
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            return str(client.head(url).url)
    except httpx.HTTPError:
        return url


def canonicalize(url: str, resolve: bool = True) -> str:
    return normalize(resolve_shortener(url) if resolve else url)
