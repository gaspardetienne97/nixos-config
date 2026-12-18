"""Client for the transcription service (stt_server.py) over its Unix socket."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from . import stt
from .captions import Cue
from .common import Config, ToolError


class Refused(ToolError):
    """The service's final verdict on this audio (no usable speech, too long): another
    engine would not do better, unlike when the service itself is down or broken."""


def _read_reply(sock: socket.socket) -> bytes:
    data = b""
    while True:
        try:
            chunk = sock.recv(65536)
        except ConnectionResetError:
            # A server that closes with our audio unread (an early refusal) resets the
            # connection, but only after everything it sent: one whole line is its reply.
            if data.endswith(b"\n"):
                break
            raise
        if not chunk:
            break
        data += chunk
        if len(data) > stt.MAX_REPLY_BYTES:
            raise ToolError("transcription service reply is too large")
    return data


def transcribe(cfg: Config, audio: Path, language: str | None) -> dict[str, Any]:
    """Send `audio` (any format ffmpeg reads) and return the service's reply.

    `language` is a hint (e.g. YouTube's listed language); None lets the service detect it.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(cfg.stt_timeout)
        try:
            sock.connect(str(cfg.stt_socket))
        except OSError as err:
            raise ToolError(f"transcription service unavailable ({err.strerror or err})") from None
        try:
            try:
                sock.sendall(stt.encode_header(language, cfg.whisper_max_seconds))
                with audio.open("rb") as f:
                    while chunk := f.read(1 << 20):
                        sock.sendall(chunk)
                sock.shutdown(socket.SHUT_WR)
            except (BrokenPipeError, ConnectionResetError):
                # The server refuses early (bad header, audio over its limit) by replying and
                # closing without reading the rest: its reply, if any, is already here.
                data = _read_reply(sock)
                if not data.strip():
                    raise
            else:
                data = _read_reply(sock)
        except TimeoutError:
            raise ToolError(f"transcription took over {cfg.stt_timeout // 60} min") from None
        except OSError as err:
            raise ToolError(f"transcription service failed ({err})") from None
    if not data.strip():
        raise ToolError("transcription service stopped without a reply (time or memory limit?)")
    try:
        reply = json.loads(data)
    except ValueError:
        raise ToolError("transcription service sent an unreadable reply") from None
    if not isinstance(reply, dict):
        raise ToolError("transcription service sent an unreadable reply")
    if not reply.get("ok"):
        error, detail = reply.get("error"), reply.get("detail") or ""
        if error == "unusable":
            raise Refused(f"unusable transcript ({detail}); nothing to save")
        if error == "too_long":
            raise Refused(detail)
        raise ToolError(f"transcription failed: {error}: {detail}")
    return reply


def cues(reply: dict[str, Any]) -> list[Cue]:
    return [Cue(float(start), str(text)) for start, text in reply.get("cues") or []]
