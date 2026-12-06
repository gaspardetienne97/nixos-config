from second_brain.captions import Chapter, Cue, captions_to_text, merge_rolling, parse_srt

# Shape of yt-dlp's SRT conversion of YouTube auto-captions: each cue repeats
# the previous line before adding one.
ROLLING = """1
00:00:00,000 --> 00:00:02,000
so today we are going

2
00:00:02,000 --> 00:00:04,000
so today we are going
to talk about <c>sourdough</c>

3
00:00:04,000 --> 00:00:06,000
to talk about sourdough
starters and why they fail

4
00:00:06,000 --> 00:00:06,010
starters and why they fail
"""


def test_parse_srt_strips_tags_and_times():
    cues = parse_srt(ROLLING)
    assert cues[0] == Cue(0.0, "so today we are going")
    assert cues[1].text == "so today we are going to talk about sourdough"
    assert cues[1].start == 2.0


def test_rolling_lines_are_said_once():
    text = captions_to_text(parse_srt(ROLLING), rolling=True)
    assert text == "[00:00] so today we are going to talk about sourdough starters and why they fail"


def test_non_rolling_cues_keep_repeated_words():
    cues = [Cue(0, "so"), Cue(1, "so I think"), Cue(2, "I agree")]
    assert captions_to_text(cues, rolling=False) == "[00:00] so so I think I agree"


def test_exact_repeat_adds_nothing():
    merged = merge_rolling([Cue(0, "hello there"), Cue(1, "hello there")])
    assert merged == [(0, ["hello", "there"])]


def test_overlap_ignores_case_and_punctuation():
    merged = merge_rolling([Cue(0, "It works."), Cue(1, "it works and then")])
    assert [w for _, words in merged for w in words] == ["It", "works.", "and", "then"]


def test_genuine_repetition_after_new_words_is_kept():
    merged = merge_rolling([Cue(0, "no no"), Cue(1, "wait"), Cue(2, "no no")])
    assert [w for _, words in merged for w in words] == ["no", "no", "wait", "no", "no"]


def test_chapters_become_headings():
    cues = [Cue(0, "intro words"), Cue(10, "first topic"), Cue(20, "second topic")]
    chapters = [Chapter(0, "Intro"), Chapter(15, "Deep dive")]
    assert captions_to_text(cues, chapters, rolling=False) == (
        "## Intro\n\n[00:00] intro words first topic\n\n## Deep dive\n\n[00:20] second topic"
    )


def test_a_paragraph_per_minute_with_timestamps():
    cues = [Cue(0, "a"), Cue(30, "b"), Cue(61, "c"), Cue(100, "d"), Cue(125, "e"), Cue(3700, "f"), Cue(3719, "g")]
    assert captions_to_text(cues, rolling=False) == "[00:00] a b\n\n[01:01] c d\n\n[02:05] e\n\n[1:01:40] f g"


def test_minute_boundaries_count_from_chapter_starts_too():
    cues = [Cue(10, "a"), Cue(20, "b"), Cue(59, "c"), Cue(61, "d")]
    assert captions_to_text(cues, [Chapter(15, "Two")], rolling=False) == (
        "[00:10] a\n\n## Two\n\n[00:20] b c\n\n[01:01] d"
    )


def test_untitled_chapters_get_numbered():
    cues = [Cue(0, "a"), Cue(10, "b")]
    chapters = [Chapter(5, "  "), Chapter(0, "Start")]
    assert captions_to_text(cues, chapters, rolling=False) == "## Start\n\n[00:00] a\n\n## Chapter 2\n\n[00:10] b"


def test_crlf_and_html_entities():
    srt = "1\r\n00:00:01,000 --> 00:00:02,000\r\nfish &amp; chips\r\n"
    assert parse_srt(srt) == [Cue(1.0, "fish & chips")]
