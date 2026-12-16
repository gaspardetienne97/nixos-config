"""The transcription service. One process per request: systemd's socket
activation (Accept=yes) hands it the connection as stdin/stdout. It reads the
header and audio (stt.py), converts to 16 kHz mono with ffmpeg, picks an engine
by language, refuses garbage, and writes one JSON line.

Languages Parakeet knows go to Parakeet (CPU); the rest go to Whisper
large-v3-turbo (the P2000, or the CPU when CUDA fails).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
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
    if hint not in stt.PARAKEET_LANGS and hint not in stt.WHISPER_LANGS:
        hint = None  # a code neither engine knows: Whisper would raise on it, so detect
    result = _run(wav, hint or engines.detect_language(wav), engines)
    reason = stt.unusable(result.cues, seconds)
    if reason and hint:
        # A wrong listed language (YouTube metadata) garbles Parakeet: detect and retry once.
        detected = engines.detect_language(wav)
        # Parakeet takes no language: between two of its languages a retry is the same run.
        if detected != hint and not {hint, detected} <= stt.PARAKEET_LANGS:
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


def _to_wav(src: Path, dst: Path, max_seconds: int) -> None:
    # -t: a 10-hour input stops one second past the cap (still too_long) instead of
    # filling the disk with WAV first.
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-t", str(max_seconds + 1),
           "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(dst)]
    try:
        # errors="replace": ffmpeg quotes file metadata, which need not be UTF-8.
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=FFMPEG_TIMEOUT)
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
        too_long = len(line) == stt.MAX_HEADER_BYTES
        raise Failure("bad_request", "header line too long" if too_long else "missing header line")
    try:
        header = stt.decode_header(line)
    except ValueError as err:
        raise Failure("bad_request", str(err)) from None
    with tempfile.TemporaryDirectory(prefix="sba-stt-") as d:
        raw, wav = Path(d) / "audio", Path(d) / "audio.wav"
        if _copy_limited(inp, raw, MAX_AUDIO_BYTES) == 0:
            raise Failure("bad_request", "no audio")
        _to_wav(raw, wav, header.max_seconds)
        seconds = _seconds(wav)
        if seconds > header.max_seconds:
            # No length in the detail: ffmpeg stopped at the cap, the real one is unknown.
            raise Failure("too_long", f"audio is over the {header.max_seconds / 60:.0f}-min cap")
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
    # ASCII: a lone surrogate (from an undecodable path or message) can't fail the encode.
    out.write((json.dumps(reply) + "\n").encode())
    out.flush()


# Detection looks at the first 30 s of speech within this much audio (decoded whole, so
# bounded): a video that opens with a minute of music is detected from its talking.
DETECT_WINDOW_SECONDS = 600
WHISPER_WINDOW_SECONDS = 30
SAMPLE_RATE = 16000
CPU = ["CPUExecutionProvider"]


@dataclass(frozen=True)
class ServerConfig:
    parakeet_dir: Path
    vad_dir: Path
    whisper_dir: Path

    @classmethod
    def from_env(cls) -> ServerConfig:
        env = os.environ
        return cls(Path(env["SB_STT_PARAKEET_DIR"]), Path(env["SB_STT_VAD_DIR"]), Path(env["SB_STT_WHISPER_DIR"]))


class RealEngines:
    """Models load on first use. A request with a Parakeet-language hint never touches the
    card; one without a hint (every voice note) loads Whisper turbo to detect the language.
    That costs a few seconds per voice note, and is kept on purpose: small Whisper models
    confuse Haitian Creole with French. Task 13 measures it."""

    def __init__(self, cfg: ServerConfig):
        self.cfg = cfg
        self._whisper = None
        self._device = ""

    def _load_whisper(self, device: str) -> None:
        from faster_whisper import WhisperModel

        # int8 weights, fp32 compute: Pascal runs fp16 at 1/64 speed.
        compute = "int8_float32" if device == "cuda" else "int8"
        self._whisper = WhisperModel(str(self.cfg.whisper_dir), device=device, compute_type=compute)
        self._device = device

    def _with_whisper(self, fn):
        if self._whisper is None:
            try:
                self._load_whisper("cuda")
            except (RuntimeError, ValueError, OSError) as err:
                print(f"sba-stt: CUDA unavailable ({err}); Whisper on the CPU", file=sys.stderr)
                self._load_whisper("cpu")
        try:
            return fn(self._whisper)
        except RuntimeError as err:
            if self._device != "cuda":
                raise
            print(f"sba-stt: CUDA failed ({err}); retrying on the CPU", file=sys.stderr)
            self._load_whisper("cpu")
            return fn(self._whisper)

    def detect_language(self, wav: Path) -> str:
        from faster_whisper import decode_audio
        from faster_whisper.vad import get_speech_timestamps

        started = time.monotonic()
        full = decode_audio(str(wav), sampling_rate=SAMPLE_RATE)
        audio = full[: DETECT_WINDOW_SECONDS * SAMPLE_RATE]
        speech = bool(get_speech_timestamps(audio))
        if not speech and len(audio) == len(full):
            # The window was all of it (a voice note, a music clip): refuse before loading
            # Whisper, and before Parakeet makes text out of music. A longer file may still
            # have speech after the window, so it goes on as before.
            raise Failure("unusable", "no speech in the audio")

        def detect(model):
            if speech:
                return model.detect_language(audio=audio, vad_filter=True)
            # With no speech at all, faster-whisper's VAD path detects on an empty clip (a
            # guess from padding, no error): use the opening instead, as before VAD.
            return model.detect_language(audio=audio[: WHISPER_WINDOW_SECONDS * SAMPLE_RATE])

        language, _prob, _all = self._with_whisper(detect)
        # The journal line Task 13 times voice notes by (model load included).
        print(f"sba-stt: detected {language} in {time.monotonic() - started:.1f} s on {self._device}", file=sys.stderr)
        return language

    def whisper(self, wav: Path, language: str | None) -> tuple[list[Cue], str, str]:
        def run(model):
            # Whisper's defaults stay: previous text as context, full temperature
            # fallback; prompt_reset_on_temperature drops the context where it loops.
            segments, info = model.transcribe(str(wav), language=language, vad_filter=True)
            # Consumed here, inside _with_whisper: CUDA errors surface while decoding.
            return [Cue(s.start, s.text.strip()) for s in segments if s.text.strip()], info.language

        cues, got = self._with_whisper(run)
        return cues, got, self._device

    def parakeet(self, wav: Path) -> list[Cue]:
        import onnx_asr

        model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", self.cfg.parakeet_dir, quantization="int8", providers=CPU)
        vad = onnx_asr.load_vad("silero", self.cfg.vad_dir, providers=CPU)
        return [Cue(s.start, s.text.strip()) for s in model.with_vad(vad).recognize(str(wav)) if s.text.strip()]


def main() -> None:
    """sba-stt-serve: the connection is stdin/stdout (StandardInput=socket)."""
    cfg = ServerConfig.from_env()
    # The reply gets a private copy of the socket; fd 1 becomes stderr, so anything native
    # code (CUDA, cuDNN) prints to stdout lands in the journal instead of the reply.
    with os.fdopen(os.dup(1), "wb") as reply:
        os.dup2(2, 1)
        serve(sys.stdin.buffer, reply, lambda: RealEngines(cfg))
