"""YouTube: youtube-transcript-api first (one request), yt-dlp for metadata
and one fallback caption track, local Whisper only when there are no
captions. Throttling (429, IP block, bot check) exits 3 so the agent can
schedule a retry instead of failing.

yt-dlp only ever sees the canonical watch URL rebuilt from the video ID,
after `--`: no playlist expansion, and nothing the user typed can become
an option.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    AgeRestricted,
    CouldNotRetrieveTranscript,
    IpBlocked,
    PoTokenRequired,
    RequestBlocked,
    TranscriptsDisabled,  # noqa: F401  (tests raise it)
    VideoUnavailable,
    VideoUnplayable,
    YouTubeRequestFailed,
)

from .captions import Chapter, Cue, captions_to_text, parse_srt
from .common import INVALID, RATE_LIMITED, Config, ToolError

LANGS = ["en", "en-US", "en-GB", "en-orig"]
YTDLP_TIMEOUT = 600
# The lookahead rejects 12+ character "IDs" instead of silently truncating them.
_ID = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
_BLOCKED = ("http error 429", "too many requests", "sign in to confirm", "not a bot", "rate-limit", "rate limit")


def video_id(url: str) -> str:
    m = _ID.search(url)
    if not m:
        raise ToolError(f"not a YouTube video URL: {url}", code=INVALID)
    return m.group(1)


def watch_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


def _rate_limited(detail: str) -> ToolError:
    return ToolError(f"YouTube is throttling this server ({detail}); retry later", code=RATE_LIMITED)


def _throttled(text: str) -> bool:
    text = text.lower()
    return any(marker in text for marker in _BLOCKED)


def run_ytdlp(*args: str) -> str:
    try:
        return subprocess.run(
            ["yt-dlp", "--no-playlist", "--no-progress", *args],
            capture_output=True,
            text=True,
            timeout=YTDLP_TIMEOUT,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as err:
        stderr = err.stderr or ""
        if _throttled(stderr):
            raise _rate_limited("yt-dlp") from err
        raise ToolError("yt-dlp failed: " + " | ".join(stderr.strip().splitlines()[-3:])) from err
    except subprocess.TimeoutExpired as err:
        raise ToolError("yt-dlp timed out") from err


def api_transcript(vid: str) -> list[Cue] | None:
    """The transcript in one request; None when the API has none (yt-dlp may)."""
    try:
        got = YouTubeTranscriptApi().fetch(vid, languages=LANGS)
    except (IpBlocked, RequestBlocked, PoTokenRequired) as err:
        raise _rate_limited(type(err).__name__) from err
    except YouTubeRequestFailed as err:
        if "429" in err.reason or _throttled(err.reason):
            raise _rate_limited("YouTubeRequestFailed") from err
        return None
    except VideoUnavailable as err:
        raise ToolError(f"video {vid} is unavailable (removed, private or never existed)") from err
    except AgeRestricted as err:
        raise ToolError(f"video {vid} is age-restricted; it cannot be fetched without signing in") from err
    except VideoUnplayable as err:
        raise ToolError(f"video {vid} is unplayable: {err.reason or 'no reason given'}") from err
    except CouldNotRetrieveTranscript:
        return None
    except requests.RequestException:  # the library lets network errors through unwrapped
        return None
    return [Cue(s.start, s.text.strip()) for s in got.snippets if s.text.strip()]


def _pick_lang(info: dict[str, Any]) -> str | None:
    for key in ("subtitles", "automatic_captions"):
        tracks = info.get(key) or {}
        for lang in LANGS:
            if lang in tracks:
                return lang
    return None


def _ytdlp_captions(url: str, info: dict[str, Any], tmp: Path) -> list[Cue] | None:
    lang = _pick_lang(info)
    if lang is None:
        return None
    run_ytdlp(
        "--skip-download", "--write-subs", "--write-auto-subs",
        "--sub-langs", lang, "--sub-format", "srt/best", "--convert-subs", "srt",
        "--sleep-subtitles", "5", "-o", str(tmp / "subs.%(ext)s"), "--", url,
    )  # fmt: skip
    srt = next(tmp.glob("subs*.srt"), None)
    return parse_srt(srt.read_text(errors="replace")) if srt else None


def _whisper(url: str, tmp: Path, cfg: Config, duration: float) -> list[Cue]:
    if duration and duration > cfg.whisper_max_seconds:
        raise ToolError(
            f"no captions, and {duration / 60:.0f} min is over the "
            f"{cfg.whisper_max_seconds / 60:.0f}-min transcription cap"
        )
    run_ytdlp("-f", "bestaudio/best", "-o", str(tmp / "audio.%(ext)s"), "--", url)
    audio = next(tmp.glob("audio.*"), None)
    if audio is None:
        raise ToolError("could not download audio for transcription")
    from faster_whisper import WhisperModel  # heavy; only when needed

    model = WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio), vad_filter=True)
    return [Cue(s.start, s.text.strip()) for s in segments if s.text.strip()]


def extract_video(url: str, cfg: Config) -> dict[str, Any]:
    vid = video_id(url)
    url = watch_url(vid)  # never hand yt-dlp the raw user string
    # The API first: an unwatchable video fails here without spending a yt-dlp call.
    cues, captions = api_transcript(vid), "youtube-transcript-api"
    info = json.loads(run_ytdlp("--dump-single-json", "--skip-download", "--", url))
    with tempfile.TemporaryDirectory(prefix="sb-video-") as d:
        tmp = Path(d)
        if not cues:
            cues, captions = _ytdlp_captions(url, info, tmp), "yt-dlp"
        if not cues:
            cues = _whisper(url, tmp, cfg, info.get("duration") or 0)
            captions = f"whisper-{cfg.whisper_model}"
    chapters = [
        Chapter(float(c.get("start_time") or 0), c.get("title") or "") for c in info.get("chapters") or []
    ]
    text = captions_to_text(cues, chapters)
    if not text.strip():
        raise ToolError("video has no speech to transcribe")
    return {
        "title": info.get("title") or url,
        "text": text,
        "meta": {
            "type": "video",
            "source_url": url,
            "channel": info.get("channel") or info.get("uploader"),
            "published": info.get("upload_date"),
            "duration_seconds": info.get("duration"),
            "chapters": [{"start": c.start, "title": c.title} for c in chapters],
            "captions": captions,
        },
    }
