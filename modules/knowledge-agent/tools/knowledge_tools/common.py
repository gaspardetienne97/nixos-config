"""Shared plumbing: configuration, HTTP fetching and the JSON CLI contract.

Every CLI prints exactly one JSON object on stdout. Success: the tool's
result. Failure: {"error": "..."} with a non-zero exit (1 = could not do it,
2 = the input was invalid and can be repaired).

Configuration comes from KA_* environment variables, which the Nix wrapper
sets as defaults (Hermes strips most of the environment from terminal
children, so the wrapper is what actually delivers them).
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) knowledge-agent/0.1"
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
    capture_dir: Path
    ollama_url: str
    classify_model: str
    whisper_model: str
    whisper_max_seconds: int
    ob1_url: str
    ob1_token_file: str
    vault_name: str

    @property
    def inbox(self) -> Path:
        return self.vault_dir / "00-Inbox"


def config() -> Config:
    env = os.environ.get
    return Config(
        vault_dir=Path(env("KA_VAULT_DIR", "/vault/datastorage/obsidian")),
        capture_dir=Path(env("KA_CAPTURE_DIR", "/var/lib/hermes/workspace/captures")),
        ollama_url=env("KA_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        classify_model=env("KA_CLASSIFY_MODEL", "qwen3:4b"),
        whisper_model=env("KA_WHISPER_MODEL", "small"),
        whisper_max_seconds=int(env("KA_WHISPER_MAX_SECONDS", "7200")),
        ob1_url=env("KA_OB1_URL", "http://127.0.0.1:8098").rstrip("/"),
        ob1_token_file=env("KA_OB1_TOKEN_FILE", "/run/credentials/hermes-agent.service/ob1-token"),
        vault_name=env("KA_VAULT_NAME", "obsidian"),
    )


@dataclass(frozen=True)
class Fetched:
    body: bytes
    content_type: str
    final_url: str
    encoding: str | None

    def text(self) -> str:
        return self.body.decode(self.encoding or "utf-8", errors="replace")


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
            return Fetched(
                body=b"".join(chunks),
                content_type=resp.headers.get("Content-Type", "").lower(),
                final_url=resp.url,
                encoding=resp.encoding,
            )
    except requests.RequestException as err:
        raise ToolError(f"fetch failed: {err}") from err


def content_type(url: str) -> str:
    """Best-effort Content-Type without downloading the body."""
    try:
        resp = requests.head(
            url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT, allow_redirects=True
        )
        return resp.headers.get("Content-Type", "").lower()
    except requests.RequestException:
        return ""


def emit(obj: Any) -> None:
    json.dump(obj, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")


def run_cli(fn: Callable[[], Any]) -> None:
    """Run `fn`, print its result as JSON, map ToolError to an error object."""
    try:
        emit(fn())
    except ToolError as err:
        emit({"error": str(err), **err.extra})
        sys.exit(err.code)
