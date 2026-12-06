"""extract-video URL -> {title, text, meta}.

Captions via yt-dlp (manual preferred, automatic otherwise), rolling lines
de-duplicated, chapters from the info JSON. Videos without English captions
are transcribed locally with faster-whisper, up to KA_WHISPER_MAX_SECONDS.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .captions import Chapter, Cue, captions_to_text, parse_srt
from .common import ToolError, config, run_cli

YTDLP_TIMEOUT = 600
SUB_LANGS = ["en", "en-orig"]  # in order of preference


def _ytdlp(*args: str) -> None:
    try:
        subprocess.run(
            ["yt-dlp", "--no-playlist", "--no-progress", *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=YTDLP_TIMEOUT,
        )
    except subprocess.CalledProcessError as err:
        tail = (err.stderr or "").strip().splitlines()[-3:]
        raise ToolError("yt-dlp failed: " + " | ".join(tail)) from err
    except subprocess.TimeoutExpired as err:
        raise ToolError("yt-dlp timed out") from err


def _transcribe(url: str, tmp: Path, max_seconds: int, model_name: str) -> list[Cue]:
    _ytdlp("-f", "bestaudio/best", "-o", str(tmp / "audio.%(ext)s"), url)
    audio = next(tmp.glob("audio.*"), None)
    if audio is None:
        raise ToolError("could not download audio for transcription")
    from faster_whisper import WhisperModel  # heavy; only when needed

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, info = model.transcribe(str(audio), vad_filter=True)
    if info.duration > max_seconds:
        raise ToolError(
            f"no captions, and {info.duration / 60:.0f} min is over the "
            f"{max_seconds / 60:.0f}-min local transcription cap"
        )
    return [Cue(s.start, s.text.strip()) for s in segments if s.text.strip()]


def extract_video(url: str) -> dict[str, Any]:
    cfg = config()
    with tempfile.TemporaryDirectory(prefix="ka-video-") as d:
        tmp = Path(d)
        _ytdlp(
            "--write-subs", "--write-auto-subs", "--sub-langs", ",".join(SUB_LANGS),
            "--skip-download", "--convert-subs", "srt", "--write-info-json",
            "-o", str(tmp / "%(id)s.%(ext)s"), url,
        )  # fmt: skip
        info_file = next(tmp.glob("*.info.json"), None)
        if info_file is None:
            raise ToolError("yt-dlp returned no metadata")
        info = json.loads(info_file.read_text())

        srt = next(
            (f for lang in SUB_LANGS for f in tmp.glob(f"*.{lang}.srt")), None
        )
        duration = info.get("duration") or 0
        if srt is not None:
            cues = parse_srt(srt.read_text(errors="replace"))
            manual = any(lang in (info.get("subtitles") or {}) for lang in SUB_LANGS)
            captions = "manual" if manual else "automatic"
        else:
            if duration and duration > cfg.whisper_max_seconds:
                raise ToolError(
                    f"no English captions, and {duration / 60:.0f} min is over the "
                    f"{cfg.whisper_max_seconds / 60:.0f}-min local transcription cap"
                )
            cues = _transcribe(url, tmp, cfg.whisper_max_seconds, cfg.whisper_model)
            captions = f"whisper-{cfg.whisper_model}"

    chapters = [
        Chapter(float(c.get("start_time") or 0), c.get("title") or "")
        for c in info.get("chapters") or []
    ]
    text = captions_to_text(cues, chapters)
    if not text.strip():
        raise ToolError("video has no speech to transcribe")
    return {
        "title": info.get("title") or url,
        "text": text,
        "meta": {
            "type": "video",
            "source_url": info.get("webpage_url") or url,
            "requested_url": url,
            "video_id": info.get("id"),
            "channel": info.get("channel") or info.get("uploader"),
            "published": info.get("upload_date"),
            "duration_seconds": duration or None,
            "chapters": [{"start": c.start, "title": c.title} for c in chapters],
            "captions": captions,
            "extractor": "yt-dlp",
            "chars": len(text),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    args = parser.parse_args()
    run_cli(lambda: extract_video(args.url))
