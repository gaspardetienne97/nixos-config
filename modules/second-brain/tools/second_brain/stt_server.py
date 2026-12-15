"""The transcription service. One process per request: systemd's socket
activation (Accept=yes) hands it the connection as stdin/stdout. It reads the
header and audio (stt.py), converts to 16 kHz mono with ffmpeg, picks an engine
by language, refuses garbage, and writes one JSON line.

Languages Parakeet knows go to Parakeet (CPU); the rest go to Whisper
large-v3-turbo (the P2000, or the CPU when CUDA fails).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import traceback
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

from . import stt
from .captions import Cue

MAX_AUDIO_BYTES = 1024 * 1024 * 1024  # 45 min of any real codec is far smaller
FFMPEG_TIMEOUT = 600
PARAKEET = "parakeet-tdt-0.6b-v3"
WHISPER = "whisper-large-v3-turbo"


class Failure(Exception):
    """An expected refusal, reported as {"ok": false, "error": error, "detail": detail}."""

    def __init__(self, error: str, detail: str):
        super().__init__(detail)
        self.error = error
        self.detail = detail


class Engines(Protocol):
    def detect_language(self, wav: Path) -> str: ...
    def parakeet(self, wav: Path) -> list[Cue]: ...
    def whisper(self, wav: Path, language: str | None) -> tuple[list[Cue], str, str]:
        """-> (cues, language, device)"""
        ...


@dataclass(frozen=True)
class Result:
    cues: list[Cue]
    engine: str
    device: str
    language: str


def _run(wav: Path, language: str, engines: Engines) -> Result:
    if language in stt.PARAKEET_LANGS:
        return Result(engines.parakeet(wav), PARAKEET, "cpu", language)
    cues, got_language, device = engines.whisper(wav, language)
    return Result(cues, WHISPER, device, got_language)


def route(wav: Path, seconds: float, hint: str | None, engines: Engines) -> Result:
    result = _run(wav, hint or engines.detect_language(wav), engines)
    reason = stt.unusable(result.cues, seconds)
    if reason and hint:
        # A wrong listed language (YouTube metadata) garbles Parakeet: detect and retry once.
        detected = engines.detect_language(wav)
        if detected != hint:
            result = _run(wav, detected, engines)
            reason = stt.unusable(result.cues, seconds)
    if reason:
        raise Failure("unusable", reason)
    return result


def _copy_limited(inp: BinaryIO, dst: Path, limit: int) -> int:
    n = 0
    with dst.open("wb") as f:
        while chunk := inp.read(1 << 20):
            n += len(chunk)
            if n > limit:
                raise Failure("bad_request", f"audio is over {limit // (1024 * 1024)} MB")
            f.write(chunk)
    return n


def _to_wav(src: Path, dst: Path) -> None:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(dst)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise Failure("bad_audio", "ffmpeg took too long") from None
    if res.returncode != 0:
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        raise Failure("bad_audio", lines[-1] if lines else f"ffmpeg exited {res.returncode}")


def _seconds(wav: Path) -> float:
    with wave.open(str(wav), "rb") as w:
        return w.getnframes() / w.getframerate()


def _handle(inp: BinaryIO, make_engines: Callable[[], Engines]) -> dict:
    line = inp.readline(stt.MAX_HEADER_BYTES)
    if not line.endswith(b"\n"):
        raise Failure("bad_request", "missing header line")
    try:
        header = stt.decode_header(line)
    except ValueError as err:
        raise Failure("bad_request", str(err)) from None
    with tempfile.TemporaryDirectory(prefix="sb-stt-") as d:
        raw, wav = Path(d) / "audio", Path(d) / "audio.wav"
        if _copy_limited(inp, raw, MAX_AUDIO_BYTES) == 0:
            raise Failure("bad_request", "no audio")
        _to_wav(raw, wav)
        seconds = _seconds(wav)
        if seconds > header.max_seconds:
            raise Failure(
                "too_long", f"{seconds / 60:.0f} min is over the {header.max_seconds / 60:.0f}-min cap"
            )
        result = route(wav, seconds, header.language, make_engines())
    return {
        "ok": True,
        "engine": result.engine,
        "device": result.device,
        "language": result.language,
        "seconds": round(seconds, 1),
        "cues": [[c.start, c.text] for c in result.cues],
    }


def serve(inp: BinaryIO, out: BinaryIO, make_engines: Callable[[], Engines]) -> None:
    """Answer one request. Always writes exactly one JSON line."""
    try:
        reply = _handle(inp, make_engines)
    except Failure as f:
        reply = {"ok": False, "error": f.error, "detail": f.detail}
    except Exception as err:  # noqa: BLE001  (the contract: one JSON line, whatever happens)
        traceback.print_exc(file=sys.stderr)
        reply = {"ok": False, "error": "internal", "detail": f"{type(err).__name__}: {err}"}
    out.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
    out.flush()
