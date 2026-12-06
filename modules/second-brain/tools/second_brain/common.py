"""Configuration and the JSON CLI contract.

Every CLI prints exactly one JSON object on stdout. On failure it prints
{"error": "...", ...} and exits non-zero:
  1 could not do it, 2 invalid input (fix and retry),
  3 rate limited (retry later), 4 conflict (re-read, redo the edit).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

INVALID = 2
RATE_LIMITED = 3
CONFLICT = 4

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) second-brain/0.1"
HTTP_TIMEOUT = 30
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_REDIRECTS = 5

_CACHE_PREFIX = re.compile(r"^doc_[0-9a-f]{12}_")


class ToolError(Exception):
    """Expected failure; reported as {"error": ...} with exit code `code`."""

    def __init__(self, message: str, code: int = 1, **extra: Any):
        super().__init__(message)
        self.code = code
        self.extra = extra


@dataclass(frozen=True)
class Config:
    vault_dir: Path
    state_dir: Path
    document_dir: Path  # Hermes' Telegram document cache: the only local files we read
    whisper_model: str
    whisper_max_seconds: int

    @property
    def git_dir(self) -> Path:
        return self.state_dir / "vault.git"

    @property
    def raw_dir(self) -> Path:
        return self.state_dir / "raw"

    @property
    def pending_file(self) -> Path:
        return self.state_dir / "pending-paths"

    @property
    def scan_request(self) -> Path:
        return self.state_dir / "nextcloud-scan-request"


def config() -> Config:
    env = os.environ.get
    return Config(
        vault_dir=Path(env("SB_VAULT_DIR", "/vault/datastorage/obsidian")),
        state_dir=Path(env("SB_STATE_DIR", "/var/lib/hermes/second-brain")),
        document_dir=Path(env("SB_DOCUMENT_DIR", "/var/lib/hermes/.hermes/cache/documents")),
        whisper_model=env("SB_WHISPER_MODEL", "small"),
        whisper_max_seconds=int(env("SB_WHISPER_MAX_SECONDS", "7200")),
    )


@dataclass(frozen=True)
class Fetched:
    body: bytes
    content_type: str
    final_url: str
    encoding: str | None

    def text(self) -> str:
        if self.encoding:
            try:
                return self.body.decode(self.encoding, errors="replace")
            except LookupError:  # bogus charset from the server
                pass
        return self.body.decode("utf-8", errors="replace")


def _declared_encoding(content_type: str, requests_encoding: str | None) -> str | None:
    """Trust requests' encoding only when the server declared a charset.

    Without one, requests reports ISO-8859-1 for text/*, which garbles UTF-8
    pages that declare their charset only in <meta>.
    """
    return requests_encoding if "charset=" in content_type.lower() else None


def is_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def strip_cache_prefix(name: str) -> str:
    """Hermes caches Telegram documents as doc_<12 hex>_<original name>."""
    return _CACHE_PREFIX.sub("", name, count=1)


def _require_public(url: str) -> None:
    """Refuse anything but http(s) to globally routable addresses.

    The server hosts admin UIs and databases on loopback, the LAN and the
    tailnet; a link (or a redirect) must not reach them. Every address the
    host resolves to must be global. DNS rebinding between this check and
    the connection is out of scope (the unit's IPAddressDeny backs this up).
    """
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise ToolError(f"only http(s) URLs can be fetched: {url}", code=INVALID)
    host = parts.hostname
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError as err:
        raise ToolError(f"bad URL: {url}: {err}", code=INVALID) from err
    if not host:
        raise ToolError(f"bad URL (no host): {url}", code=INVALID)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as err:
        raise ToolError(f"fetch failed: cannot resolve {host}: {err}") from err
    for *_, sockaddr in infos:
        addr = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if not addr.is_global or addr.is_multicast:  # 224/4 counts as "global"
            raise ToolError(f"refusing to fetch a private or local address: {host}", code=INVALID)
    if not infos:
        raise ToolError(f"fetch failed: {host} has no addresses")


def _request(method: str, url: str, **kwargs: Any) -> requests.Response:
    """One request, following up to MAX_REDIRECTS redirects by hand, each hop checked."""
    for _ in range(MAX_REDIRECTS + 1):
        _require_public(url)
        resp = requests.request(
            method,
            url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en;q=1.0, *;q=0.5"},
            timeout=HTTP_TIMEOUT,
            allow_redirects=False,
            **kwargs,
        )
        if not resp.is_redirect:
            return resp
        resp.close()
        url = urljoin(url, resp.headers["Location"])
    raise ToolError(f"too many redirects (more than {MAX_REDIRECTS})")


def fetch(url: str) -> Fetched:
    """GET with a browser-ish UA, redirects followed, public addresses only, and a size cap."""
    try:
        with _request("GET", url, stream=True) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            for chunk in resp.iter_content(64 * 1024):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise ToolError(f"download larger than {MAX_DOWNLOAD_BYTES // 2**20} MiB")
                chunks.append(chunk)
            ctype = resp.headers.get("Content-Type", "")
            return Fetched(
                body=b"".join(chunks),
                content_type=ctype.lower(),
                final_url=resp.url,
                encoding=_declared_encoding(ctype, resp.encoding),
            )
    except requests.RequestException as err:
        raise ToolError(f"fetch failed: {err}") from err


def content_type(url: str) -> str:
    """Best-effort Content-Type without downloading the body; "" when unknown or refused."""
    try:
        with _request("HEAD", url) as resp:
            if not resp.ok:  # an error page's text/html says nothing about the resource
                return ""
            return resp.headers.get("Content-Type", "").lower()
    except (requests.RequestException, ToolError):
        return ""


def emit(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")


def run_cli(fn: Callable[[], Any]) -> None:
    """Run `fn`, print its result as one JSON object; every failure is one JSON object too."""
    try:
        out = json.dumps(fn(), ensure_ascii=False, default=str)
    except ToolError as err:
        emit({**err.extra, "error": str(err)})
        sys.exit(err.code)
    except Exception as err:  # the contract: always exactly one JSON object
        traceback.print_exc(file=sys.stderr)
        emit({"error": f"internal error: {type(err).__name__}: {err}"})
        sys.exit(1)
    sys.stdout.write(out + "\n")
