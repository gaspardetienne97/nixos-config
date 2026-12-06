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


def captions_to_text(cues: list[Cue], chapters: list[Chapter] | None = None) -> str:
    """Readable transcript: de-duplicated words, chapter headings inlined."""
    pending = sorted(chapters or [], key=lambda c: c.start)
    parts: list[str] = []
    line: list[str] = []
    for start, words in merge_rolling(cues):
        while pending and start >= pending[0].start:
            if line:
                parts.append(" ".join(line))
                line = []
            parts.append(f"## {pending.pop(0).title}")
        line.extend(words)
    if line:
        parts.append(" ".join(line))
    return "\n\n".join(parts)
