from datetime import datetime

import pytest
import yaml

from knowledge_tools.classify import normalize_tags
from knowledge_tools.note import (
    RECORD_SCHEMA,
    SUMMARY_SCHEMA,
    problems,
    render,
    slugify,
    write_atomic,
    write_note,
)

RECORD = {
    "type": "article",
    "title": "Why Sourdough Starters Fail [Guide]",
    "source_url": "https://example.com/sourdough",
    "category": "Resource",
    "tags": ["sourdough-baking", "fermentation", "bread"],
    "summary": "Most starters fail from temperature, not flour.\nKeep it at 24-26 °C.",
    "key_points": ["Temperature matters most", "Feed on a schedule"],
    "tasks": [{"title": "Buy a thermometer", "reason": "To keep the starter at 24-26 °C"}],
    "confidence": 0.87,
}
NOW = datetime(2026, 9, 27, 8, 30, 5)


def frontmatter(note: str) -> dict:
    _, fm, _ = note.split("---\n", 2)
    return yaml.safe_load(fm)


def test_frontmatter_contract():
    fm = frontmatter(render(RECORD, "abc", NOW))
    assert list(fm) == [
        "id", "type", "title", "source_url", "captured", "status", "publish",
        "tags", "category", "task_uid", "task_url", "confidence",
    ]  # fmt: skip
    assert fm["status"] == "needs-review"
    assert fm["publish"] is False
    assert fm["captured"] == "2026-09-27T08:30:05"
    assert fm["tags"] == RECORD["tags"]


def test_body_sections():
    note = render(RECORD, "abc", NOW)
    body = note.split("---\n", 2)[2]
    assert "# Why Sourdough Starters Fail [Guide]\n" in body
    assert "> [!summary]\n> Most starters fail from temperature, not flour.\n> Keep it at 24-26 °C." in body
    assert "## Key points\n\n- Temperature matters most\n- Feed on a schedule" in body
    # Brackets in link text would break the Markdown link.
    assert "Source: [Why Sourdough Starters Fail (Guide)](https://example.com/sourdough) · captured 2026-09-27" in body


def test_input_cannot_publish_or_skip_review(tmp_path):
    for sneaky in ({"publish": True}, {"status": "processed"}, {"task_uid": "x"}):
        with pytest.raises(ValueError):
            write_note({**RECORD, **sneaky}, tmp_path, NOW)
    assert list(tmp_path.iterdir()) == []


def test_schema_reports_every_problem():
    bad = {**RECORD, "tags": ["Not Kebab"], "confidence": 3, "category": "Misc"}
    found = problems(bad, RECORD_SCHEMA)
    joined = "\n".join(found)
    assert "category" in joined and "confidence" in joined and "tags" in joined


def test_summary_schema_rejects_extra_keys():
    summary = {k: RECORD[k] for k in ("title", "summary", "key_points", "tasks", "confidence")}
    assert problems(summary, SUMMARY_SCHEMA) == []
    assert problems({**summary, "category": "Area"}, SUMMARY_SCHEMA)
    assert problems({**summary, "tasks": summary["tasks"] * 4}, SUMMARY_SCHEMA)


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Why Sourdough Starters Fail [Guide]", "why-sourdough-starters-fail-guide"),
        ("Café à la carte", "cafe-a-la-carte"),
        ("日本語", "untitled"),
        ("x" * 100, "x" * 60),
    ],
)
def test_slugify(title, slug):
    assert slugify(title) == slug


def test_write_never_clobbers(tmp_path):
    first = write_atomic(tmp_path, "2026-09-27-note", "one")
    second = write_atomic(tmp_path, "2026-09-27-note", "two")
    assert first.name == "2026-09-27-note.md" and first.read_text() == "one"
    assert second.name == "2026-09-27-note-2.md" and second.read_text() == "two"
    assert {p.name for p in tmp_path.iterdir()} == {first.name, second.name}  # no temp left


def test_notes_are_group_readable(tmp_path):
    # Syncthing reads the vault through the `vault` group, not as the owner.
    path = write_atomic(tmp_path, "n", "x")
    assert path.stat().st_mode & 0o777 == 0o660


def test_write_note_end_to_end(tmp_path):
    result = write_note(RECORD, tmp_path, NOW)
    assert result["file"] == "2026-09-27-why-sourdough-starters-fail-guide.md"
    assert frontmatter((tmp_path / result["file"]).read_text())["id"] == result["id"]


def test_normalize_tags():
    assert normalize_tags(["#Sourdough Baking", "sourdough-baking", "AI/ML", "", "x"] + list("abcdef")) == [
        "sourdough-baking", "ai-ml", "x", "a", "b", "c",
    ]  # fmt: skip
