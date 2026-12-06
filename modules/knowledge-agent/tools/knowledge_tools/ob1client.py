"""Client for the OB1 service's REST API (modules/knowledge-agent/ob1)."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import requests

from .common import config

TIMEOUT = 120  # embeddings and CalDAV round-trips, on a CPU-only box


class OB1Error(Exception):
    pass


def _session() -> requests.Session:
    cfg = config()
    try:
        token = Path(cfg.ob1_token_file).read_text().strip()
    except OSError as err:
        raise OB1Error(f"no OB1 token: {err}") from err
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {token}"
    return s


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    try:
        resp = _session().request(method, f"{config().ob1_url}{path}", json=body, timeout=TIMEOUT)
    except requests.RequestException as err:
        raise OB1Error(f"OB1 unreachable: {err}") from err
    if resp.status_code >= 400:
        raise OB1Error(f"OB1 {path}: HTTP {resp.status_code} {resp.text[:300]}")
    return resp.json()


def lookup(url: str, record: bool) -> dict[str, Any]:
    return call("POST", "/api/v1/sources/lookup", {"url": url, "record": record})


def register_source(url: str, note_id: str, note_path: str, title: str) -> dict[str, Any]:
    return call("POST", "/api/v1/sources", {"url": url, "note_id": note_id, "note_path": note_path, "title": title})


def add_thought(content: str, kind: str, subject: str, metadata: dict[str, Any]) -> dict[str, Any]:
    return call("POST", "/api/v1/thoughts", {"content": content, "kind": kind, "subject": subject, "metadata": metadata})


def propose(title: str, description: str, note_id: str, note_path: str) -> dict[str, Any]:
    return call(
        "POST",
        "/api/v1/proposals",
        {"title": title, "description": description, "note_id": note_id, "note_path": note_path},
    )


def changes() -> list[dict[str, Any]]:
    return call("GET", "/api/v1/proposals/changes")


def close(uid: str, state: str) -> bool:
    return call("POST", "/api/v1/proposals/close", {"uid": uid, "state": state})["closed"]


def record_run(capture_id: str, stage: str, status: str, **extra: Any) -> None:
    """Best effort: a missing run row must never fail a capture."""
    try:
        call("POST", "/api/v1/runs", {"capture_id": capture_id, "stage": stage, "status": status, **extra})
    except OB1Error:
        pass


@contextmanager
def stage(capture_id: str, name: str, model: str | None = None):
    """Time a pipeline stage and record it in OB1 `runs`."""
    start = time.monotonic()
    try:
        yield
    except Exception as err:
        record_run(capture_id, name, "error", model=model, error=str(err),
                   duration_ms=int((time.monotonic() - start) * 1000))  # fmt: skip
        raise
    record_run(capture_id, name, "ok", model=model, duration_ms=int((time.monotonic() - start) * 1000))
