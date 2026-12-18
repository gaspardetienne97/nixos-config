import json
import signal
import subprocess
import types
from pathlib import Path
from typing import ClassVar

import pytest
import requests

from second_brain import youtube
from second_brain.common import INVALID, RATE_LIMITED, ToolError

VID = "fE0W9UGzZzk"
WATCH = f"https://www.youtube.com/watch?v={VID}"
SRT = "1\n00:00:01,000 --> 00:00:02,000\nhello world\n"


# --- video IDs ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VID}&t=30",
        f"https://youtu.be/{VID}",
        f"https://youtube.com/shorts/{VID}",
        f"https://m.youtube.com/watch?feature=share&v={VID}",
        f"https://www.youtube.com/live/{VID}?si=x",
        f"https://youtu.be/{VID}?list=PLabcdefghijkl",
    ],
)
def test_video_id(url):
    assert youtube.video_id(url) == VID


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={VID}X",  # 12 chars: not a truncatable ID
        "https://www.youtube.com/",
    ],
)
def test_bad_video_id_is_invalid(url):
    with pytest.raises(ToolError) as e:
        youtube.video_id(url)
    assert e.value.code == INVALID


# --- youtube-transcript-api ---------------------------------------------------


class FakeTranscript:
    def __init__(self, code, generated, *texts):
        self.language_code, self.is_generated = code, generated
        self.texts = texts or (f"spoken in {code}",)

    def fetch(self):
        snippets = [types.SimpleNamespace(start=float(i), text=t) for i, t in enumerate(self.texts)]
        return types.SimpleNamespace(snippets=snippets, language_code=self.language_code)


class FakeList:
    def __init__(self, *transcripts):
        self.transcripts = transcripts

    def __iter__(self):  # like the library: manual ones first
        return iter(sorted(self.transcripts, key=lambda t: t.is_generated))

    def find_transcript(self, codes):
        for code in codes:
            for t in self:
                if t.language_code == code:
                    return t
        raise youtube.NoTranscriptFound(VID, codes, self)


def _api_listing(*transcripts):
    class Api:
        def list(self, vid):
            assert vid == VID
            return FakeList(*transcripts)

    return Api


def _api_raising(err):
    class Api:
        def list(self, vid):
            raise err

    return Api


def _transcript_raising(err):
    t = FakeTranscript("en", True)
    t.fetch = lambda: (_ for _ in ()).throw(err)
    return _api_listing(t)


@pytest.mark.parametrize("err", [youtube.IpBlocked(VID), youtube.RequestBlocked(VID)])
def test_transcript_api_block_means_rate_limited(monkeypatch, err):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))
    with pytest.raises(ToolError) as e:
        youtube.api_transcript(VID)
    assert e.value.code == RATE_LIMITED


def test_blocked_transcript_download_means_rate_limited(monkeypatch):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _transcript_raising(youtube.IpBlocked(VID)))
    with pytest.raises(ToolError) as e:
        youtube.api_transcript(VID)
    assert e.value.code == RATE_LIMITED


def test_transcript_api_http_429_means_rate_limited(monkeypatch):
    http = requests.HTTPError("429 Client Error: Too Many Requests for url: https://www.youtube.com/watch")
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(youtube.YouTubeRequestFailed(VID, http)))
    with pytest.raises(ToolError) as e:
        youtube.api_transcript(VID)
    assert e.value.code == RATE_LIMITED


@pytest.mark.parametrize(
    "err",
    [
        youtube.TranscriptsDisabled(VID),
        youtube.PoTokenRequired(VID),  # yt-dlp can still get the captions
        youtube.YouTubeRequestFailed(VID, requests.HTTPError("500 Server Error: Internal Server Error for url: x")),
        youtube.YouTubeRequestFailed(
            VID, requests.HTTPError("500 Server Error: Internal Server Error for url: https://x/api/timedtext?n=429")
        ),
        requests.ConnectionError("connection reset"),
    ],
)
def test_missing_or_failed_transcript_returns_none(monkeypatch, err):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))
    assert youtube.api_transcript(VID) is None


def test_po_token_on_the_transcript_download_falls_back(monkeypatch):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _transcript_raising(youtube.PoTokenRequired(VID)))
    assert youtube.api_transcript(VID) is None


def test_bot_check_reported_as_unplayable_means_rate_limited(monkeypatch):
    err = youtube.VideoUnplayable(VID, "Sign in to confirm you’re not a bot", [])
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))
    with pytest.raises(ToolError) as e:
        youtube.api_transcript(VID)
    assert e.value.code == RATE_LIMITED


@pytest.mark.parametrize(
    ("err", "words"),
    [
        (youtube.VideoUnavailable(VID), "unavailable"),
        (youtube.AgeRestricted(VID), "age-restricted"),
        (youtube.VideoUnplayable(VID, "Private video", []), "Private video"),
        (youtube.VideoUnplayable(VID, None, []), "unplayable"),
    ],
)
def test_unwatchable_video_fails_without_calling_ytdlp(monkeypatch, cfg, err, words):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))

    def no_ytdlp(*args):
        raise AssertionError("yt-dlp must not run for a video that cannot be watched")

    monkeypatch.setattr(youtube, "run_ytdlp", no_ytdlp)
    with pytest.raises(ToolError) as e:
        youtube.extract_video(f"https://youtu.be/{VID}", cfg)
    assert e.value.code == 1
    assert words in str(e.value)


def test_api_prefers_english(monkeypatch):
    api = _api_listing(FakeTranscript("de", False), FakeTranscript("en", True, " hi ", "  "))
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", api)
    assert youtube.api_transcript(VID) == ([youtube.Cue(0.0, "hi")], "en")


@pytest.mark.parametrize(
    ("transcripts", "picked"),
    [
        # A French video: the generated track tells us the spoken language.
        ((FakeTranscript("es", False), FakeTranscript("fr", True)), ("fr", True)),
        ((FakeTranscript("es", False), FakeTranscript("fr", False), FakeTranscript("fr", True)), ("fr", False)),
        # No generated track: the original is unknown, any manual one will do.
        ((FakeTranscript("de", False), FakeTranscript("es", False)), ("de", False)),
    ],
)
def test_api_without_english_prefers_the_spoken_language(monkeypatch, transcripts, picked):
    fetched = []
    for t in transcripts:
        t.fetch = (lambda t=t, f=t.fetch: fetched.append((t.language_code, t.is_generated)) or f())
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_listing(*transcripts))
    _, lang = youtube.api_transcript(VID)
    assert fetched == [picked] and lang == picked[0]


def test_api_without_english_takes_the_generated_original(monkeypatch):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_listing(FakeTranscript("fr", True)))
    assert youtube.api_transcript(VID) == ([youtube.Cue(0.0, "spoken in fr")], "fr")


def test_api_with_no_transcripts_at_all_returns_none(monkeypatch):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_listing())
    assert youtube.api_transcript(VID) is None


# --- choosing a yt-dlp caption track -----------------------------------------


@pytest.mark.parametrize(
    ("info", "lang"),
    [
        ({"subtitles": {"fr": [], "en-GB": []}, "automatic_captions": {"en": []}}, "en-GB"),
        ({"subtitles": {"live_chat": [], "fr": []}, "automatic_captions": {"en": []}}, "fr"),
        ({"automatic_captions": {"en": [], "fr": [], "fr-orig": []}}, "fr-orig"),  # not the machine translation
        # A French video: a third-language manual track loses to the original auto captions...
        ({"subtitles": {"es": []}, "automatic_captions": {"en": [], "fr-orig": []}}, "fr-orig"),
        # ...but a manual track in the spoken language beats them.
        ({"subtitles": {"es": [], "fr": []}, "automatic_captions": {"en": [], "fr-orig": []}}, "fr"),
        ({"subtitles": {"es": []}, "automatic_captions": {"en": []}}, "es"),  # original unknown
        ({"automatic_captions": {"de": [], "en": []}}, "en"),
        ({"subtitles": {"live_chat": []}, "automatic_captions": {"de": []}}, None),
        ({}, None),
    ],
)
def test_pick_lang(info, lang):
    assert youtube._pick_lang(info) == lang


# --- running yt-dlp -----------------------------------------------------------


class FakePopen:
    instances: ClassVar[list["FakePopen"]] = []
    returncode_to_give = 0
    stdout_to_give = ""
    stderr_to_give = ""
    hang = False

    def __init__(self, cmd, **kwargs):
        self.cmd, self.kwargs, self.pid = cmd, kwargs, 4242
        self.returncode = None
        self.waited = False
        type(self).instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def communicate(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired(self.cmd, timeout)
        self.returncode = self.returncode_to_give
        return self.stdout_to_give, self.stderr_to_give

    def wait(self, timeout=None):
        self.waited = True
        self.returncode = -9
        return self.returncode


@pytest.fixture
def popen(monkeypatch):
    class P(FakePopen):
        instances: ClassVar[list[FakePopen]] = []

    monkeypatch.setattr(youtube.subprocess, "Popen", P)
    return P


def test_ytdlp_429_means_rate_limited(popen):
    popen.returncode_to_give, popen.stderr_to_give = 1, "ERROR: HTTP Error 429: Too Many Requests"
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("--dump-single-json", "u")
    assert e.value.code == RATE_LIMITED


@pytest.mark.parametrize(
    "stderr",
    [
        "ERROR: [youtube] x: Sign in to confirm you're NOT A BOT",
        "ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies",
        "WARNING: Rate-Limit reached",
        "ERROR: the current session has been rate limited by YouTube",
        "ERROR: http error 429: too many requests",
    ],
)
def test_ytdlp_throttling_markers_ignore_case(popen, stderr):
    popen.returncode_to_give, popen.stderr_to_give = 1, stderr
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("u")
    assert e.value.code == RATE_LIMITED


@pytest.mark.parametrize(
    "stderr",
    [
        "a\nb\nERROR: Unsupported URL\n",
        "ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.",
    ],
)
def test_ytdlp_other_failure_is_plain_error(popen, stderr):
    popen.returncode_to_give, popen.stderr_to_give = 1, stderr
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("u")
    assert e.value.code == 1 and "yt-dlp failed" in str(e.value)


def test_run_ytdlp_ignores_config_and_plugins_and_playlists(popen):
    popen.stdout_to_give = "{}"
    assert youtube.run_ytdlp("--", WATCH) == "{}"
    (proc,) = popen.instances
    assert proc.cmd[0] == "yt-dlp"
    assert {"--ignore-config", "--no-plugin-dirs", "--no-playlist"} <= set(proc.cmd)
    assert proc.cmd[-2:] == ["--", WATCH]
    assert proc.kwargs["start_new_session"] is True


def test_run_ytdlp_timeout_kills_the_process_group(popen, monkeypatch):
    killed = []
    monkeypatch.setattr(youtube.os, "killpg", lambda pid, sig: killed.append((pid, sig)))
    popen.hang = True
    with pytest.raises(ToolError, match="timed out"):
        youtube.run_ytdlp("u")
    assert killed == [(4242, signal.SIGKILL)]
    assert popen.instances[0].waited


# --- extract_video ------------------------------------------------------------


def _ytdlp_faking(info, calls, srt=SRT):
    def fake_ytdlp(*args):
        calls.append(args)
        if "--dump-single-json" in args:
            return json.dumps(info)
        out = args[args.index("-o") + 1]
        if "--sub-langs" in args:
            Path(out.replace("%(ext)s", f"{args[args.index('--sub-langs') + 1]}.srt")).write_text(srt)
        else:
            Path(out.replace("%(ext)s", "m4a")).write_bytes(b"audio")
        return ""

    return fake_ytdlp


def test_falls_back_to_a_single_ytdlp_caption_track(monkeypatch, cfg):
    calls = []
    info = {"title": "T", "duration": 60, "chapters": [], "automatic_captions": {"en-orig": [], "en": []}}
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking(info, calls))
    got = youtube.extract_video(f"https://youtu.be/{VID}", cfg)
    assert got["meta"]["captions"] == "yt-dlp"
    assert got["meta"]["caption_language"] == "en"
    assert got["meta"]["source_url"] == WATCH
    assert "hello world" in got["text"]
    sub_call = calls[1]
    assert sub_call[sub_call.index("--sub-langs") + 1] == "en-orig"
    assert len(calls) == 2


def test_ytdlp_captions_are_deduplicated_as_rolling(monkeypatch, cfg):
    rolling = "1\n00:00:00,000 --> 00:00:01,000\nso we\n\n2\n00:00:01,000 --> 00:00:02,000\nso we\nbegin\n"
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking({"title": "T", "subtitles": {"en": []}}, [], rolling))
    assert youtube.extract_video(WATCH, cfg)["text"] == "[00:00] so we begin"


def test_prefers_the_transcript_api(monkeypatch, cfg):
    cues = [youtube.Cue(0.0, "so"), youtube.Cue(1.0, "so from the api")]
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: (cues, "fr"))
    monkeypatch.setattr(
        youtube, "run_ytdlp", lambda *a: json.dumps({"title": "T", "chapters": [{"start_time": 0, "title": "Intro"}]})
    )
    got = youtube.extract_video(f"https://youtu.be/{VID}", cfg)
    assert got["meta"]["captions"] == "youtube-transcript-api"
    assert got["meta"]["caption_language"] == "fr"
    assert got["text"] == "## Intro\n\n[00:00] so so from the api"  # not rolling: nothing dropped
    assert got["meta"]["chapters"] == [{"start": 0.0, "title": "Intro"}]
    assert got["meta"]["video_id"] == VID


def test_meta_chapters_match_the_headings(monkeypatch, cfg):
    cues = [youtube.Cue(0.0, "a"), youtube.Cue(10.0, "b")]
    chapters = [{"start_time": 10, "title": ""}, {"start_time": 0, "title": " Intro\n"}]
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: (cues, "en"))
    monkeypatch.setattr(youtube, "run_ytdlp", lambda *a: json.dumps({"title": "T", "chapters": chapters}))
    got = youtube.extract_video(WATCH, cfg)
    assert got["meta"]["chapters"] == [{"start": 0.0, "title": "Intro"}, {"start": 10.0, "title": "Chapter 2"}]
    assert got["text"] == "## Intro\n\n[00:00] a\n\n## Chapter 2\n\n[00:10] b"


def test_ytdlp_gets_only_the_canonical_url_after_double_dash(monkeypatch, cfg):
    calls = []
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking({"title": "T", "automatic_captions": {"en": []}}, calls))
    youtube.extract_video(f"https://youtu.be/{VID}?list=PLabcdefghijkl&index=3", cfg)
    assert len(calls) == 2
    for args in calls:
        assert args[-2:] == ("--", WATCH)
        assert not any("list=" in a or "youtu.be" in a for a in args)


@pytest.mark.parametrize("out", ["", "not json", "null", "[]"])
def test_unusable_metadata_is_an_error(monkeypatch, cfg, out):
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: ([youtube.Cue(0.0, "hi")], "en"))
    monkeypatch.setattr(youtube, "run_ytdlp", lambda *a: out)
    with pytest.raises(ToolError, match="no metadata") as e:
        youtube.extract_video(WATCH, cfg)
    assert e.value.code == 1


# --- whisper ------------------------------------------------------------------


@pytest.fixture
def no_whisper(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the transcription service must not be called")

    monkeypatch.setattr(youtube.stt_client, "transcribe", refuse)


@pytest.mark.parametrize(
    ("info", "words"),
    [
        ({"duration": 3600}, "60 min is over the 1-min transcription cap"),
        ({"is_live": True}, "live stream"),
        ({"live_status": "is_live", "duration": 30}, "live stream"),
        ({"live_status": "is_upcoming"}, "live stream"),
        ({"live_status": "post_live", "duration": 30}, "live stream"),
        ({}, "length unknown"),
        ({"duration": 0}, "length unknown"),
    ],
)
def test_no_captions_refuses_before_downloading_audio(monkeypatch, cfg, no_whisper, info, words):
    calls = []
    info = {"title": "T", "subtitles": {}, "automatic_captions": {"fr": []}, **info}
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", _ytdlp_faking(info, calls))
    with pytest.raises(ToolError) as e:
        youtube.extract_video(WATCH, cfg)
    assert e.value.code == 1 and words in str(e.value)
    assert len(calls) == 1  # metadata only: no caption track, no audio download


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
