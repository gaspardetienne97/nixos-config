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


def test_whisper_languages_are_faster_whispers_and_cover_parakeets():
    assert len(stt.WHISPER_LANGS) == 100 and {"haw", "yue", "jw", "he", "ht"} <= stt.WHISPER_LANGS
    assert stt.PARAKEET_LANGS <= stt.WHISPER_LANGS and not {"iw", "nb", "fil", "und", "zxx"} & stt.WHISPER_LANGS
