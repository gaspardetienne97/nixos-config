import json

import pytest

from knowledge_tools import capture
from knowledge_tools.common import ToolError


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://www.youtube.com/watch?v=abc", "video"),
        ("https://youtu.be/abc", "video"),
        ("https://m.youtube.com/watch?v=abc", "video"),
        ("https://vimeo.com/123", "video"),
        ("https://arxiv.org/pdf/1706.03762.pdf", "pdf"),
        ("/var/lib/hermes/.hermes/cache/documents/paper.PDF", "pdf"),
    ],
)
def test_detect_type(url, kind):
    assert capture.detect_type(url) == kind


def test_detect_type_sniffs_content_type(monkeypatch):
    monkeypatch.setattr(capture, "content_type", lambda url: "application/pdf")
    assert capture.detect_type("https://example.com/download?id=7") == "pdf"
    monkeypatch.setattr(capture, "content_type", lambda url: "text/html; charset=utf-8")
    assert capture.detect_type("https://example.com/post") == "article"


def test_detect_type_rejects_other_local_files():
    with pytest.raises(ToolError):
        capture.detect_type("/etc/passwd")


def test_note_roundtrip(tmp_path, monkeypatch):
    """prepare --note-file -> summary.json -> finish writes a note."""
    monkeypatch.setenv("KA_CAPTURE_DIR", str(tmp_path / "captures"))
    monkeypatch.setenv("KA_VAULT_DIR", str(tmp_path / "vault"))
    (tmp_path / "vault" / "00-Inbox").mkdir(parents=True)
    monkeypatch.setattr(
        capture,
        "classify",
        lambda kind, title, summary, key_points: {
            "category": "Area",
            "tags": ["health", "sleep", "habits"],
            "classifier": "test",
        },
    )
    note = tmp_path / "voice.txt"
    note.write_text("Try going to bed at 22:30 all week\nand track energy in the morning.")

    prepared = capture.prepare(None, note)
    assert prepared["type"] == "note" and "category" not in prepared

    summary_file = tmp_path / "captures" / prepared["capture_id"] / "summary.json"
    summary_file.write_text(json.dumps({"title": "Sleep experiment", "summary": "Bed at 22:30."}))
    with pytest.raises(ToolError) as bad:
        capture.finish(prepared["capture_id"])
    assert bad.value.code == 2 and bad.value.extra["problems"]

    summary_file.write_text(
        json.dumps(
            {
                "title": "Sleep experiment",
                "summary": "Bed at 22:30 for a week; track morning energy.",
                "key_points": ["Bedtime 22:30", "Track energy daily"],
                "tasks": [],
                "confidence": 0.9,
            }
        )
    )
    done = capture.finish(prepared["capture_id"])
    assert done["category"] == "Area" and done["tags"] == ["health", "sleep", "habits"]
    text = (tmp_path / "vault" / "00-Inbox" / done["file"]).read_text()
    assert "type: note" in text and "source_url: ''" in text and "Source: WhatsApp" in text


def test_finish_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("KA_CAPTURE_DIR", str(tmp_path))
    with pytest.raises(ToolError):
        capture.finish("../../etc")
