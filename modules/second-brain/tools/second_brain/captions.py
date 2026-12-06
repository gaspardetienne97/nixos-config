"""SRT parsing and de-duplication of rolling captions.

YouTube's automatic captions "roll": each cue repeats the tail of the
previous one before adding new words, so naive concatenation says every
phrase two or three times. We merge cue by cue, dropping the longest prefix
of the new cue that repeats the end of what we already have.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->")
_TAG = re.compile(r"<[^>]*>")
# How far back to look for an overlap. Rolling cues repeat one or two lines,
# i.e. well under this; the bound keeps merging linear on long videos.
_MAX_OVERLAP = 64


@dataclass(frozen=True)
class Cue:
    start: float
    text: str


@dataclass(frozen=True)
class Chapter:
    start: float
    title: str


def parse_srt(srt: str) -> list[Cue]:
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", srt.replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _TIME.match(line.strip())
            if m:
                h, mi, s, ms = (int(g) for g in m.groups())
                text = " ".join(_TAG.sub("", t).strip() for t in lines[i + 1 :])
                text = html.unescape(" ".join(text.split()))
                if text:
                    cues.append(Cue(h * 3600 + mi * 60 + s + ms / 1000, text))
                break
    return cues


def _norm(word: str) -> str:
    return word.casefold().strip(".,!?;:\"'")


def merge_rolling(cues: list[Cue]) -> list[tuple[float, list[str]]]:
    """Per cue, only the words it adds beyond what the previous cues said."""
    said: list[str] = []
    out: list[tuple[float, list[str]]] = []
    for cue in cues:
        words = cue.text.split()
        norm = [_norm(w) for w in words]
        tail = [_norm(w) for w in said[-_MAX_OVERLAP:]]
        overlap = 0
        for k in range(min(len(words), len(tail)), 0, -1):
            if tail[-k:] == norm[:k]:
                overlap = k
                break
        new = words[overlap:]
        if new:
            said.extend(new)
            out.append((cue.start, new))
    return out


def _stamp(seconds: float) -> str:
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"[{h}:{m:02d}:{s:02d}]" if h else f"[{m:02d}:{s:02d}]"


def named_chapters(chapters: list[Chapter]) -> list[Chapter]:
    """In order, titles on one line, untitled ones called "Chapter N"."""
    return [
        Chapter(c.start, " ".join(c.title.split()) or f"Chapter {i}")
        for i, c in enumerate(sorted(chapters, key=lambda c: c.start), 1)
    ]


def captions_to_text(cues: list[Cue], chapters: list[Chapter] | None = None, *, rolling: bool) -> str:
    """Readable transcript: chapter headings inlined, and a paragraph per
    minute, each prefixed with its [mm:ss] so notes can cite the moment.

    `rolling` is for yt-dlp's auto-caption SRT only: other sources (the
    transcript API, Whisper) don't repeat themselves, and de-duplicating them
    would drop genuinely repeated words ("so so", "I ... I").
    """
    pending = named_chapters(chapters or [])
    pieces = merge_rolling(cues) if rolling else [(c.start, c.text.split()) for c in cues if c.text.split()]
    parts: list[str] = []
    line: list[str] = []
    next_break: float | None = None  # start a new paragraph at the first cue at or after this

    def flush() -> None:
        if line:
            parts.append(" ".join(line))
            line.clear()

    for start, words in pieces:
        new_paragraph = next_break is None or start >= next_break
        while pending and start >= pending[0].start:
            flush()
            parts.append(f"## {pending.pop(0).title}")
            new_paragraph = True
        if new_paragraph:
            flush()
            line.append(_stamp(start))
            next_break = (start // 60 + 1) * 60
        line.extend(words)
    flush()
    return "\n\n".join(parts)
