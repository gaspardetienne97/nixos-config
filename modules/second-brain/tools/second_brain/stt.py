"""The transcription service's shared parts: the wire protocol, which engine a
language goes to, and the check that refuses garbage transcripts.

Wire protocol (one request per connection): the client sends one JSON header
line, then the audio bytes, then shuts down its write side. The server answers
with one JSON line and closes:
  {"ok": true, "engine", "device", "language", "seconds", "cues": [[start, text], ...]}
  {"ok": false, "error": "bad_request" | "bad_audio" | "too_long" | "unusable" | "internal",
   "detail": "..."}
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from .captions import Cue

PROTOCOL = 1
MAX_HEADER_BYTES = 4096
MAX_REPLY_BYTES = 32 * 1024 * 1024

# NVIDIA Parakeet TDT 0.6B v3 (model card): everything else goes to Whisper.
PARAKEET_LANGS = frozenset(
    "bg hr cs da nl en et fi fr de el hu it lv lt mt pl pt ro sk sl es sv ru uk".split()
)

# Deliberately low: a guitar lesson that is mostly playing is still worth a note.
# This only catches near-silence passed off as a transcript. (Task 1 Step 0 calibrates.)
MIN_WORDS_PER_MINUTE = 5
# Below this share of distinct word triples, the text is a loop (test 3's Creole video).
# Counting ("one and two and ...") repeats too, so stay well under normal speech (~0.5+).
MIN_DISTINCT_TRIGRAMS = 0.2


@dataclass(frozen=True)
class Header:
    language: str | None
    max_seconds: int


def base_language(code: str | None) -> str | None:
    """'en-US' -> 'en'. Anything that is not a 2-3 letter code -> None."""
    if not code:
        return None
    head = code.replace("_", "-").split("-")[0].strip().lower()
    return head if 2 <= len(head) <= 3 and head.isalpha() and head.isascii() else None


def encode_header(language: str | None, max_seconds: int) -> bytes:
    obj = {"v": PROTOCOL, "language": base_language(language), "max_seconds": max_seconds}
    return (json.dumps(obj) + "\n").encode()


def decode_header(line: bytes) -> Header:
    """Raises ValueError for anything but a well-formed protocol-1 header."""
    try:
        obj = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"unreadable header: {err}") from None
    if not isinstance(obj, dict) or obj.get("v") != PROTOCOL:
        raise ValueError("unsupported protocol")
    language = obj.get("language")
    if language is not None and not isinstance(language, str):
        raise ValueError("language must be a string or null")
    max_seconds = obj.get("max_seconds")
    if not isinstance(max_seconds, int) or isinstance(max_seconds, bool) or max_seconds <= 0:
        raise ValueError("max_seconds must be a positive integer")
    return Header(base_language(language), max_seconds)


def unusable(cues: list[Cue], seconds: float) -> str | None:
    """Why a transcript is not worth saving, or None if it is."""
    words = [w for c in cues for w in c.text.split()]
    if not words:
        return "no speech"
    if seconds >= 60 and len(words) < seconds / 60 * MIN_WORDS_PER_MINUTE:
        return f"{len(words)} words in {seconds / 60:.0f} min"
    trigrams = list(zip(words, words[1:], words[2:]))
    if len(trigrams) >= 50 and len(set(trigrams)) / len(trigrams) < MIN_DISTINCT_TRIGRAMS:
        return "mostly repeated text"
    return None
