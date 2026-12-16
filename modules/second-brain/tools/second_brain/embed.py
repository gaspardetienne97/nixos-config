"""Embeddings from the local Ollama, through a Unix-socket proxy (the
sandboxes deny TCP to loopback). nomic-embed-text wants task prefixes."""

from __future__ import annotations

import http.client
import json
import socket
from pathlib import Path

from .common import Config, ToolError

BATCH = 32
TIMEOUT = 120


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path):
        super().__init__("localhost", timeout=TIMEOUT)
        self._path = str(path)

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(TIMEOUT)
        try:
            s.connect(self._path)
        except OSError:
            s.close()
            raise
        self.sock = s


class Embedder:
    def __init__(self, sock: Path, model: str):
        self.sock, self.model = sock, model

    def _post(self, inputs: list[str]) -> list[list[float]]:
        conn = _UnixConnection(self.sock)
        try:
            body = json.dumps({"model": self.model, "input": inputs})
            conn.request("POST", "/api/embed", body, {"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
        except (OSError, http.client.HTTPException) as err:
            raise ToolError(f"embedding service unavailable: {err}") from err
        finally:
            conn.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        if resp.status != 200 or not isinstance(data, dict):
            detail = data.get("error") if isinstance(data, dict) else None
            raise ToolError(f"embedding failed: HTTP {resp.status}" + (f": {detail}" if detail else ""))
        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(inputs):
            raise ToolError("embedding failed: wrong number of vectors in the reply")
        return vectors

    def documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH):
            out += self._post([f"search_document: {t}" for t in texts[i : i + BATCH]])
        return out

    def query(self, text: str) -> list[float]:
        return self._post([f"search_query: {text}"])[0]


def from_config(cfg: Config) -> Embedder | None:
    return Embedder(cfg.ollama_socket, cfg.embed_model) if cfg.ollama_socket else None
