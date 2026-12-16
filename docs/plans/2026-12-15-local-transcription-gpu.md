# Local transcription on the P2000 Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Transcribe videos and voice notes locally with Parakeet (CPU) and Whisper large-v3-turbo (P2000)
behind a sandboxed socket-activated service, put Ollama on the card, and turn Hermes' skill self-edits into
reviewable proposals.

**Architecture:** A new `sb-stt-serve` runs once per connection on `/run/second-brain/stt.sock`
(systemd `Accept=yes`), with no network and only the NVIDIA device nodes. `youtube.py` and a new
`sb-transcribe` (Hermes' voice-note command) are its clients. The server's Python closure comes from a
pinned nixpkgs with `ctranslate2` built for CUDA 12.9 and sm_61. A Hermes `pre_tool_call` shell hook on
`skill_manage` records write calls to a JSONL file and blocks them.

**Tech Stack:** Python 3.14, onnx-asr 0.12 (Parakeet TDT 0.6B v3 int8, Silero VAD), faster-whisper 1.2.1
on ctranslate2 4.8.5 (CUDA 12.9), NixOS (legacy_580 NVIDIA driver, `ollama-vulkan`), Hermes shell hooks and
no-agent cron, pytest.

**Design:** `docs/plans/2026-12-15-local-transcription-gpu-design.md` (commit 4b34aef).

**Design alignment:** the design was updated after review to match this plan: the pinned nixpkgs is a
`builtins.fetchTarball` in `modules/second-brain/stt.nix` (not a flake input), the commands are `sb-*`,
Parakeet stays CPU-only in this change, and the garbage check's thresholds are calibrated (Task 1 Step 0).

**Standing rules (from the owner):**

- Never switch, restart or reboot without the owner's explicit yes. Deploys are a root script the owner runs.
- Commit only specific paths; never `git add -A` / `git commit -a`. Never commit `secrets/secrets.yaml`.
- Ask before deleting vault content.

---

### Task 0: Preconditions

**Step 1: Branch and working tree.** The checkout is on `website-cms-updater` with the owner's
uncommitted work. Second-brain commits go to `second-brain-v2` through a temporary index; deploys build
from the working tree (a dirty flake), so new files must be `git add`ed or the build won't see them.

```bash
cd /home/gaspard/nixos-config
git log --oneline -3 second-brain-v2   # expect 4b34aef (design) on top
git diff --stat second-brain-v2 -- modules/second-brain modules/system/ollama.nix modules/knowledge-agent/ollama-models.nix
```

Expected: no differences under those paths (only `systems/homelab/configuration.nix` differs among the
files this plan touches).

**Step 2: Commit helper.** Create `$S/sb-commit.sh` (`S=/tmp/claude-1000/-home-gaspard-nixos-config/911e34ad-8aa9-4d71-8868-ad915db0e4a4/scratchpad`):

```bash
#!/usr/bin/env bash
# Usage: sb-commit.sh "message" path[=source] ...
# Commits each path's content (from the working tree, or from `source`) on top of
# second-brain-v2, without touching HEAD, the index or the working tree.
set -euo pipefail
cd /home/gaspard/nixos-config
msg=$1; shift
export GIT_INDEX_FILE=$(mktemp -u "${TMPDIR:-/tmp}/sb-idx.XXXXXX")
trap 'rm -f "$GIT_INDEX_FILE"' EXIT
git read-tree second-brain-v2
for spec in "$@"; do
  path=${spec%%=*}; src=${spec#*=}
  [ "$spec" = "$path" ] && src=$path
  if [ -e "$src" ]; then
    mode=100644; [ -x "$src" ] && mode=100755
    git update-index --add --cacheinfo "$mode,$(git hash-object -w "$src"),$path"
  else
    git update-index --force-remove "$path"
  fi
done
tree=$(git write-tree)
commit=$(printf '%s\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n' "$msg" | git commit-tree "$tree" -p second-brain-v2)
git update-ref refs/heads/second-brain-v2 "$commit" "$(git rev-parse second-brain-v2^{commit})"
git log --oneline -1 "$commit"
```

For `systems/homelab/configuration.nix` (it carries the owner's uncommitted changes), never commit the
working-tree file: `git show second-brain-v2:systems/homelab/configuration.nix > $S/cfg-branch.nix`, make
the same edit there, and pass `systems/homelab/configuration.nix=$S/cfg-branch.nix`.

**Step 3: Test environment.** From the tools directory:

```bash
cd /home/gaspard/nixos-config/modules/second-brain/tools
D=$(cat $S/pyenv)   # a python with the tools' dependencies; rebuild it if the file is gone
PATH=$PATH:$(nix build --no-link --print-out-paths nixpkgs#git)/bin $D/bin/python -m pytest -q
```

Expected: `381 passed` (plus deselected network tests). Afterwards remove `__pycache__` and
`.pytest_cache` under `tools/`. Every later "run the tests" step means this command, optionally with a
test file or `-k` filter.

If `$S/pyenv` is missing:
`nix build --no-link --print-out-paths --impure --expr 'with import (builtins.getFlake "path:/home/gaspard/nixos-config").inputs.nixpkgs {}; python3.withPackages (p: with p; [ requests trafilatura readability-lxml lxml-html-clean pymupdf pyyaml youtube-transcript-api pytest ])' > $S/pyenv`
(faster-whisper is no longer a dependency of the tools after Task 6).

---

### Task 1: Shared protocol, language routing and the garbage check

**Files:**
- Create: `modules/second-brain/tools/second_brain/stt.py`
- Test: `modules/second-brain/tools/tests/test_stt.py`

**Step 0: Calibrate the garbage check on real transcripts.** The raw extractions in
`/var/lib/hermes/second-brain/raw/` (good ones such as the Wharton video, and test 3's garbled Creole
one, `9b9824720103.md`) are only readable by `hermes`. Write `$S/calibrate.py` (no dependencies):

```python
import pathlib, re, sys

for p in sorted(pathlib.Path(sys.argv[1]).glob("*.md")):
    text = p.read_text(errors="replace")
    stamps = [int(m) * 60 + int(s) for m, s in re.findall(r"\[(\d+):(\d\d)\]", text)]
    if not stamps:
        continue  # articles and PDFs: no timestamps
    words = re.sub(r"\[\d+:\d\d\]", " ", text).split()
    tri = list(zip(words, words[1:], words[2:]))
    ratio = len(set(tri)) / len(tri) if tri else 0
    minutes = max(stamps) / 60 or 1
    print(f"{p.name}  {minutes:5.1f} min  {len(words) / minutes:6.1f} wpm  distinct trigrams {ratio:.2f}")
```

There is no system `python3`, so first `PY=$(nix build --no-link --print-out-paths nixpkgs#python3)/bin/python3`,
then ask the owner to run the printed command
`sudo -u hermes $PY -I $S/calibrate.py /var/lib/hermes/second-brain/raw | tee $S/calibrate.log`
(read-only; `$S` must be readable by `hermes`, or copy `calibrate.py` to `/tmp` first). Expected: normal videos well above 5 wpm and 0.2; `9b9824720103.md` below at least one.
If not, adjust `MIN_WORDS_PER_MINUTE` / `MIN_DISTINCT_TRIGRAMS` in Step 3 and the tests' numbers, and
note the measured values in the constants' comments.

**Step 1: Write the failing tests**

```python
import json

import pytest

from second_brain import stt
from second_brain.captions import Cue


@pytest.mark.parametrize(
    ("code", "base"),
    [("en", "en"), ("en-US", "en"), ("pt_BR", "pt"), ("FR", "fr"), ("haw", "haw"), (None, None), ("", None), ("x", None), ("e1", None)],
)
def test_base_language(code, base):
    assert stt.base_language(code) == base


def test_parakeet_languages_include_english_and_french_not_creole():
    assert {"en", "fr"} <= stt.PARAKEET_LANGS and "ht" not in stt.PARAKEET_LANGS
    assert len(stt.PARAKEET_LANGS) == 25


def test_header_round_trip():
    raw = stt.encode_header("fr-CA", 2700)
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    assert stt.decode_header(raw) == stt.Header(language="fr", max_seconds=2700)
    assert stt.decode_header(stt.encode_header(None, 60)).language is None


@pytest.mark.parametrize(
    "obj",
    [[], {"v": 2, "language": None, "max_seconds": 1}, {"v": 1, "language": 3, "max_seconds": 1},
     {"v": 1, "language": None, "max_seconds": 0}, {"v": 1, "language": None, "max_seconds": True},
     {"v": 1, "language": None}],
)
def test_bad_headers_are_refused(obj):
    with pytest.raises(ValueError):
        stt.decode_header(json.dumps(obj).encode() + b"\n")


def test_unreadable_header_is_refused():
    with pytest.raises(ValueError):
        stt.decode_header(b"\xff{\n")


def _cues(text: str, every: int = 10) -> list[Cue]:
    words = text.split()
    return [Cue(float(i), " ".join(words[i : i + every])) for i in range(0, len(words), every)]


def test_normal_speech_is_usable():
    text = " ".join(f"word{i} and then something else" for i in range(60))
    assert stt.unusable(_cues(text), seconds=120) is None


def test_no_words_is_unusable():
    assert stt.unusable([], seconds=5) == "no speech"
    assert stt.unusable([Cue(0.0, "   ")], seconds=5) == "no speech"


def test_too_few_words_for_the_length_is_unusable():
    assert stt.unusable(_cues("hello there " * 10), seconds=600) == "20 words in 10 min"


def test_a_mostly_played_lesson_is_usable():
    talk = " ".join(f"now try bar {i} slowly" for i in range(12))  # 60 words in 10 min
    assert stt.unusable(_cues(talk), seconds=600) is None


def test_short_audio_is_not_judged_by_words_per_minute():
    assert stt.unusable(_cues("yes"), seconds=30) is None


def test_mostly_repeated_text_is_unusable():
    assert stt.unusable(_cues("ou pa ka di sa " * 100), seconds=120) == "mostly repeated text"
```

**Step 2: Run the tests to verify they fail**

Run the tests with `tests/test_stt.py`. Expected: FAIL (`cannot import name 'stt'`).

**Step 3: Write `stt.py`**

```python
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
```

**Step 4: Run the tests to verify they pass.** Expected: all of `test_stt.py` PASS.

**Step 5: Commit**

```bash
git add modules/second-brain/tools/second_brain/stt.py modules/second-brain/tools/tests/test_stt.py
$S/sb-commit.sh "feat(second-brain): transcription protocol, language routing and garbage check" \
  modules/second-brain/tools/second_brain/stt.py modules/second-brain/tools/tests/test_stt.py
```

(`git add` only so the dirty-flake build sees the new files; the commit itself goes to `second-brain-v2`.)

---

### Task 2: The server's request handling and routing (fake engines)

**Files:**
- Create: `modules/second-brain/tools/second_brain/stt_server.py`
- Test: `modules/second-brain/tools/tests/test_stt_server.py`

**Step 1: Write the failing tests**

```python
import io
import json
import wave
from pathlib import Path

import pytest

from second_brain import stt, stt_server
from second_brain.captions import Cue

SPEECH = [Cue(float(i), f"sentence number {i} says something new") for i in range(40)]
LOOP = [Cue(float(i), "ou pa ka di sa ou pa ka di sa") for i in range(40)]


class FakeEngines:
    def __init__(self, detected="en", parakeet=SPEECH, whisper=SPEECH, whisper_device="cuda"):
        self.detected, self._parakeet, self._whisper, self.whisper_device = detected, parakeet, whisper, whisper_device
        self.calls = []

    def detect_language(self, wav):
        self.calls.append("detect")
        return self.detected

    def parakeet(self, wav):
        self.calls.append("parakeet")
        return self._parakeet

    def whisper(self, wav, language):
        self.calls.append(("whisper", language))
        return self._whisper, language or self.detected, self.whisper_device


@pytest.fixture
def fake_wav(monkeypatch):
    """Replace ffmpeg: write a silent 16 kHz mono WAV of `seconds` length."""
    state = {"seconds": 90.0, "fail": None}

    def to_wav(src, dst):
        if state["fail"]:
            raise stt_server.Failure("bad_audio", state["fail"])
        assert Path(src).read_bytes() == b"AUDIO"
        with wave.open(str(dst), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\0\0" * int(16000 * state["seconds"]))

    monkeypatch.setattr(stt_server, "_to_wav", to_wav)
    return state


def _serve(engines, language=None, max_seconds=2700, audio=b"AUDIO", header=None):
    inp = io.BytesIO((header if header is not None else stt.encode_header(language, max_seconds)) + audio)
    out = io.BytesIO()
    stt_server.serve(inp, out, lambda: engines)
    raw = out.getvalue()
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    return json.loads(raw)


def test_detected_english_goes_to_parakeet(fake_wav):
    e = FakeEngines(detected="en")
    got = _serve(e)
    assert e.calls == ["detect", "parakeet"]
    assert got["ok"] and got["engine"] == stt_server.PARAKEET and got["device"] == "cpu"
    assert got["language"] == "en" and got["seconds"] == 90.0
    assert got["cues"][0] == [0.0, "sentence number 0 says something new"]


def test_a_hint_skips_detection(fake_wav):
    e = FakeEngines(detected="ht")
    got = _serve(e, language="fr-FR")
    assert e.calls == ["parakeet"] and got["language"] == "fr"


def test_other_languages_go_to_whisper(fake_wav):
    e = FakeEngines(detected="ht")
    got = _serve(e)
    assert e.calls == ["detect", ("whisper", "ht")]
    assert got["engine"] == stt_server.WHISPER and got["device"] == "cuda" and got["language"] == "ht"


def test_whisper_on_cpu_is_reported(fake_wav):
    got = _serve(FakeEngines(detected="ht", whisper_device="cpu"))
    assert got["device"] == "cpu"


def test_a_wrong_hint_is_retried_with_detection(fake_wav):
    e = FakeEngines(detected="ht", parakeet=LOOP)
    got = _serve(e, language="fr")
    assert e.calls == ["parakeet", "detect", ("whisper", "ht")]
    assert got["ok"] and got["language"] == "ht"


def test_garbage_is_refused(fake_wav):
    got = _serve(FakeEngines(detected="ht", whisper=LOOP))
    assert got == {"ok": False, "error": "unusable", "detail": "mostly repeated text"}


def test_garbage_with_a_correct_hint_is_not_retried(fake_wav):
    e = FakeEngines(detected="fr", parakeet=LOOP)
    got = _serve(e, language="fr")
    assert e.calls == ["parakeet", "detect"] and got["error"] == "unusable"


def test_too_long_is_refused_before_transcribing(fake_wav):
    fake_wav["seconds"] = 120.0
    e = FakeEngines()
    got = _serve(e, max_seconds=60)
    assert got["error"] == "too_long" and "2 min is over the 1-min cap" in got["detail"]
    assert e.calls == []


@pytest.mark.parametrize(
    ("header", "audio", "words"),
    [(b"", b"", "missing header"), (b"not json\n", b"AUDIO", "unreadable header"),
     (stt.encode_header(None, 60), b"", "no audio")],
)
def test_bad_requests(fake_wav, header, audio, words):
    got = _serve(FakeEngines(), header=header, audio=audio)
    assert got["error"] == "bad_request" and words in got["detail"]


def test_audio_ffmpeg_cannot_read(fake_wav):
    fake_wav["fail"] = "Invalid data found when processing input"
    got = _serve(FakeEngines())
    assert got == {"ok": False, "error": "bad_audio", "detail": "Invalid data found when processing input"}


def test_crash_is_one_json_line(fake_wav):
    class Broken(FakeEngines):
        def parakeet(self, wav):
            raise RuntimeError("boom")

    got = _serve(Broken())
    assert got == {"ok": False, "error": "internal", "detail": "RuntimeError: boom"}


def test_audio_over_the_byte_limit(fake_wav, monkeypatch):
    monkeypatch.setattr(stt_server, "MAX_AUDIO_BYTES", 3)
    got = _serve(FakeEngines())
    assert got["error"] == "bad_request" and "over 0 MB" in got["detail"]
```

**Step 2: Run the tests to verify they fail.** Expected: FAIL (`cannot import name 'stt_server'`).

**Step 3: Write `stt_server.py` (request handling and routing; real engines come in Task 3)**

```python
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
```

Check `test_audio_over_the_byte_limit`: with `MAX_AUDIO_BYTES = 3`, the detail is `audio is over 0 MB`.
That is fine for a test-only limit.

**Step 4: Run the tests to verify they pass.** Expected: all of `test_stt_server.py` PASS.

**Step 5: Commit**

```bash
git add modules/second-brain/tools/second_brain/stt_server.py modules/second-brain/tools/tests/test_stt_server.py
$S/sb-commit.sh "feat(second-brain): transcription server request handling and routing" \
  modules/second-brain/tools/second_brain/stt_server.py modules/second-brain/tools/tests/test_stt_server.py
```

---

### Task 3: The real engines (Parakeet, Whisper with CUDA fallback)

**Files:**
- Modify: `modules/second-brain/tools/second_brain/stt_server.py` (append)
- Test: `modules/second-brain/tools/tests/test_stt_server.py` (append)

The engines import `onnx_asr` and `faster_whisper` lazily, so the tools' tests and the Hermes-side
package don't need either. The tests fake both modules.

**Step 1: Write the failing tests (append; no numpy import: the tests must run without it)**

```python
import sys
import types


@pytest.fixture
def server_cfg(tmp_path):
    return stt_server.ServerConfig(
        parakeet_dir=tmp_path / "parakeet", vad_dir=tmp_path / "vad", whisper_dir=tmp_path / "whisper"
    )


def _fake_faster_whisper(monkeypatch, fail_on_cuda=None):
    made = []

    class WhisperModel:
        def __init__(self, path, device, compute_type):
            made.append((path, device, compute_type))
            if device == "cuda" and fail_on_cuda == "load":
                raise RuntimeError("CUDA driver version is insufficient")
            self.device = device

        def detect_language(self, audio):
            return "ht", 0.9, [("ht", 0.9)]

        def transcribe(self, path, language=None, vad_filter=False):
            assert vad_filter is True

            def segments():
                if self.device == "cuda" and fail_on_cuda == "run":
                    raise RuntimeError("CUDA failed with error out of memory")
                yield types.SimpleNamespace(start=0.0, text=" bonjou ")
                yield types.SimpleNamespace(start=2.5, text="  ")

            return segments(), types.SimpleNamespace(language=language or "ht")

    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=WhisperModel, decode_audio=lambda path, sampling_rate: list(range(10))),
    )
    return made


def test_whisper_runs_on_the_card(monkeypatch, server_cfg, tmp_path):
    made = _fake_faster_whisper(monkeypatch)
    e = stt_server.RealEngines(server_cfg)
    assert e.whisper(tmp_path / "a.wav", "ht") == ([Cue(0.0, "bonjou")], "ht", "cuda")
    assert made == [(str(server_cfg.whisper_dir), "cuda", "int8_float32")]


@pytest.mark.parametrize("when", ["load", "run"])
def test_whisper_falls_back_to_the_cpu(monkeypatch, server_cfg, tmp_path, when):
    made = _fake_faster_whisper(monkeypatch, fail_on_cuda=when)
    e = stt_server.RealEngines(server_cfg)
    assert e.whisper(tmp_path / "a.wav", None) == ([Cue(0.0, "bonjou")], "ht", "cpu")
    assert made[-1] == (str(server_cfg.whisper_dir), "cpu", "int8")


def test_detect_language_uses_the_first_30_seconds(monkeypatch, server_cfg, tmp_path):
    _fake_faster_whisper(monkeypatch)
    assert stt_server.RealEngines(server_cfg).detect_language(tmp_path / "a.wav") == "ht"


def test_parakeet_uses_int8_on_the_cpu_with_vad(monkeypatch, server_cfg, tmp_path):
    loaded = []

    class Model:
        def with_vad(self, vad):
            assert vad == "VAD"
            return self

        def recognize(self, path):
            assert path == str(tmp_path / "a.wav")
            return iter([types.SimpleNamespace(start=1.0, end=2.0, text=" hello "),
                         types.SimpleNamespace(start=3.0, end=3.5, text=" ")])

    def load_model(name, path, quantization=None, providers=None):
        loaded.append((name, path, quantization, providers))
        return Model()

    def load_vad(name, path, providers=None):
        loaded.append((name, path, providers))
        return "VAD"

    monkeypatch.setitem(sys.modules, "onnx_asr", types.SimpleNamespace(load_model=load_model, load_vad=load_vad))
    got = stt_server.RealEngines(server_cfg).parakeet(tmp_path / "a.wav")
    assert got == [Cue(1.0, "hello")]
    assert loaded == [
        ("nemo-parakeet-tdt-0.6b-v3", server_cfg.parakeet_dir, "int8", ["CPUExecutionProvider"]),
        ("silero", server_cfg.vad_dir, ["CPUExecutionProvider"]),
    ]
```

**Step 2: Run the tests to verify they fail.** Expected: FAIL (`no attribute 'ServerConfig'`).

**Step 3: Append to `stt_server.py`**

```python
import os

DETECT_SECONDS = 30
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
                print(f"sb-stt: CUDA unavailable ({err}); Whisper on the CPU", file=sys.stderr)
                self._load_whisper("cpu")
        try:
            return fn(self._whisper)
        except RuntimeError as err:
            if self._device != "cuda":
                raise
            print(f"sb-stt: CUDA failed ({err}); retrying on the CPU", file=sys.stderr)
            self._load_whisper("cpu")
            return fn(self._whisper)

    def detect_language(self, wav: Path) -> str:
        from faster_whisper import decode_audio

        started = time.monotonic()
        audio = decode_audio(str(wav), sampling_rate=SAMPLE_RATE)[: DETECT_SECONDS * SAMPLE_RATE]
        language, _prob, _all = self._with_whisper(lambda m: m.detect_language(audio=audio))
        # The journal line Task 13 times voice notes by (model load included).
        print(f"sb-stt: detected {language} in {time.monotonic() - started:.1f} s on {self._device}", file=sys.stderr)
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
    """sb-stt-serve: the connection is stdin/stdout (StandardInput=socket)."""
    cfg = ServerConfig.from_env()
    serve(sys.stdin.buffer, sys.stdout.buffer, lambda: RealEngines(cfg))
```

Move `import os` to the top-level imports block and add `import time` there (keep imports sorted).

**Step 4: Run the tests to verify they pass.** Expected: all of `test_stt_server.py` PASS.

**Step 5: Commit**

```bash
$S/sb-commit.sh "feat(second-brain): Parakeet and Whisper engines with CUDA fallback" \
  modules/second-brain/tools/second_brain/stt_server.py modules/second-brain/tools/tests/test_stt_server.py
```

---

### Task 4: The client and `Config`

**Files:**
- Create: `modules/second-brain/tools/second_brain/stt_client.py`
- Modify: `modules/second-brain/tools/second_brain/common.py:50-87` (`Config`, `config()`)
- Modify: `modules/second-brain/tools/tests/conftest.py:84-90` (the `cfg` fixture)
- Test: `modules/second-brain/tools/tests/test_stt_client.py`

**Step 1: Change `Config`.** Replace `whisper_model: str` with two fields, and read them in `config()`:

```python
@dataclass(frozen=True)
class Config:
    vault_dir: Path
    state_dir: Path
    document_dir: Path  # Hermes' Telegram document cache: the only local files we read
    whisper_max_seconds: int  # transcription cap, whatever the engine
    stt_socket: Path
    stt_timeout: int  # seconds the client waits for a reply
```

```python
def _int_env(name: str, default: str) -> int:
    raw = os.environ.get(name, default)
    try:
        return int(raw)
    except ValueError:
        raise ToolError(f"{name} must be an integer, got {raw!r}") from None


def config() -> Config:
    env = os.environ.get
    return Config(
        vault_dir=Path(env("SB_VAULT_DIR", "/vault/datastorage/obsidian")),
        state_dir=Path(env("SB_STATE_DIR", "/var/lib/hermes/second-brain")),
        document_dir=Path(env("SB_DOCUMENT_DIR", "/var/lib/hermes/.hermes/cache/documents")),
        whisper_max_seconds=_int_env("SB_WHISPER_MAX_SECONDS", "7200"),
        stt_socket=Path(env("SB_STT_SOCKET", "/run/second-brain/stt.sock")),
        stt_timeout=_int_env("SB_STT_TIMEOUT", "3600"),
    )
```

`tests/test_common.py` may assert the old `SB_WHISPER_MAX_SECONDS` message; keep the message text
(`SB_WHISPER_MAX_SECONDS must be an integer, got ...`) so it still passes. Update the `cfg` fixture:

```python
    return Config(
        vault_dir=vault,
        state_dir=tmp_path / "state",
        document_dir=documents,
        whisper_max_seconds=60,
        stt_socket=tmp_path / "no-stt.sock",
        stt_timeout=5,
    )
```

**Step 2: Write the failing client tests**

```python
import json
import os
import socket
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from second_brain import stt, stt_client
from second_brain.captions import Cue
from second_brain.common import ToolError


@pytest.fixture
def server(cfg):
    """A one-shot fake service on a short socket path (AF_UNIX paths max out at 108 bytes)."""
    d = tempfile.mkdtemp(prefix="sb")
    path = Path(d) / "s"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(1)
    seen = {}
    state = {"reply": b'{"ok": true, "engine": "e", "device": "cpu", "language": "en", "seconds": 1.0, "cues": [[0.5, "hi"]]}\n'}

    def run():
        conn, _ = srv.accept()
        with conn:
            data = b""
            while chunk := conn.recv(65536):
                data += chunk
            head, _, audio = data.partition(b"\n")
            seen["header"], seen["audio"] = stt.decode_header(head + b"\n"), audio
            if state["reply"] is not None:
                conn.sendall(state["reply"])

    t = threading.Thread(target=run, daemon=True)
    t.start()
    yield replace(cfg, stt_socket=path), seen, state
    srv.close()
    t.join(timeout=5)
    os.unlink(path)
    os.rmdir(d)


def _audio(tmp_path):
    p = tmp_path / "a.ogg"
    p.write_bytes(b"OGG" * 100000)  # several sendall chunks
    return p


def test_round_trip(server, tmp_path):
    cfg, seen, _ = server
    reply = stt_client.transcribe(cfg, _audio(tmp_path), "en-GB")
    assert seen["header"] == stt.Header(language="en", max_seconds=cfg.whisper_max_seconds)
    assert seen["audio"] == b"OGG" * 100000
    assert stt_client.cues(reply) == [Cue(0.5, "hi")]


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (b'{"ok": false, "error": "unusable", "detail": "mostly repeated text"}\n', "unusable transcript (mostly repeated text)"),
        (b'{"ok": false, "error": "too_long", "detail": "50 min is over the 45-min cap"}\n', "50 min is over the 45-min cap"),
        (b'{"ok": false, "error": "internal", "detail": "RuntimeError: x"}\n', "transcription failed: internal: RuntimeError: x"),
        (b"", "stopped without a reply"),
        (b"not json\n", "unreadable reply"),
    ],
)
def test_failures(server, tmp_path, reply, words):
    cfg, _, state = server
    state["reply"] = reply if reply else None
    with pytest.raises(ToolError) as e:
        stt_client.transcribe(cfg, _audio(tmp_path), None)
    assert words in str(e.value) and e.value.code == 1


def test_service_down(cfg, tmp_path):
    with pytest.raises(ToolError) as e:
        stt_client.transcribe(cfg, _audio(tmp_path), None)
    assert "transcription service unavailable" in str(e.value)
```

**Step 3: Run the tests to verify they fail.** Expected: FAIL (`cannot import name 'stt_client'`), and
the rest of the suite still passes after Step 1 except `test_youtube.py`'s Whisper tests (fixed in Task 5).

**Step 4: Write `stt_client.py`**

```python
"""Client for the transcription service (stt_server.py) over its Unix socket."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from . import stt
from .captions import Cue
from .common import Config, ToolError


def _read_reply(sock: socket.socket) -> bytes:
    data = b""
    while chunk := sock.recv(65536):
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
            sock.sendall(stt.encode_header(language, cfg.whisper_max_seconds))
            with audio.open("rb") as f:
                while chunk := f.read(1 << 20):
                    sock.sendall(chunk)
            sock.shutdown(socket.SHUT_WR)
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
            raise ToolError(f"unusable transcript ({detail}); nothing to save")
        if error == "too_long":
            raise ToolError(detail)
        raise ToolError(f"transcription failed: {error}: {detail}")
    return reply


def cues(reply: dict[str, Any]) -> list[Cue]:
    return [Cue(float(start), str(text)) for start, text in reply.get("cues") or []]
```

**Step 5: Run the tests.** Expected: `test_stt_client.py` PASS; only the two `test_youtube.py` Whisper
tests still fail (next task).

**Step 6: Commit (together with Task 5, so the branch never has failing tests).**

---

### Task 5: `youtube.py` uses the service

**Files:**
- Modify: `modules/second-brain/tools/second_brain/youtube.py:1-4,197-221,240-249`
- Modify: `modules/second-brain/tools/tests/test_youtube.py:420-480`

**Step 1: Rewrite the Whisper tests.** Replace the `no_whisper` fixture and
`test_whisper_transcribes_when_there_are_no_captions` with:

```python
@pytest.fixture
def no_whisper(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the transcription service must not be called")

    monkeypatch.setattr(youtube.stt_client, "transcribe", refuse)


def test_transcribes_through_the_service_when_there_are_no_captions(monkeypatch, cfg):
    calls, sent = [], []

    def transcribe(c, audio, language):
        sent.append((audio.read_bytes(), language))
        return {"ok": True, "engine": "parakeet-tdt-0.6b-v3", "device": "cpu", "language": "fr",
                "seconds": 30.0, "cues": [[0.0, "so"], [2.0, "so it begins"]]}

    monkeypatch.setattr(youtube.stt_client, "transcribe", transcribe)
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    info = {"title": "T", "duration": 30, "language": "fr", "was_live": True, "live_status": "was_live"}
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking(info, calls))
    got = youtube.extract_video(WATCH, cfg)
    assert got["text"] == "[00:00] so so it begins"  # not rolling: nothing dropped
    assert got["meta"]["captions"] == "parakeet-tdt-0.6b-v3"
    assert got["meta"]["caption_language"] == "fr"
    assert sent == [(b"audio", "fr")]
    assert calls[1][:2] == ("-f", "bestaudio/best")


def test_unusable_transcript_is_an_error(monkeypatch, cfg):
    def transcribe(c, audio, language):
        raise ToolError("unusable transcript (mostly repeated text); nothing to save")

    monkeypatch.setattr(youtube.stt_client, "transcribe", transcribe)
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking({"title": "T", "duration": 30}, []))
    with pytest.raises(ToolError) as e:
        youtube.extract_video(WATCH, cfg)
    assert "unusable transcript" in str(e.value)
```

**Step 2: Run them to verify they fail.** Expected: FAIL (`module 'second_brain.youtube' has no attribute 'stt_client'`).

**Step 3: Change `youtube.py`.**

- Module docstring, line 2: "local Whisper only when there are no captions" → "the local transcription
  service (stt_server.py) only when there are no captions".
- `from . import stt_client` with the other relative imports.
- Replace `_whisper` with:

```python
def _transcribe(url: str, tmp: Path, cfg: Config, info: dict[str, Any]) -> tuple[Transcript, str]:
    """-> ((cues, language), engine). Every refusal comes before the download: a live stream's audio never ends."""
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
    reply = stt_client.transcribe(cfg, audio, info.get("language"))
    return (stt_client.cues(reply), reply.get("language")), str(reply.get("engine") or "local")
```

- In `extract_video`, the Whisper branch becomes:

```python
        if not got:
            got, captions = _transcribe(url, tmp, cfg, info)
            rolling = False
```

**Step 4: Run the whole suite.** Expected: all PASS (381 + the new tests, minus the replaced Whisper test).
Then `grep -rn 'whisper_model\|faster_whisper' modules/second-brain/tools/second_brain modules/second-brain/tools/tests`:
only `stt_server.py` and its tests may mention `faster_whisper`.

**Step 5: Commit Tasks 4 and 5**

```bash
git add modules/second-brain/tools/second_brain/stt_client.py modules/second-brain/tools/tests/test_stt_client.py
$S/sb-commit.sh "feat(second-brain): videos without captions go through the transcription service" \
  modules/second-brain/tools/second_brain/stt_client.py modules/second-brain/tools/tests/test_stt_client.py \
  modules/second-brain/tools/second_brain/common.py modules/second-brain/tools/tests/conftest.py \
  modules/second-brain/tools/second_brain/youtube.py modules/second-brain/tools/tests/test_youtube.py
```

---

### Task 6: Proposals (the hook and the review command)

**Files:**
- Create: `modules/second-brain/tools/second_brain/proposals.py`
- Test: `modules/second-brain/tools/tests/test_proposals.py`

**Step 1: Write the failing tests**

```python
from datetime import datetime, timezone

import pytest

from second_brain import proposals
from second_brain.common import ToolError

NOW = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)


def _event(action="patch", tool="skill_manage", **args):
    return {"hook_event_name": "pre_tool_call", "tool_name": tool, "session_id": "s1",
            "tool_input": {"action": action, "name": "capture", **args}}


@pytest.mark.parametrize("action", ["view", "list", "", None])
def test_reads_pass(cfg, action):
    assert proposals.hook(cfg, _event(action=action), NOW) == {}
    assert proposals.pending(cfg) == []


def test_other_tools_pass(cfg):
    assert proposals.hook(cfg, _event(tool="memory"), NOW) == {}


@pytest.mark.parametrize("action", sorted(proposals.WRITE_ACTIONS))
def test_writes_are_recorded_and_blocked(cfg, action):
    got = proposals.hook(cfg, _event(action=action, old_string="a", new_string="b"), NOW)
    assert got["action"] == "block" and "proposal #1" in got["message"] and "do not retry" in got["message"]
    [p] = proposals.pending(cfg)
    assert p == {"id": 1, "time": "2026-12-15T09:30:00+00:00", "session": "s1", "skill": "capture",
                 "action": action, "args": {"old_string": "a", "new_string": "b"}, "ids": [1]}


def test_identical_repeats_are_merged(cfg):
    for _ in range(3):
        proposals.hook(cfg, _event(old_string="a", new_string="b"), NOW)
    proposals.hook(cfg, _event(old_string="a", new_string="c"), NOW)
    assert [(p["id"], p["ids"]) for p in proposals.pending(cfg)] == [(1, [1, 2, 3]), (4, [4])]


def test_decisions_cover_the_repeats(cfg):
    for _ in range(2):
        proposals.hook(cfg, _event(old_string="a", new_string="b"), NOW)
    proposals.hook(cfg, _event(old_string="x", new_string="y"), NOW)
    assert proposals.decide(cfg, 1, "done", None, NOW) == {"decided": [1, 2], "decision": "done"}
    assert proposals.decide(cfg, 3, "rejected", "too specific", NOW)["decided"] == [3]
    assert proposals.pending(cfg) == []


@pytest.mark.parametrize("pid", [0, 9])
def test_unknown_proposal(cfg, pid):
    proposals.hook(cfg, _event(), NOW)
    with pytest.raises(ToolError) as e:
        proposals.decide(cfg, pid, "done", None, NOW)
    assert e.value.code == 2


def test_deciding_twice(cfg):
    proposals.hook(cfg, _event(), NOW)
    proposals.decide(cfg, 1, "done", None, NOW)
    with pytest.raises(ToolError) as e:
        proposals.decide(cfg, 1, "rejected", "no", NOW)
    assert "already decided" in str(e.value)


def test_reminder(cfg):
    assert proposals.reminder(cfg) == ""
    proposals.hook(cfg, _event(), NOW)
    assert proposals.reminder(cfg) == "1 Hermes skill proposal is waiting for review (sb-proposals)."
    proposals.hook(cfg, _event(old_string="z"), NOW)
    assert proposals.reminder(cfg).startswith("2 Hermes skill proposals are")
```

**Step 2: Run them to verify they fail.** Expected: FAIL (`cannot import name 'proposals'`).

**Step 3: Write `proposals.py`**

```python
"""Hermes' skill self-edits become proposals for the owner instead of changes.

Hermes runs `sb-propose-hook` before every skill_manage call (a pre_tool_call
shell hook, fail_closed). Reads pass; writes are appended to proposals.jsonl and
blocked. `sb-proposals` lists what is pending (identical repeats merged) and
records decisions in proposals-decisions.jsonl. Both files are append-only.
"""

from __future__ import annotations

import fcntl
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .common import INVALID, Config, ToolError

WRITE_ACTIONS = frozenset({"create", "edit", "patch", "delete", "write_file", "remove_file"})
DECISIONS = ("done", "rejected")


def _files(cfg: Config) -> tuple[Path, Path]:
    return cfg.state_dir / "proposals.jsonl", cfg.state_dir / "proposals-decisions.jsonl"


@contextmanager
def _locked(cfg: Config) -> Iterator[None]:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with (cfg.state_dir / "proposals.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(path: Path, obj: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")


def _key(p: dict[str, Any]) -> str:
    return json.dumps([p.get("skill"), p.get("action"), p.get("args")], sort_keys=True, ensure_ascii=False)


def hook(cfg: Config, event: dict[str, Any], now: datetime) -> dict[str, Any]:
    """A Hermes pre_tool_call payload -> the hook's reply ({} lets the call run)."""
    if event.get("tool_name") != "skill_manage":
        return {}
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    action = str(args.get("action") or "")
    if action not in WRITE_ACTIONS:
        return {}
    entry = {
        "time": now.isoformat(timespec="seconds"),
        "session": event.get("session_id"),
        "skill": args.get("name"),
        "action": action,
        "args": {k: v for k, v in args.items() if k not in ("action", "name")},
    }
    proposals_file, _ = _files(cfg)
    with _locked(cfg):
        pid = len(_read(proposals_file)) + 1
        _append(proposals_file, {"id": pid, **entry})
    return {
        "action": "block",
        "message": (
            f"Recorded as proposal #{pid} for the owner's review. It is not applied; "
            "do not retry it or change the skill another way."
        ),
    }


def _groups(cfg: Config) -> list[dict[str, Any]]:
    """All proposals, identical repeats merged into their first entry (with `ids`)."""
    groups: dict[str, dict[str, Any]] = {}
    for p in _read(_files(cfg)[0]):
        key = _key(p)
        if key in groups:
            groups[key]["ids"].append(p["id"])
        else:
            groups[key] = {**p, "ids": [p["id"]]}
    return list(groups.values())


def _decided(cfg: Config) -> set[int]:
    return {i for d in _read(_files(cfg)[1]) for i in d["ids"]}


def pending(cfg: Config) -> list[dict[str, Any]]:
    decided = _decided(cfg)
    return [g for g in _groups(cfg) if g["id"] not in decided]


def decide(cfg: Config, pid: int, decision: str, reason: str | None, now: datetime) -> dict[str, Any]:
    if decision not in DECISIONS:
        raise ToolError(f"decision must be one of {', '.join(DECISIONS)}", code=INVALID)
    with _locked(cfg):
        group = next((g for g in _groups(cfg) if pid in g["ids"]), None)
        if group is None:
            raise ToolError(f"no proposal #{pid}", code=INVALID)
        if set(group["ids"]) & _decided(cfg):
            raise ToolError(f"proposal #{pid} is already decided", code=INVALID)
        _append(_files(cfg)[1], {"ids": group["ids"], "decision": decision, "reason": reason,
                                 "time": now.isoformat(timespec="seconds")})
    return {"decided": group["ids"], "decision": decision}


def reminder(cfg: Config) -> str:
    """One line for the weekly cron (empty = Hermes stays silent)."""
    n = len(pending(cfg))
    if not n:
        return ""
    noun, verb = ("proposal", "is") if n == 1 else ("proposals", "are")
    return f"{n} Hermes skill {noun} {verb} waiting for review (sb-proposals)."
```

In `test_writes_are_recorded_and_blocked` the expected `pending` entry lists `ids: [1]` and keeps all
the other fields: that is what `_groups` returns.

**Step 4: Run the tests to verify they pass.** Expected: all of `test_proposals.py` PASS.

**Step 5: Commit**

```bash
git add modules/second-brain/tools/second_brain/proposals.py modules/second-brain/tools/tests/test_proposals.py
$S/sb-commit.sh "feat(second-brain): Hermes skill edits become proposals for review" \
  modules/second-brain/tools/second_brain/proposals.py modules/second-brain/tools/tests/test_proposals.py
```

---

### Task 7: Console entry points

**Files:**
- Modify: `modules/second-brain/tools/second_brain/cli.py` (append four `*_main` functions)
- Modify: `modules/second-brain/tools/pyproject.toml` (`[project.scripts]`)
- Test: `modules/second-brain/tools/tests/test_cli.py` (append)

**Step 1: Update the helpers in `test_cli.py`.** `run()` maps `argv[0]` to a function with
`argv[0].removeprefix("vault-") + "_main"`, which can't find `sb-propose-hook`. Change that line to:

```python
    main = getattr(cli, argv[0].removeprefix("vault-").removeprefix("sb-").replace("-", "_") + "_main")
```

and in `test_every_console_script_resolves_to_a_cli_function` change `assert len(scripts) == 8` to
`assert len(scripts) == 12`.

**Step 2: Write the failing tests (append to `test_cli.py`)**

```python
from second_brain import stt_client
from second_brain.common import ToolError


def _fake_stt(monkeypatch, reply=None, error=None):
    def transcribe(cfg, audio, language):
        assert language is None  # voice notes: the service detects the language
        if error:
            raise error
        return reply

    monkeypatch.setattr(stt_client, "transcribe", transcribe)


def test_transcribe_writes_the_text(monkeypatch, capsys, cfg, tmp_path):
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, {"ok": True, "engine": "parakeet-tdt-0.6b-v3", "device": "cpu",
                            "language": "en", "cues": [[0, "hello"], [1, "world"]]})
    code, out = run(monkeypatch, capsys, cfg, ["sb-transcribe", str(audio), "--out", str(out_file)])
    assert code == 0 and out == {"engine": "parakeet-tdt-0.6b-v3", "device": "cpu", "language": "en", "chars": 11}
    assert out_file.read_text() == "hello world\n"


def test_transcribe_failure_writes_nothing(monkeypatch, capsys, cfg, tmp_path):
    audio, out_file = tmp_path / "v.ogg", tmp_path / "t.txt"
    audio.write_bytes(b"OGG")
    _fake_stt(monkeypatch, error=ToolError("unusable transcript (no speech); nothing to save"))
    code, out = run(monkeypatch, capsys, cfg, ["sb-transcribe", str(audio), "--out", str(out_file)])
    assert code == 1 and "unusable transcript" in out["error"] and not out_file.exists()


def test_transcribe_missing_file(monkeypatch, capsys, cfg, tmp_path):
    code, _ = run(monkeypatch, capsys, cfg, ["sb-transcribe", str(tmp_path / "nope"), "--out", str(tmp_path / "t")])
    assert code == INVALID


def test_propose_hook(monkeypatch, capsys, cfg):
    event = {"tool_name": "skill_manage", "session_id": "s", "tool_input": {"action": "patch", "name": "capture"}}
    code, out = run(monkeypatch, capsys, cfg, ["sb-propose-hook"], stdin=json.dumps(event).encode())
    assert code == 0 and out["action"] == "block" and "proposal #1" in out["message"]
    code, out = run(monkeypatch, capsys, cfg, ["sb-propose-hook"], stdin=b'{"tool_name": "terminal"}')
    assert code == 0 and out == {}
    code, _ = run(monkeypatch, capsys, cfg, ["sb-propose-hook"], stdin=b"not json")
    assert code == INVALID  # Hermes blocks the call: fail_closed


def test_proposals_review(monkeypatch, capsys, cfg):
    event = {"tool_name": "skill_manage", "tool_input": {"action": "edit", "name": "capture", "content": "x"}}
    run(monkeypatch, capsys, cfg, ["sb-propose-hook"], stdin=json.dumps(event).encode())
    code, out = run(monkeypatch, capsys, cfg, ["sb-proposals"])
    assert code == 0 and [p["id"] for p in out["pending"]] == [1]
    code, _ = run(monkeypatch, capsys, cfg, ["sb-proposals", "reject", "1"])
    assert code == INVALID  # rejecting needs a reason
    code, out = run(monkeypatch, capsys, cfg, ["sb-proposals", "done", "1"])
    assert code == 0 and out == {"decided": [1], "decision": "done"}


def test_proposals_reminder_is_plain_text(monkeypatch, capsys, cfg):
    monkeypatch.setenv("SB_STATE_DIR", str(cfg.state_dir))
    monkeypatch.setattr(sys, "argv", ["sb-proposals", "reminder"])
    cli.proposals_main()
    assert capsys.readouterr().out == ""
    event = {"tool_name": "skill_manage", "tool_input": {"action": "create", "name": "new"}}
    run(monkeypatch, capsys, cfg, ["sb-propose-hook"], stdin=json.dumps(event).encode())
    monkeypatch.setattr(sys, "argv", ["sb-proposals", "reminder"])
    cli.proposals_main()
    assert capsys.readouterr().out == "1 Hermes skill proposal is waiting for review (sb-proposals).\n"
```

**Step 3: Run them to verify they fail.**

**Step 4: Implement (append to `cli.py`)**

```python
def transcribe_main() -> None:
    p = _Parser(prog="sb-transcribe", description="Transcribe a voice note with the local service (Hermes' STT command).")
    p.add_argument("audio", help="audio file (any format ffmpeg reads)")
    p.add_argument("--out", required=True, help="where to write the plain-text transcript")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import stt_client

        audio = Path(a.audio)
        if not audio.is_file():
            raise ToolError(f"no such file: {a.audio}", code=INVALID)
        reply = stt_client.transcribe(config(), audio, None)
        text = " ".join(c.text for c in stt_client.cues(reply))
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        return {"engine": reply.get("engine"), "device": reply.get("device"),
                "language": reply.get("language"), "chars": len(text)}

    run_cli(run)


def stt_serve_main() -> None:
    from . import stt_server  # stdin/stdout are the connection; no argparse, no JSON wrapper

    stt_server.main()


def propose_hook_main() -> None:
    _Parser(prog="sb-propose-hook", description="Hermes pre_tool_call hook: skill_manage writes become proposals.").parse_args()

    def run() -> dict[str, Any]:
        from . import proposals

        try:
            event = json.loads(sys.stdin.read())
        except ValueError:
            raise ToolError("hook payload is not JSON", code=INVALID) from None
        if not isinstance(event, dict):
            raise ToolError("hook payload is not an object", code=INVALID)
        return proposals.hook(config(), event, datetime.now(timezone.utc))

    run_cli(run)


def proposals_main() -> None:
    p = _Parser(prog="sb-proposals", description="Review Hermes' skill proposals.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="pending proposals (default)")
    done = sub.add_parser("done", help="applied (by a commit to the skills)")
    done.add_argument("id", type=_positive)
    done.add_argument("reason", nargs="?")
    rej = sub.add_parser("reject", help="not applied")
    rej.add_argument("id", type=_positive)
    rej.add_argument("reason")
    sub.add_parser("reminder", help="one plain line for the weekly cron, or nothing")
    a = p.parse_args()

    from . import proposals

    if a.cmd == "reminder":
        line = proposals.reminder(config())
        if line:
            print(line)
        return

    def run() -> dict[str, Any]:
        cfg, now = config(), datetime.now(timezone.utc)
        if a.cmd == "done":
            return proposals.decide(cfg, a.id, "done", a.reason, now)
        if a.cmd == "reject":
            return proposals.decide(cfg, a.id, "rejected", a.reason, now)
        return {"pending": proposals.pending(cfg)}

    run_cli(run)
```

Add `import json`, `from datetime import datetime, timezone` and `from pathlib import Path` to the
imports if missing. In `pyproject.toml`:

```toml
sb-transcribe = "second_brain.cli:transcribe_main"
sb-stt-serve = "second_brain.cli:stt_serve_main"
sb-propose-hook = "second_brain.cli:propose_hook_main"
sb-proposals = "second_brain.cli:proposals_main"
```

**Step 5: Run the whole suite.** Expected: all PASS.

**Step 6: Commit**

```bash
$S/sb-commit.sh "feat(second-brain): sb-transcribe, sb-stt-serve, sb-propose-hook, sb-proposals" \
  modules/second-brain/tools/second_brain/cli.py modules/second-brain/tools/tests/test_cli.py \
  modules/second-brain/tools/pyproject.toml
```

---

### Task 8: Packaging (tools without faster-whisper; the server from pinned nixpkgs)

**Files:**
- Modify: `modules/second-brain/tools/package.nix`
- Create: `modules/second-brain/stt.nix` (packages part; units come in Task 10)
- Modify: `modules/second-brain/default.nix` (import `./stt.nix`)

**Step 1: `package.nix`.** Add a `withStt ? false` argument. Dependencies become:

```nix
  dependencies =
    with python3Packages;
    [
      requests
      trafilatura
      readability-lxml
      lxml-html-clean
      pymupdf
      pyyaml
      youtube-transcript-api
    ]
    ++ lib.optionals withStt [
      faster-whisper
      onnx-asr
      numpy
    ];
```

Drop `faster-whisper` from the default list (the Hermes-side tools no longer transcribe). Keep
`pythonImportsCheck = [ "second_brain.cli" ] ++ lib.optionals withStt [ "faster_whisper" "onnx_asr" ];`.

**Step 2: Pin the CUDA nixpkgs.** Get the hash of the GitHub archive of the revision the flake uses today:

```bash
REV=$(jq -r .nodes.nixpkgs.locked.rev /home/gaspard/nixos-config/flake.lock)   # 2074cc67...
nix-prefetch-url --unpack "https://github.com/NixOS/nixpkgs/archive/$REV.tar.gz"
nix hash convert --hash-algo sha256 --to sri <printed base32 hash>
```

**Step 3: Model files.** For each repository, get the commit and each file's hash:

```bash
for repo in istupakov/parakeet-tdt-0.6b-v3-onnx istupakov/silero-vad-onnx mobiuslabsgmbh/faster-whisper-large-v3-turbo; do
  echo "$repo $(curl -s https://huggingface.co/api/models/$repo | jq -r .sha)"
  curl -s https://huggingface.co/api/models/$repo | jq -r '.siblings[].rfilename'
done
# then for every file used below:
nix store prefetch-file --json "https://huggingface.co/<repo>/resolve/<sha>/<file>" | jq -r .hash
```

Files: Parakeet `config.json`, `encoder-model.int8.onnx`, `decoder_joint-model.int8.onnx`, `vocab.txt`
(plus any `*.int8.onnx.data` the listing shows); Silero `config.json`, `silero_vad.onnx`; Whisper turbo
`config.json`, `model.bin`, `preprocessor_config.json`, `tokenizer.json`, `vocabulary.json`.

**Step 4: Write the packages part of `stt.nix`**

```nix
# Local transcription: Parakeet v3 (CPU) and Whisper large-v3-turbo (the P2000)
# behind a socket-activated, network-less service. Design:
# docs/plans/2026-12-15-local-transcription-gpu-design.md
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.modules.secondBrain;

  # The server's whole Python closure comes from this pinned nixpkgs, so the
  # CUDA build of ctranslate2 (an hour; nobody caches CUDA 12.9 + sm_61) only
  # rebuilds when this pin is bumped, not on every `nix flake update`.
  # CUDA 13 dropped Pascal, hence 12.9; sm_61 is the P2000.
  # One process, one nixpkgs: never mix this closure's libraries with the system's.
  pinnedRev = "<REV from Step 2>";
  pkgsCuda = import (builtins.fetchTarball {
    url = "https://github.com/NixOS/nixpkgs/archive/${pinnedRev}.tar.gz";
    sha256 = "<hash from Step 2>";
  }) {
    system = "x86_64-linux";
    config = {
      allowUnfreePredicate =
        p:
        builtins.any (prefix: lib.hasPrefix prefix (lib.getName p)) [
          "cuda"
          "libcu"
          "libnv"
          "libnpp"
          "cudnn"
        ];
      cudaCapabilities = [ "6.1" ];
      cudaForwardCompat = false;
    };
    overlays = [
      (final: prev: {
        ctranslate2 = prev.ctranslate2.override {
          withCUDA = true;
          withCuDNN = true;
          cudaPackages = final.cudaPackages_12_9;
        };
      })
    ];
  };

  sttServer = pkgsCuda.callPackage ./tools/package.nix {
    withStt = true;
    # ffmpeg-headless/git/yt-dlp/deno come with the call; only ffmpeg is used by the server.
  };

  hf =
    repo: rev: files:
    pkgs.linkFarm "hf-${baseNameOf repo}" (
      lib.mapAttrsToList (name: hash: {
        inherit name;
        path = pkgs.fetchurl {
          url = "https://huggingface.co/${repo}/resolve/${rev}/${name}";
          inherit hash;
        };
      }) files
    );

  models = {
    parakeet = hf "istupakov/parakeet-tdt-0.6b-v3-onnx" "<sha>" {
      "config.json" = "<hash>";
      "encoder-model.int8.onnx" = "<hash>";
      "decoder_joint-model.int8.onnx" = "<hash>";
      "vocab.txt" = "<hash>";
    };
    vad = hf "istupakov/silero-vad-onnx" "<sha>" {
      "config.json" = "<hash>";
      "silero_vad.onnx" = "<hash>";
    };
    whisper = hf "mobiuslabsgmbh/faster-whisper-large-v3-turbo" "<sha>" {
      "config.json" = "<hash>";
      "model.bin" = "<hash>";
      "preprocessor_config.json" = "<hash>";
      "tokenizer.json" = "<hash>";
      "vocabulary.json" = "<hash>";
    };
  };
in
{
  options.modules.secondBrain.stt = {
    server = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = sttServer;
      description = "second-brain-tools built with the transcription engines (CUDA ctranslate2).";
    };
    models = lib.mkOption {
      type = lib.types.attrsOf lib.types.package;
      readOnly = true;
      default = models;
      description = "Pinned model directories (Parakeet, Silero VAD, Whisper turbo).";
    };
  };

  config = lib.mkIf cfg.enable { };
}
```

Check while writing it:

- `nix eval` the overlay's `ctranslate2.override` argument names against the pinned source
  (`withCUDA`, `withCuDNN`, `cudaPackages` exist at this revision; confirmed on 2026-12-15).
- `python3Packages.ctranslate2` takes `ctranslate2-cpp = pkgs.ctranslate2`, so the overlay reaches it.
- If the unfree predicate misses a CUDA package, the build error names it; add its prefix.

**Step 5: Build the pieces (no switch).** Add `./stt.nix` to `default.nix` imports, `git add` it, then:

```bash
cd /home/gaspard/nixos-config
nix build --no-link --print-out-paths .#nixosConfigurations.nixos.config.modules.secondBrain.stt.models.parakeet
nix build --no-link --print-out-paths .#nixosConfigurations.nixos.config.modules.secondBrain.stt.models.vad
nix build --no-link --print-out-paths .#nixosConfigurations.nixos.config.modules.secondBrain.stt.models.whisper
nix build --no-link --print-out-paths -L .#nixosConfigurations.nixos.config.modules.secondBrain.stt.server 2>&1 | tail -20
```

Run the server build with `run_in_background` (it compiles ctranslate2 with CUDA; expect 30-90 min) and
wait for it with `t3_background_wait`. Expected: store paths printed; `checkPhase` runs the same pytest
suite inside the build.

**Step 6: Offline smoke test on the CPU (no card needed yet).**

```bash
SRV=$(nix build --no-link --print-out-paths .#nixosConfigurations.nixos.config.modules.secondBrain.stt.server)
M=.#nixosConfigurations.nixos.config.modules.secondBrain.stt.models
export SB_STT_PARAKEET_DIR=$(nix build --no-link --print-out-paths $M.parakeet) \
       SB_STT_VAD_DIR=$(nix build --no-link --print-out-paths $M.vad) \
       SB_STT_WHISPER_DIR=$(nix build --no-link --print-out-paths $M.whisper) \
       HF_HUB_OFFLINE=1
# 30 s of speech: the Wharton video from Phase 1 test 2 (any English talk works).
yt-dlp -f bestaudio -o "$S/talk.%(ext)s" -- '<Wharton video URL from the vault note>'
ffmpeg -i $S/talk.* -ss 60 -t 30 -ac 1 -ar 16000 $S/speech.wav
# `unshare -rn`: a new user and network namespace with no interfaces, so a
# download attempt fails instead of quietly succeeding.
{ printf '{"v": 1, "language": "en", "max_seconds": 60}\n'; cat $S/speech.wav; } \
  | unshare -rn $SRV/bin/sb-stt-serve
```

Expected: `{"ok": true, "engine": "parakeet-tdt-0.6b-v3", ...}` with sensible text, with
no network (proves the models load offline). Repeat with `"language": "ht"` and a Creole clip: Whisper
loads, CUDA is unavailable before the driver, so expect `"device": "cpu"`. Note both timings.

If `onnx_asr` tries to download (`hf_hub_download`), find how it resolves a local `path` in
`resolver.py` and adjust the model directory layout (the `config.json` placement) rather than allowing
network.

**Step 7: Commit**

```bash
$S/sb-commit.sh "build(second-brain): transcription server on pinned nixpkgs with CUDA 12.9 ctranslate2; pinned models" \
  modules/second-brain/tools/package.nix modules/second-brain/stt.nix modules/second-brain/default.nix
```

---

### Task 9: The NVIDIA driver and Ollama on the card

**Files:**
- Create: `modules/system/nvidia.nix`
- Modify: `modules/system/ollama.nix`
- Modify: `modules/knowledge-agent/ollama-models.nix:2` (comment)
- Modify: `systems/homelab/configuration.nix` (import and enable; branch copy via `$S/cfg-branch.nix`)

**Step 1: `nvidia.nix`**

```nix
# NVIDIA Quadro P2000 (Pascal, sm_61, 5 GB) for compute only: Ollama (Vulkan)
# and the second-brain transcription service (CUDA 12.9). The Intel iGPU stays
# the console. NVIDIA's 590+ drivers dropped Pascal; 580 is its legacy branch.
{
  config,
  lib,
  ...
}:
{
  options.modules.nvidia.enable = lib.mkEnableOption "the NVIDIA P2000 (legacy 580 driver, compute only)";

  config = lib.mkIf config.modules.nvidia.enable {
    services.xserver.videoDrivers = [ "nvidia" ]; # loads the module headless; blacklists nouveau
    hardware.graphics.enable = true;
    hardware.nvidia = {
      package = config.boot.kernelPackages.nvidiaPackages.legacy_580;
      open = false; # the open kernel modules need Turing or newer
      modesetting.enable = true;
      nvidiaSettings = false;
      # Keeps the card initialised: each transcription request skips the wake-up.
      nvidiaPersistenced = true;
    };
    # The sandboxed services can't load it on demand (nvidia-modprobe is setuid).
    boot.kernelModules = [ "nvidia_uvm" ];
  };
}
```

Check `hardware.nvidia.nvidiaSettings` exists in this nixpkgs (it does as of 2026-12-15); drop it if not.
Check `nixpkgs.config.allowUnfree` (or a predicate) already allows `nvidia-x11`/`nvidia-persistenced`;
the system build says so if not.

**Step 2: `ollama.nix`.** Replace `environment.systemPackages = [ pkgs.ollama ];` and the
`services.ollama` block:

```nix
    # Vulkan on the P2000: from the public cache (a CUDA build would need
    # CUDA 12.x for Pascal, compiled locally). The iGPU also exposes Vulkan,
    # so pin the NVIDIA device (index checked with `vulkaninfo --summary`).
    environment.systemPackages = [ config.services.ollama.package ];
    services.ollama = {
      enable = true;
      package = pkgs.ollama-vulkan;
      environmentVariables.GGML_VK_VISIBLE_DEVICES = "0";
    };
```

The index is checked after the reboot (Task 13); the module's `DeviceAllow` already covers
`char-nvidia*` and `char-drm`. Update the header comment ("CPU/GPU acceleration support" → "Vulkan on
the P2000").

**Step 3:** `ollama-models.nix` line 2: "CPU-only: the P2000 is on nouveau, no CUDA." → "On the P2000
through Vulkan (modules/system/nvidia.nix)."

**Step 4: `configuration.nix`.** Add `../../modules/system/nvidia.nix` next to `ollama.nix` in
`imports`, and `nvidia.enable = true;` next to `ollama.enable = true;`. Make the same two edits in
`$S/cfg-branch.nix` (from `git show second-brain-v2:systems/homelab/configuration.nix`).

**Step 5: Build the system (no switch).**

```bash
git add modules/system/nvidia.nix
nix build --no-link --print-out-paths .#nixosConfigurations.nixos.config.system.build.toplevel 2>&1 | tail -5
```

Expected: a store path. If the legacy_580 kernel module fails to build against the kernel, stop and
report (the fallback is staying on nouveau with everything on the CPU).

**Step 6: Commit**

```bash
$S/sb-commit.sh "feat(system): NVIDIA P2000 on the legacy 580 driver; Ollama on Vulkan" \
  modules/system/nvidia.nix modules/system/ollama.nix modules/knowledge-agent/ollama-models.nix \
  systems/homelab/configuration.nix=$S/cfg-branch.nix
```

---

### Task 10: The transcription units

**Files:**
- Modify: `modules/second-brain/stt.nix` (the `config` block)

**Step 1: Units**

```nix
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.modules.nvidia.enable or false;
        message = "modules.secondBrain's transcription service expects modules.nvidia (Whisper on the P2000).";
      }
    ];

    systemd.sockets.second-brain-stt = {
      description = "Second-brain transcription socket";
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/second-brain/stt.sock";
        Accept = true;
        # A voice note can run while a long video transcribes.
        MaxConnections = 2;
        SocketUser = "root";
        SocketGroup = config.services.hermes-agent.group;
        SocketMode = "0660";
      };
    };

    systemd.services."second-brain-stt@" = {
      description = "Second-brain transcription (one request)";
      environment = {
        SB_STT_PARAKEET_DIR = "${models.parakeet}";
        SB_STT_VAD_DIR = "${models.vad}";
        SB_STT_WHISPER_DIR = "${models.whisper}";
        HF_HUB_OFFLINE = "1";
        HOME = "/tmp"; # DynamicUser has no home; any library cache lands in PrivateTmp
      };
      serviceConfig = {
        ExecStart = "${sttServer}/bin/sb-stt-serve";
        StandardInput = "socket";
        StandardOutput = "socket";
        StandardError = "journal";
        DynamicUser = true;
        # Timeouts nest: this (50 min) < the client's SB_STT_TIMEOUT (52 min) <
        # capture's terminal timeout (60 min, which also covers the download), so
        # the owner always gets the innermost, most specific error.
        # Worst case it guards: 45 min of Creole on the CPU after a CUDA failure.
        RuntimeMaxSec = "50min";
        MemoryMax = "6G";
        # Second to everything else on the box (onnxruntime and CTranslate2 use
        # every core by default).
        CPUWeight = 50;
        Nice = 5;
        # No network at all: audio from strangers never reaches the internet.
        PrivateNetwork = true;
        IPAddressDeny = "any";
        RestrictAddressFamilies = [ "AF_UNIX" ];
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        DevicePolicy = "closed";
        DeviceAllow = [
          "char-nvidiactl"
          "char-nvidia-caps"
          "char-nvidia-frontend"
          "char-nvidia-uvm"
        ];
        PrivateDevices = false; # would hide /dev/nvidia*
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        ProtectClock = true;
        ProtectHostname = true;
        ProtectProc = "invisible";
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" ];
        UMask = "0077";
      };
    };
  };
```

`MemoryDenyWriteExecute` is left off: the CUDA driver may JIT. Try it in Task 13 and keep it only if
CUDA still works.

**Step 2: Build the system.** Same command as Task 9 Step 5. Expected: a store path.

**Step 3: Commit**

```bash
$S/sb-commit.sh "feat(second-brain): socket-activated transcription service" modules/second-brain/stt.nix
```

---

### Task 11: Hermes: voice notes, hooks, reminder cron, tool settings

**Files:**
- Modify: `modules/second-brain/hermes.nix`

**Step 1: Tool settings (the `tools = pkgs.callPackage ...` block).** Remove `SB_WHISPER_MODEL` and its
comment; keep `SB_WHISPER_MAX_SECONDS = "2700";` with the comment "Cap on audio sent to the
transcription service (45 min)"; add `SB_STT_SOCKET = "/run/second-brain/stt.sock";` and
`SB_STT_TIMEOUT = "3120";` (52 min: see the timeout comment in `stt.nix`).

**Step 2: Voice notes.** Replace the `stt` block:

```nix
        # Voice notes go through the same local service as videos (Parakeet,
        # Whisper on the P2000 for other languages). No {language}: Hermes
        # defaults it to "en", which would force Parakeet.
        stt = {
          provider = "local-asr";
          providers.local-asr = {
            type = "command";
            command = "${tools}/bin/sb-transcribe {input_path} --out {output_path}";
            format = "txt";
            timeout = 600;
          };
        };
```

**Step 3: Proposals hook.** Add to `settings`:

```nix
        # Hermes' self-edits to skills become proposals for review
        # (sb-proposals) instead of changes. fail_closed: a broken hook blocks.
        hooks.pre_tool_call = [
          {
            matcher = "skill_manage";
            command = "${tools}/bin/sb-propose-hook";
            timeout = 10;
            fail_closed = true;
          }
        ];
        # The command is ours (Nix), not the agent's: no first-use prompt.
        hooks_auto_accept = true;
```

**Step 4: Sandbox.** The gateway must reach the socket: `/run/second-brain` is not in
`InaccessiblePaths`, and `AF_UNIX` is allowed, so nothing to add. Add a comment line next to
`InaccessiblePaths` ("/run/second-brain/stt.sock stays reachable: voice notes and videos").

**Step 5: Restic.** Remove `"${stateDir}/whisper-models"` from `exclude` (the directory goes away).
Delete the leftover directory later, after acceptance (it is ~480 MB; ask the owner first).

**Step 6: Weekly reminder cron.** Add a oneshot after `hermes-agent` that installs the reminder
script and creates the job once:

```nix
    systemd.services.second-brain-cron = {
      description = "Second-brain Hermes cron jobs";
      wantedBy = [ "multi-user.target" ];
      after = [ "hermes-agent.service" ];
      requires = [ "hermes-agent.service" ];
      environment.HERMES_HOME = hermesHome;
      path = [ hcfg.package ];
      script = ''
        install -D -m 0755 ${pkgs.writeShellScript "proposals-reminder.sh" ''
          exec ${tools}/bin/sb-proposals reminder
        ''} "$HERMES_HOME/scripts/proposals-reminder.sh"
        if ! hermes cron list --all | grep -q 'sb-proposals'; then
          hermes cron create '0 9 * * 6' --name sb-proposals --no-agent \
            --script proposals-reminder.sh --deliver telegram
        fi
      '';
      serviceConfig = sandbox // {
        Type = "oneshot";
        RemainAfterExit = true;
        User = hcfg.user;
        ProtectSystem = "strict";
        ReadWritePaths = [ hcfg.stateDir ];
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };
```

Check: `hcfg.package` is the Hermes module's package option name (`services.hermes-agent.package`);
`hermes cron list --all` prints job names (run it once by hand after deploy to confirm the grep).
Saturday 09:00 is a guess: ask the owner when the reminder should come.

**Step 7: Build the system.** Expected: a store path. Then check the settings Hermes will merge:

```bash
C=.#nixosConfigurations.nixos.config.services.hermes-agent.settings
nix eval --json $C.stt; nix eval --json $C.hooks; nix eval --json $C.hooks_auto_accept
```

Expected: `provider = "local-asr"` with the command; one `pre_tool_call` entry on `skill_manage`;
`true`.

**Step 8: Commit**

```bash
$S/sb-commit.sh "feat(second-brain): voice notes through the local service; skill edits as proposals; weekly reminder" \
  modules/second-brain/hermes.nix
```

---

### Task 12: Capture skill rules

**Files:**
- Modify: `modules/second-brain/skills/capture/SKILL.md` (section 2, Extract)

**Step 1: Edit section 2.**

- "or `3600` for a YouTube video (one without captions is transcribed on the CPU)" → "or `3600` for a
  YouTube video (one without captions is transcribed locally)".
- After "wait for it with the `process` tool (`wait` or `poll`) until it ends before going on, in cron
  runs too." add: "Waiting is silent: send no progress messages. If it is still running after 3
  minutes, you may send one line ("Still transcribing; I'll reply when it's saved.") and nothing more
  until the result."
- After "Relay the error plainly;" add: "for `unusable transcript`, tell the owner the audio could not
  be transcribed usefully and save nothing (no note, no link-only note);".

**Step 2: Check the skill still reads in order** (`sed -n 40,60p` of the file).

**Step 3: Commit**

```bash
$S/sb-commit.sh "fix(second-brain): silent waits; never save an unusable transcript" \
  modules/second-brain/skills/capture/SKILL.md
```

---

### Task 13: Deploy, reboot, acceptance

**Step 1: Pending fixes are in.** `git log --oneline second-brain-v2` must contain `5282373` (undo)
and `0d166a4` (refresh step 9). The working tree has both changes (they were made there first); check
with `git diff second-brain-v2 -- modules/second-brain/tools/second_brain/history.py modules/second-brain/skills/capture/SKILL.md`
→ empty.

**Step 2: Full test suite and system build**, as in Task 0 Step 3 and Task 9 Step 5.

**Step 3: Ask the owner** to run the deploy script (never run it yourself):

`$S/deploy-stt.sh`:

```bash
#!/usr/bin/env bash
# Builds and makes the new system the boot default. Does NOT switch or reboot.
set -euo pipefail
S=/tmp/claude-1000/-home-gaspard-nixos-config/911e34ad-8aa9-4d71-8868-ad915db0e4a4/scratchpad
exec > >(tee "$S/deploy-stt.log") 2>&1
cd /home/gaspard/nixos-config
nixos-rebuild boot --flake .#nixos
echo "== boot default set; reboot when ready (sudo systemctl reboot)"
```

Run as: `sudo bash $S/deploy-stt.sh`. Then the owner reboots when nothing important is running.

**Step 4: After the reboot** (owner sends `/new` in Telegram first):

```bash
nvidia-smi                                   # Quadro P2000, driver 580.x
systemctl status second-brain-stt.socket     # active (listening)
systemctl status ollama                       # active
journalctl -u ollama -b | grep -iE 'vulkan|gpu|device'   # P2000 chosen, not the Intel iGPU
vulkaninfo --summary | grep -E 'deviceName|GPU[0-9]'      # confirm GGML_VK_VISIBLE_DEVICES index
```

If Ollama picked the Intel iGPU, fix the index and redeploy (same script, then a plain restart is
enough: ask the owner).

**Step 5: Acceptance (owner sends; Claude reads logs):**

| # | Send | Expect |
|---|---|---|
| A | English YouTube video without captions | Parakeet, CPU; note saved; at most one "still transcribing" line |
| B | French clip without captions | Parakeet |
| C | The Creole video again (after `undo 72b2111`) | Whisper turbo, `device: cuda`; saved if usable, else "could not be transcribed usefully" and nothing saved |
| D | A voice note (Task 13 test 5 of Phase 1) | Transcript through `sb-transcribe` (journal: `second-brain-stt@`) |
| E | A music or noise clip as a voice note or video | `unusable transcript`; nothing saved |
| F | `undo 9af6c74` (Phase 1 test 6) | Succeeds now |
| G | Ask the bot to change its capture skill | It answers "recorded as proposal #N"; `sb-proposals` lists it |
| H | (no message) a day of normal use | Background self-review lands in `sb-proposals` too; the journal no longer shows `Refusing background curator patch` |

Timings: `journalctl -u 'second-brain-stt@*' -b -o short-precise` (start/stop per request). Record each
request's audio length, engine, device and wall time. For D, also split out the language detection
(Whisper turbo load + detect, logged by the service) from Parakeet: if detection dominates a short
voice note, report it to the owner before changing anything (a smaller detector confuses Creole and
French).

**Step 6: Decide Parakeet's device** from A/B timings and report to the owner. Moving it to the card
is a separate plan (CUDA `onnxruntime` from the pinned nixpkgs, fp32 model files).

**Step 7: Try `MemoryDenyWriteExecute = true`** on `second-brain-stt@`; keep it only if C still runs on
CUDA. Commit if kept.

**Step 8: Record results.** Add an "As run" section to this plan and a Task 13 note to
`docs/plans/2026-12-06-second-brain-phase1.md` (tests 3, 5, 6 now pass or not), update the memory file
`project-knowledge-agent.md` (P2000 on legacy 580, CUDA pin in stt.nix, proposals flow), and commit:

```bash
$S/sb-commit.sh "docs: local transcription as run" \
  docs/plans/2026-12-15-local-transcription-gpu.md docs/plans/2026-12-06-second-brain-phase1.md
```

**Step 9: Cleanup, with the owner's yes:** delete `/var/lib/hermes/second-brain/whisper-models`.

---

## If things go wrong

- **cuDNN refuses sm_61** (C runs on `device: cpu` with a cuDNN error in the journal): pin an older
  `cudnn` in the overlay (`cudaPackages_12_9.cudnn` → the newest release whose support matrix lists
  compute capability 6.1), rebuild, redeploy. Nothing else is affected meanwhile.
- **The server doesn't boot properly:** previous generation in the boot menu (screen and keyboard), or
  `sudo nixos-rebuild switch --rollback` over SSH.
- **Hermes ignores the command STT provider** (voice notes still use faster-whisper `small`): check
  `stt.provider` in the live `config.yaml` (Hermes deep-merges settings into the existing file), and
  `hermes doctor` / the gateway log for "No STT provider".

## Known limits (accepted)

- **The proposal hook guards `skill_manage` only.** Hermes' background review can only use
  `skill_manage`, so self-improvement is fully covered. The main agent could still write
  `~/.hermes/skills/` with `write_file` or the terminal (it is under `HERMES_WRITE_SAFE_ROOT`), and
  could edit `proposals.jsonl` itself. Closing that means making those paths read-only in the gateway
  unit; first check Hermes doesn't need to write its skills directory at startup.
- **Hermes' hook dispatch fails open on its own errors** (`model_tools._pre_dispatch_guards` logs and
  continues). `fail_closed` covers our script failing or timing out, not a bug in Hermes' dispatcher.
- **Two Whisper requests at once** (the socket allows two connections) can run out of the card's
  5 GB next to Ollama; the second falls back to the CPU.
- **The garbage check is a heuristic.** A real but very sparse or repetitive video (a counting drill)
  could be refused; the thresholds are deliberately loose and calibrated in Task 1 Step 0.

## As built (2026-12-15, before deploy)

Commits on `second-brain-v2`: 52d07f0 … 8d0a96f. 486 tests pass (also inside the Nix build). The
server built on the pinned nixpkgs (C++ ctranslate2 with CUDA 12.9, sm_61) and passed an offline CPU smoke
test under `unshare -rn`: Parakeet for English, Whisper turbo falling back to the CPU (no driver yet).

Changes from the plan, all from reviews against the real code:

- **Pin:** nixpkgs `0bb82723` (the flake's root input is `nixpkgs_8`; `.nodes.nixpkgs` is another input's).
- **No cuDNN:** cuDNN ≥ 9.12 needs sm_75, and ctranslate2 ≥ 4.5 dropped cuDNN 8. ctranslate2 ≥ 4.6.3
  runs Conv1D without it (im2col + GEMM).
- **Whisper model repo** moved: `mobiuslabsgmbh/…` redirects to `dropbox-dash/faster-whisper-large-v3-turbo`.
- **Routing:** a hint neither engine knows (`iw`, `fil`, `nb`, `und`…) is ignored, so detection runs
  (Whisper raises on unknown codes). The garbage retry is skipped when the hint and the detected
  language are both Parakeet languages (same run twice).
- **Detection** uses faster-whisper's VAD within the first 10 min (a video opening with music is
  detected from its speech); with no speech at all, the first 30 s without VAD.
- **Server hardening:** ffmpeg stops at the cap + 1 s (`-t`); the reply is ASCII JSON; the reply goes
  to a private copy of fd 1 and fd 1 points at the journal (native code printing to stdout can't
  corrupt it). `too_long` reads "audio is over the N-min cap".
- **Client:** an early refusal (the server replies and closes while we still send) is read and
  reported, not "Broken pipe". Final refusals (`unusable`, `too_long`) raise `stt_client.Refused`.
- **Proposals hook:** Hermes calls `skill_manage` as `{"operations": [...]}` and the tool has no read
  actions, so the hook records and blocks **every** `skill_manage` call, whatever its shape (skill and
  action are read from `operations[*]` for display). A crash in the hook prints a block directive and
  exits 2: Hermes fails open on exit 1 even with `fail_closed`. The log skips torn lines, ids are
  max + 1, `sb-proposals` refuses to run as another user than the state directory's owner, and a repeat
  of a decided proposal says so.
- **Voice notes:** `sb-transcribe` writes `[Voice note not transcribed: <reason>]` and exits 0 for final
  refusals, because on a non-zero exit Hermes re-transcribes with its own CPU Whisper (`stt.local`, kept
  as the fallback when the service is down). STT command timeout 3300 s (Hermes' timeout only resets on
  output). The capture skill says what to do with that note.
- **Ollama:** no `GGML_VK_VISIBLE_DEVICES`: Mesa lists the boot-VGA iGPU as device 0, and Ollama
  already skips Vulkan iGPUs.
- **Units:** `CollectMode=inactive-or-failed`; the cron oneshot has no network and lists jobs before
  grepping (a failed list can't create a duplicate).
- **Boot (found in review, not part of this plan):** nixpkgs' 6.18.64 signs modules with per-build keys
  that only reach the kernel through `rebuildImage`; with `module.sig_enforce=1` and
  `lockdown=integrity` the stock image refuses every module (dm_crypt, nvme), so every boot entry
  (gens 238-242) was unbootable. Both parameters are dropped (they were inert on 6.18.33). Re-enabling
  them needs a re-imaged kernel carrying the certificates, NVIDIA's included.
- **Calibration (Task 1 Step 0, run by the owner):** saved transcripts measure 130-245 wpm and
  0.93-0.98 distinct trigrams; test 3's garbled Creole one 130 wpm, 0.98. Thresholds kept (5, 0.2):
  the check catches silence and loops, not fluent garbage; better routing fixes test 3.
- **Known limit added:** a third concurrent request is dropped by systemd (`MaxConnections=2`); the
  client reports "service failed" or "stopped without a reply".

## As run (2026-12-15/16, gen 243, kernel 6.18.64)

Deployed with `switch-to-configuration boot` (root's `nixos-rebuild` failed on the `github:stablyai/orca`
input's 404; the toplevel was built as gaspard) and a reboot. After boot: the P2000 on driver 580.196.07
with persistence on; Ollama on Vulkan picks the "Quadro P2000" (5.2 GiB) and drops the Intel iGPU; the
socket is `root:hermes 0660`; no failed units; `sb-proposals` cron job next on Saturday 09:00.

Acceptance (messages typed into Telegram Web by an agent on the owner's laptop; voice note by the owner):

| # | Result | Service (journal) |
|---|---|---|
| A | Not run as such: every English video tried had YouTube auto-captions, which the capture uses first. Same path as B. | Engine checked directly (below) |
| B | `WA9qtuldq6Y` (3.6 min, no captions, no listed language) → "no usable transcript", nothing saved. Correct: the audio has **no speech** (Silero: 0 s of 217 s); it is music under on-screen text. This was test E in effect. | detected `en` in 3.5 s on cuda (Whisper's guess on music), Parakeet, refused as unusable; 7.6 s |
| C | `undo 72b2111`, then the Creole video (6.4 min, no listed language) → saved with a coherent summary (Wani Poulin on business ideas for young Haitians); before, the transcript was garbage | detected `ht` in 4.6 s on cuda, Whisper turbo; 41.8 s wall (≈ 9× real time), 2 GB peak |
| D | Voice note → line under `## Quick Captures`, transcribed correctly | detected `en` in 5.6 s on cuda (cold: 4.3 GB read from disk), Parakeet; 13.2 s wall, 3.3 GB peak |
| E | See B | |
| F | `undo 9af6c74` → succeeds (refused on 2026-12-14) | |
| G | "change your capture skill…" → "recorded as proposal #2"; skill unchanged | hook: 0.29 s |
| H | Proposal #1 came from the background self-review, 7 s after C's capture, unprompted; no `Refusing background curator patch` | hook: 0.30 s |

Parakeet on real speech (the deployed server binary on a private socket, run as gaspard, no hint):
French 3.1 min in 29 s, English 5.2 min in 56 s (detection on the card included), ≈ 6× real time on
the CPU. **Decision (Step 6): Parakeet stays on the CPU**; a 45-min video takes about 8 min.

Detection dominates a short voice note (5.6 of 13.2 s, most of it loading Whisper turbo after the page
cache dropped it overnight). Kept on purpose (a smaller detector confuses Creole and French); reported to
the owner, nothing changed.

Found along the way, all fixed on 2026-12-16 (switch to `81g4hyq…`, commits 0542d9d, 9e943f3 and the
MemoryDenyWriteExecute one):
- `/new` asked for confirmation every time ("Always approve" can't be saved: Hermes' `config.yaml` is
  Nix-generated): `approvals.destructive_slash_confirm = false` (also covers `/clear`, `/reset`, `/undo`).
- A title ending in a period gave `Konsèy..md`: the skill now drops a trailing `.`.
- With no speech at all the service ran Parakeet and let the garbage check refuse: now a clip of
  10 min or less with no speech is refused ("no speech in the audio") before Whisper loads. Longer
  files go on as before (speech may start after the detection window). A YouTube hint skips detection,
  so a hinted music video still goes through Parakeet and the garbage check.
- **Step 7:** `MemoryDenyWriteExecute = true` kept. One request through the sandboxed service as
  `hermes`: `detected fr in 6.0 s on cuda`, 33.9 s wall. ctranslate2 carries sm_61 code, so the
  driver's PTX JIT (which needs W+X memory) never runs.
- **Step 9:** `/var/lib/hermes/second-brain/whisper-models` deleted by the owner's root script.
- **Unrelated, same switch:** the `orca` flake input pinned a PR commit that a force-push removed (the
  404 that broke root's `nixos-rebuild`). It now follows the PR's branch,
  `github:dcieslak19973/orca?ref=dcieslak19973/nix-flake` (same build; `flake.nix` and `flake.lock`
  left uncommitted with the owner's other changes there).
