import json
import subprocess
import sys
from pathlib import Path

import pytest
import requests

from second_brain import youtube
from second_brain.common import INVALID, RATE_LIMITED, ToolError

VID = "fE0W9UGzZzk"
WATCH = f"https://www.youtube.com/watch?v={VID}"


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


def _api_raising(err):
    class Api:
        def fetch(self, vid, languages):
            raise err

    return Api


@pytest.mark.parametrize(
    "err",
    [youtube.IpBlocked(VID), youtube.RequestBlocked(VID), youtube.PoTokenRequired(VID)],
)
def test_transcript_api_block_means_rate_limited(monkeypatch, err):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))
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
        youtube.YouTubeRequestFailed(VID, requests.HTTPError("500 Server Error: Internal Server Error for url: x")),
        requests.ConnectionError("connection reset"),
    ],
)
def test_missing_or_failed_transcript_returns_none(monkeypatch, err):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", _api_raising(err))
    assert youtube.api_transcript(VID) is None


@pytest.mark.parametrize(
    ("err", "words"),
    [
        (youtube.VideoUnavailable(VID), "unavailable"),
        (youtube.AgeRestricted(VID), "age-restricted"),
        (youtube.VideoUnplayable(VID, "Private video", []), "Private video"),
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


def test_api_transcript_keeps_non_empty_snippets(monkeypatch):
    class Snippet:
        def __init__(self, start, text):
            self.start, self.text = start, text

    class Ok:
        def fetch(self, vid, languages):
            assert vid == VID and languages == youtube.LANGS
            return type("Fetched", (), {"snippets": [Snippet(0.0, " hi "), Snippet(1.0, "  ")]})()

    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", Ok)
    assert youtube.api_transcript(VID) == [youtube.Cue(0.0, "hi")]


def test_ytdlp_429_means_rate_limited(monkeypatch):
    def boom(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="ERROR: HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(youtube.subprocess, "run", boom)
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("--dump-single-json", "u")
    assert e.value.code == RATE_LIMITED


@pytest.mark.parametrize(
    "stderr",
    [
        "ERROR: [youtube] x: sign in to CONFIRM you're NOT A BOT",
        "WARNING: Rate-Limit reached",
        "ERROR: the current session has been rate limited by YouTube",
        "ERROR: http error 429: too many requests",
    ],
)
def test_ytdlp_throttling_markers_ignore_case(monkeypatch, stderr):
    def boom(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=stderr)

    monkeypatch.setattr(youtube.subprocess, "run", boom)
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("u")
    assert e.value.code == RATE_LIMITED


def test_ytdlp_other_failure_is_plain_error(monkeypatch):
    def boom(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="a\nb\nERROR: Unsupported URL\n")

    monkeypatch.setattr(youtube.subprocess, "run", boom)
    with pytest.raises(ToolError) as e:
        youtube.run_ytdlp("u")
    assert e.value.code == 1 and "Unsupported URL" in str(e.value)


def test_falls_back_to_a_single_ytdlp_caption_track(monkeypatch, cfg):
    calls = []

    def fake_ytdlp(*args):
        calls.append(args)
        if "--dump-single-json" in args:
            return json.dumps(
                {"title": "T", "duration": 60, "chapters": [], "automatic_captions": {"en-orig": [], "en": []}}
            )
        out = args[args.index("-o") + 1].replace("%(ext)s", "en.srt")
        Path(out).write_text("1\n00:00:01,000 --> 00:00:02,000\nhello world\n")
        return ""

    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", fake_ytdlp)
    got = youtube.extract_video(f"https://youtu.be/{VID}", cfg)
    assert got["meta"]["captions"] == "yt-dlp"
    assert got["meta"]["source_url"] == WATCH
    assert "hello world" in got["text"]
    sub_call = calls[1]
    assert sub_call[sub_call.index("--sub-langs") + 1] == "en"
    assert len(calls) == 2


def test_prefers_the_transcript_api(monkeypatch, cfg):
    monkeypatch.setattr(youtube, "api_transcript", lambda vid: [youtube.Cue(0.0, "from the api")])
    monkeypatch.setattr(
        youtube, "run_ytdlp", lambda *a: json.dumps({"title": "T", "chapters": [{"start_time": 0, "title": "Intro"}]})
    )
    got = youtube.extract_video(f"https://youtu.be/{VID}", cfg)
    assert got["meta"]["captions"] == "youtube-transcript-api"
    assert "from the api" in got["text"] and got["meta"]["chapters"] == [{"start": 0.0, "title": "Intro"}]


def test_ytdlp_gets_only_the_canonical_url_after_double_dash(monkeypatch, cfg):
    calls = []

    def fake_ytdlp(*args):
        calls.append(args)
        if "--dump-single-json" in args:
            return json.dumps({"title": "T", "automatic_captions": {"en": []}})
        out = args[args.index("-o") + 1].replace("%(ext)s", "en.srt")
        Path(out).write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
        return ""

    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", fake_ytdlp)
    youtube.extract_video(f"https://youtu.be/{VID}?list=PLabcdefghijkl&index=3", cfg)
    assert len(calls) == 2
    for args in calls:
        assert args[-2:] == ("--", WATCH)
        assert not any("list=" in a or "youtu.be" in a for a in args)


def test_run_ytdlp_disables_playlists(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr(youtube.subprocess, "run", fake_run)
    assert youtube.run_ytdlp("--", WATCH) == "{}"
    assert seen["cmd"][0] == "yt-dlp" and "--no-playlist" in seen["cmd"]


def test_no_captions_over_the_cap_refuses_before_downloading_audio(monkeypatch, cfg):
    calls = []

    def fake_ytdlp(*args):
        calls.append(args)
        return json.dumps({"title": "T", "duration": 3600, "subtitles": {}, "automatic_captions": {"fr": []}})

    monkeypatch.setattr(youtube, "api_transcript", lambda vid: None)
    monkeypatch.setattr(youtube, "run_ytdlp", fake_ytdlp)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # importing it would raise ImportError
    with pytest.raises(ToolError) as e:
        youtube.extract_video(WATCH, cfg)
    assert "cap" in str(e.value) and "60 min" in str(e.value)
    assert len(calls) == 1  # metadata only: no caption track, no audio download
