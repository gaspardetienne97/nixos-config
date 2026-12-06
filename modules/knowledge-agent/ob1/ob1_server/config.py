"""Settings from OB1_* environment variables (set by the systemd unit)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path


@dataclass(frozen=True)
class Config:
    dsn: str
    host: str
    port: int
    token: str
    ollama_url: str
    embed_model: str
    meta_model: str
    caldav_url: str
    caldav_user: str
    caldav_password_file: Path
    calendar_id: str
    tasks_web_base: str


def _read(path: str) -> str:
    return Path(path).read_text().strip()


@cache
def config() -> Config:
    env = os.environ.get
    return Config(
        dsn=env("OB1_DSN", "postgresql:///ob1?host=/run/postgresql"),
        host=env("OB1_HOST", "127.0.0.1"),
        port=int(env("OB1_PORT", "8098")),
        token=_read(os.environ["OB1_TOKEN_FILE"]),
        ollama_url=env("OB1_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        embed_model=env("OB1_EMBED_MODEL", "nomic-embed-text"),
        meta_model=env("OB1_META_MODEL", "qwen3:4b"),
        caldav_url=env("OB1_CALDAV_URL", ""),
        caldav_user=env("OB1_CALDAV_USER", ""),
        caldav_password_file=Path(env("OB1_CALDAV_PASSWORD_FILE", "/dev/null")),
        calendar_id=env("OB1_CALENDAR_ID", "agent-inbox"),
        tasks_web_base=env("OB1_TASKS_WEB_BASE", "").rstrip("/"),
    )
