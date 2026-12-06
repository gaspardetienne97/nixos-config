"""Configuration and the JSON CLI contract.

Every CLI prints exactly one JSON object on stdout. On failure it prints
{"error": "...", ...} and exits non-zero:
  1 could not do it, 2 invalid input (fix and retry),
  3 rate limited (retry later), 4 conflict (re-read, redo the edit).
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

INVALID = 2
RATE_LIMITED = 3
CONFLICT = 4

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) second-brain/0.1"
HTTP_TIMEOUT = 30
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024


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


def fetch(url: str) -> Fetched:
    """GET with a browser-ish UA, redirects followed, and a size cap."""
    try:
        with requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en;q=1.0, *;q=0.5"},
            timeout=HTTP_TIMEOUT,
            stream=True,
            allow_redirects=True,
        ) as resp:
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
    """Best-effort Content-Type without downloading the body."""
    try:
        resp = requests.head(
            url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT, allow_redirects=True
        )
        if not resp.ok:  # an error page's text/html says nothing about the resource
            return ""
        return resp.headers.get("Content-Type", "").lower()
    except requests.RequestException:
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
