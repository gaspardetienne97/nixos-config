"""YouTube: youtube-transcript-api first (one request), yt-dlp for metadata
and one fallback caption track, local Whisper only when there are no
captions. Throttling (429, IP block, bot check) exits 3 so the agent can
schedule a retry instead of failing.

yt-dlp only ever sees the canonical watch URL rebuilt from the video ID,
after `--`, with config files and plugins ignored: no playlist expansion,
and nothing the user typed (or left lying around) can become an option.

Captions are taken in the video's own language when there are no English
ones: YouTube's machine-translated English is worse than the original.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    AgeRestricted,
    CouldNotRetrieveTranscript,
    IpBlocked,  # noqa: F401  (tests raise it; a subclass of RequestBlocked)
    NoTranscriptFound,
    PoTokenRequired,
    RequestBlocked,
    TranscriptsDisabled,  # noqa: F401  (tests raise it)
    VideoUnavailable,
    VideoUnplayable,
    YouTubeRequestFailed,
)

from .captions import Chapter, Cue, captions_to_text, named_chapters, parse_srt
from .common import INVALID, RATE_LIMITED, Config, ToolError

LANGS = ["en", "en-US", "en-GB"]
YTDLP_TIMEOUT = 600
LIVE_STATUSES = {"is_live", "is_upcoming", "post_live"}
# The lookahead rejects 12+ character "IDs" instead of silently truncating them.
_ID = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
# Lowercase. Not "sign in to confirm": that is also yt-dlp's age gate
# ("Sign in to confirm your age"); the bot check says "...you're not a bot".
_BLOCKED = ("http error 429", "too many requests", "not a bot", "rate-limit", "rate limit")
# A caption track code yt-dlp's --sub-langs takes literally (it is a regex
# there, and "all" is a keyword).
_LANG = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*")

Transcript = tuple[list[Cue], str | None]  # cues, language code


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
    """yt-dlp's stdout. Runs in its own session so a timeout kills ffmpeg too."""
    cmd = ["yt-dlp", "--ignore-config", "--no-plugin-dirs", "--no-playlist", "--no-progress", *args]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=YTDLP_TIMEOUT)
        except subprocess.TimeoutExpired as err:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            raise ToolError("yt-dlp timed out") from err
    if proc.returncode != 0:
        stderr = stderr or ""
        if _throttled(stderr):
            raise _rate_limited("yt-dlp")
        raise ToolError("yt-dlp failed: " + " | ".join(stderr.strip().splitlines()[-3:]))
    return stdout


def _spoken_language_track(listing: Any) -> Any | None:
    """Without English: a manual track in the spoken language (the generated
    track's), then the generated one, then any manual track. Never a
    machine translation (the listing has none)."""
    tracks = list(listing)
    generated = [t for t in tracks if t.is_generated]
    manual = [t for t in tracks if not t.is_generated]
    spoken = _primary(generated[0].language_code) if generated else None
    same = [t for t in manual if _primary(t.language_code) == spoken]
    return next(iter(same + generated + manual), None)


def api_transcript(vid: str) -> Transcript | None:
    """English if there is any, else the original language; None when the API
    has nothing (yt-dlp may still).

    One list() then one transcript fetch: the same requests fetch() makes,
    without a second listing when there is no English.
    """
    try:
        listing = YouTubeTranscriptApi().list(vid)
        try:
            chosen = listing.find_transcript(LANGS)
        except NoTranscriptFound:
            chosen = _spoken_language_track(listing)
            if chosen is None:
                return None
        got = chosen.fetch()
    except RequestBlocked as err:  # IpBlocked too
        raise _rate_limited(type(err).__name__) from err
    except YouTubeRequestFailed as err:
        if err.reason.startswith("429") or _throttled(err.reason):
            raise _rate_limited("YouTubeRequestFailed") from err
        return None
    except VideoUnavailable as err:
        raise ToolError(f"video {vid} is unavailable (removed, private or never existed)") from err
    except AgeRestricted as err:
        raise ToolError(f"video {vid} is age-restricted; it cannot be fetched without signing in") from err
    except VideoUnplayable as err:
        reason = " ".join([err.reason or "", *err.sub_reasons]).strip()
        if _throttled(reason):  # a reworded bot check lands here
            raise _rate_limited("VideoUnplayable") from err
        raise ToolError(f"video {vid} is unplayable: {reason or 'no reason given'}") from err
    except PoTokenRequired:  # yt-dlp knows how to get one
        return None
    except CouldNotRetrieveTranscript:
        return None
    except requests.RequestException:  # the library lets network errors through unwrapped
        return None
    cues = [Cue(s.start, s.text.strip()) for s in got.snippets if s.text.strip()]
    return (cues, chosen.language_code) if cues else None


def _primary(code: str) -> str:
    """"fr" for fr, fr-CA and fr-orig."""
    return code.split("-", 1)[0].lower()


def _pick_lang(info: dict[str, Any]) -> str | None:
    """Manual English; else a manual track in the spoken language (the one
    the `-orig` auto track is in), the original auto captions, any manual
    track; else auto English."""
    manual = [k for k in info.get("subtitles") or {} if _LANG.fullmatch(k) and k != "all"]
    auto = [k for k in info.get("automatic_captions") or {} if _LANG.fullmatch(k) and k != "all"]
    for lang in LANGS:
        if lang in manual:
            return lang
    orig = next((k for k in auto if k.endswith("-orig")), None)
    if orig:
        return next((k for k in manual if _primary(k) == _primary(orig)), orig)
    if manual:
        return manual[0]
    for lang in LANGS:
        if lang in auto:
            return lang
    return None


def _ytdlp_captions(url: str, info: dict[str, Any], tmp: Path) -> Transcript | None:
    lang = _pick_lang(info)
    if lang is None:
        return None
    run_ytdlp(
        "--skip-download", "--write-subs", "--write-auto-subs",
        "--sub-langs", lang, "--sub-format", "srt/best", "--convert-subs", "srt",
        "--sleep-subtitles", "5", "-o", str(tmp / "subs.%(ext)s"), "--", url,
    )  # fmt: skip
    srt = next(tmp.glob("subs*.srt"), None)
    cues = parse_srt(srt.read_text(errors="replace")) if srt else []
    return (cues, lang.removesuffix("-orig")) if cues else None


def _whisper(url: str, tmp: Path, cfg: Config, info: dict[str, Any]) -> Transcript:
    # Every refusal comes before the download: a live stream's audio never ends.
    if info.get("is_live") or info.get("live_status") in LIVE_STATUSES:
        raise ToolError("live stream has no captions yet; send it again after it ends")
    duration = info.get("duration")
    if not duration:
        raise ToolError("video length unknown; cannot bound transcription")
    if duration > cfg.whisper_max_seconds:
        raise ToolError(
            f"no captions, and {duration / 60:.0f} min is over the "
            f"{cfg.whisper_max_seconds / 60:.0f}-min transcription cap"
        )
    run_ytdlp("-f", "bestaudio/best", "-o", str(tmp / "audio.%(ext)s"), "--", url)
    audio = next(tmp.glob("audio.*"), None)
    if audio is None:
        raise ToolError("could not download audio for transcription")
    from faster_whisper import WhisperModel  # heavy; only when needed

    model = WhisperModel(
        cfg.whisper_model,
        device="cpu",
        compute_type="int8",
        download_root=str(cfg.state_dir / "whisper-models"),
    )
    segments, detected = model.transcribe(str(audio), vad_filter=True)
    cues = [Cue(s.start, s.text.strip()) for s in segments if s.text.strip()]
    return cues, getattr(detected, "language", None)


def _metadata(url: str) -> dict[str, Any]:
    out = run_ytdlp("--dump-single-json", "--skip-download", "--", url)
    try:
        info = json.loads(out)
    except ValueError:
        info = None
    if not isinstance(info, dict):
        raise ToolError("yt-dlp returned no metadata")
    return info


def extract_video(url: str, cfg: Config) -> dict[str, Any]:
    vid = video_id(url)
    url = watch_url(vid)  # never hand yt-dlp the raw user string
    # The API first: an unwatchable video fails here without spending a yt-dlp call.
    got, captions, rolling = api_transcript(vid), "youtube-transcript-api", False
    info = _metadata(url)
    with tempfile.TemporaryDirectory(prefix="sb-video-") as d:
        tmp = Path(d)
        if not got:
            got, captions, rolling = _ytdlp_captions(url, info, tmp), "yt-dlp", True
        if not got:
            got, captions, rolling = _whisper(url, tmp, cfg, info), f"whisper-{cfg.whisper_model}", False
    cues, language = got
    # Named once, so meta.chapters and the text's headings agree.
    chapters = named_chapters(
        [Chapter(float(c.get("start_time") or 0), c.get("title") or "") for c in info.get("chapters") or []]
    )
    text = captions_to_text(cues, chapters, rolling=rolling)
    if not text.strip():
        raise ToolError("video has no speech to transcribe")
    return {
        "title": info.get("title") or url,
        "text": text,
        "meta": {
            "type": "video",
            "source_url": url,
            "video_id": vid,  # for timestamp links: https://youtu.be/<video_id>?t=<seconds>
            "channel": info.get("channel") or info.get("uploader"),
            "published": info.get("upload_date"),
            "duration_seconds": info.get("duration"),
            "chapters": [{"start": c.start, "title": c.title} for c in chapters],
            "captions": captions,
            "caption_language": language,
        },
    }
