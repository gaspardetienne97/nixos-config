import io
import json
import subprocess
import sys
import types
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
    """Replace ffmpeg: write a silent 16 kHz mono WAV of `seconds` length, cut at
    max_seconds + 1 like the real one's -t."""
    state = {"seconds": 90.0, "fail": None}

    def to_wav(src, dst, max_seconds):
        if state["fail"]:
            raise stt_server.Failure("bad_audio", state["fail"])
        assert Path(src).read_bytes() == b"AUDIO"
        with wave.open(str(dst), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\0\0" * int(16000 * min(state["seconds"], max_seconds + 1)))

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


def test_an_unknown_hint_is_ignored(fake_wav):
    # YouTube's "iw" (Hebrew's old code) would make Whisper raise.
    e = FakeEngines(detected="he")
    got = _serve(e, language="iw")
    assert e.calls == ["detect", ("whisper", "he")] and got["language"] == "he"


def test_a_wrong_hint_between_parakeet_languages_is_not_retried(fake_wav):
    # Parakeet takes no language: a second run would see the same input.
    e = FakeEngines(detected="de", parakeet=LOOP)
    got = _serve(e, language="pt")
    assert e.calls == ["parakeet", "detect"] and got["error"] == "unusable"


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
    assert got == {"ok": False, "error": "too_long", "detail": "audio is over the 1-min cap"}
    assert e.calls == []


@pytest.mark.parametrize(
    ("header", "audio", "words"),
    [(b"", b"", "missing header line"), (b'{"v": 1', b"", "missing header line"),
     (b"x" * stt.MAX_HEADER_BYTES, b"AUDIO", "header line too long"),
     (b"not json\n", b"AUDIO", "unreadable header"), (stt.encode_header(None, 60), b"", "no audio")],
    ids=["empty", "unfinished", "overlong", "not-json", "no-audio"],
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


def test_a_crash_with_an_unencodable_message_is_one_json_line(fake_wav):
    class Broken(FakeEngines):
        def parakeet(self, wav):
            raise RuntimeError("bad \udcff byte")

    got = _serve(Broken())
    assert got["error"] == "internal" and got["detail"] == "RuntimeError: bad \udcff byte"


def _ffmpeg_as(monkeypatch, script):
    """Run `script` (Python) in ffmpeg's place; return the ffmpeg command it replaced."""
    seen = []
    real_run = subprocess.run

    def run(cmd, **kw):
        seen.append(cmd)
        return real_run([sys.executable, "-c", script], **kw)

    monkeypatch.setattr(stt_server.subprocess, "run", run)
    return seen


def test_ffmpeg_output_is_cut_just_past_the_cap(monkeypatch, tmp_path):
    seen = _ffmpeg_as(monkeypatch, "pass")
    stt_server._to_wav(tmp_path / "audio", tmp_path / "audio.wav", 2700)
    cmd = seen[0]
    assert cmd[cmd.index("-t") + 1] == "2701" and cmd.index("-i") < cmd.index("-t") < len(cmd) - 1


def test_undecodable_ffmpeg_errors_are_bad_audio(monkeypatch, tmp_path):
    _ffmpeg_as(monkeypatch, "import sys; sys.stderr.buffer.write(b'bad \\xff data\\n'); sys.exit(1)")
    with pytest.raises(stt_server.Failure) as err:
        stt_server._to_wav(tmp_path / "audio", tmp_path / "audio.wav", 60)
    assert err.value.error == "bad_audio" and err.value.detail == "bad \ufffd data"


def test_audio_over_the_byte_limit(fake_wav, monkeypatch):
    monkeypatch.setattr(stt_server, "MAX_AUDIO_BYTES", 3)
    got = _serve(FakeEngines())
    assert got["error"] == "bad_request" and "over 0 MB" in got["detail"]


@pytest.fixture
def server_cfg(tmp_path):
    return stt_server.ServerConfig(
        parakeet_dir=tmp_path / "parakeet", vad_dir=tmp_path / "vad", whisper_dir=tmp_path / "whisper"
    )


class Made(list):
    """The models made, and (as .detected) what detect_language saw."""


def _fake_faster_whisper(monkeypatch, fail_on_cuda=None, speech=True, seconds=1200):
    made, detected = Made(), []

    class WhisperModel:
        def __init__(self, path, device, compute_type):
            made.append((path, device, compute_type))
            if device == "cuda" and fail_on_cuda == "load":
                raise RuntimeError("CUDA driver version is insufficient")
            self.device = device

        def detect_language(self, audio, vad_filter=False):
            detected.append((len(audio), vad_filter))
            return "ht", 0.9, [("ht", 0.9)]

        def transcribe(self, path, language=None, vad_filter=False):
            assert vad_filter is True

            def segments():
                if self.device == "cuda" and fail_on_cuda == "run":
                    raise RuntimeError("CUDA failed with error out of memory")
                yield types.SimpleNamespace(start=0.0, text=" bonjou ")
                yield types.SimpleNamespace(start=2.5, text="  ")

            return segments(), types.SimpleNamespace(language=language or "ht")

    # One "sample" per second (SAMPLE_RATE is patched to 1), 20 minutes of them by default.
    monkeypatch.setattr(stt_server, "SAMPLE_RATE", 1)
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=WhisperModel, decode_audio=lambda path, sampling_rate: list(range(seconds))),
    )
    timestamps = [{"start": 0, "end": 5}] if speech else []
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", types.SimpleNamespace(get_speech_timestamps=lambda audio: timestamps))
    made.detected = detected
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


def test_detect_language_uses_speech_in_the_first_10_minutes(monkeypatch, server_cfg, tmp_path):
    made = _fake_faster_whisper(monkeypatch)
    assert stt_server.RealEngines(server_cfg).detect_language(tmp_path / "a.wav") == "ht"
    assert made.detected == [(600, True)]


def test_detect_language_without_speech_uses_the_first_30_seconds(monkeypatch, server_cfg, tmp_path):
    made = _fake_faster_whisper(monkeypatch, speech=False)
    assert stt_server.RealEngines(server_cfg).detect_language(tmp_path / "a.wav") == "ht"
    assert made.detected == [(30, False)]


def test_a_clip_without_any_speech_is_refused_before_loading_whisper(monkeypatch, server_cfg, tmp_path):
    # The detection window covers all of it (5 min < 10): nothing to transcribe.
    made = _fake_faster_whisper(monkeypatch, speech=False, seconds=300)
    with pytest.raises(stt_server.Failure) as err:
        stt_server.RealEngines(server_cfg).detect_language(tmp_path / "a.wav")
    assert (err.value.error, err.value.detail) == ("unusable", "no speech in the audio")
    assert made == []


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
