from datetime import UTC, datetime

import icalendar
import pytest

from ob1_server.canonical import canonicalize, normalize, youtube_id
from ob1_server.tasks import render_vtodo


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("https://www.youtube.com/watch?v=aircAruvnKk&t=42s", "https://www.youtube.com/watch?v=aircAruvnKk"),
        ("https://youtu.be/aircAruvnKk?si=AbCdEf", "https://www.youtube.com/watch?v=aircAruvnKk"),
        ("https://m.youtube.com/watch?feature=share&v=aircAruvnKk", "https://www.youtube.com/watch?v=aircAruvnKk"),
        ("https://youtube.com/shorts/aircAruvnKk", "https://www.youtube.com/watch?v=aircAruvnKk"),
        ("https://music.youtube.com/watch?v=aircAruvnKk&list=RD", "https://www.youtube.com/watch?v=aircAruvnKk"),
        ("https://www.youtube-nocookie.com/embed/aircAruvnKk", "https://www.youtube.com/watch?v=aircAruvnKk"),
        # Tracking noise, case, www, trailing slash, fragment, default port, param order.
        (
            "HTTP://WWW.Example.com:443/Post/?utm_source=x&b=2&fbclid=y&a=1#comments",
            "https://example.com/Post?a=1&b=2",
        ),
        ("example.com", "https://example.com/"),
        ("https://example.com//a//b/", "https://example.com/a/b"),
    ],
)
def test_normalize(raw, canonical):
    assert normalize(raw) == canonical


def test_youtube_id_rejects_non_videos():
    assert youtube_id("https://www.youtube.com/@3blue1brown") is None
    assert youtube_id("https://example.com/watch?v=aircAruvnKk") is None


def test_canonicalize_leaves_non_shorteners_offline():
    # No network needed: only known shortener hosts are resolved.
    assert canonicalize("https://example.com/a?utm_medium=b") == "https://example.com/a"


def test_vtodo_is_a_low_priority_open_task():
    ical = render_vtodo(
        "ka-1", "Buy a thermometer", "Why: starter\nNote: obsidian://open?vault=obsidian&file=00-Inbox%2Fx",
        now=datetime(2026, 9, 27, 12, 0, tzinfo=UTC),
    )  # fmt: skip
    todo = next(c for c in icalendar.Calendar.from_ical(ical).walk() if c.name == "VTODO")
    assert str(todo["uid"]) == "ka-1"
    assert str(todo["summary"]) == "Buy a thermometer"
    assert int(todo["priority"]) == 9
    assert str(todo["status"]) == "NEEDS-ACTION"
    assert "obsidian://open" in str(todo["description"])
