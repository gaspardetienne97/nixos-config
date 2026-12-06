import json
from datetime import datetime

import pytest

from second_brain import daily, history, vault
from second_brain.common import CONFLICT, INVALID, ToolError

TEMPLATE = (
    "# {{date}}\n\n## Today's Focus\n- [ ] Main priority\n\n## Meetings & Calls\n\n"
    "## Quick Captures\n\n## Reflections\n\n---\n[[{{yesterday}}]] | [[{{tomorrow}}]]"
)
NOTE = "Periodic Notes/Daily/2026-12-06.md"


def put(cfg, rel, text):
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def journal(cfg):
    return [json.loads(ln) for ln in cfg.pending_file.read_text().split("\n") if ln]


def test_thought_creates_the_daily_note_from_the_template(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    out = daily.add_thought(cfg, "  starter needs a\nwarmer spot ", now=datetime(2026, 12, 6, 9, 5))
    assert out["path"] == NOTE
    text = (cfg.vault_dir / out["path"]).read_text()
    assert "## Quick Captures\n- 09:05 starter needs a warmer spot\n\n## Reflections" in text
    assert text.startswith("# 2026-12-06\n")
    assert text.endswith("[[2026-12-05]] | [[2026-12-07]]\n")


def test_thought_appends_after_earlier_captures(cfg):
    note = put(cfg, NOTE, "# 2026-12-06\n\n## Quick Captures\n- 08:00 first\n\n## Reflections\n")
    daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 10, 0))
    assert "- 08:00 first\n- 10:00 second\n\n## Reflections" in note.read_text()


def test_thought_without_template_still_works(cfg):
    out = daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    assert (cfg.vault_dir / out["path"]).read_text() == "# 2026-12-06\n\n## Quick Captures\n- 07:00 idea\n"


def test_template_footer_is_untouched(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "one", now=datetime(2026, 12, 6, 9, 0))
    daily.add_thought(cfg, "two", now=datetime(2026, 12, 6, 9, 30))
    text = (cfg.vault_dir / NOTE).read_text()
    assert "## Quick Captures\n- 09:00 one\n- 09:30 two\n\n## Reflections\n\n---\n" in text
    assert text.endswith("\n## Reflections\n\n---\n[[2026-12-05]] | [[2026-12-07]]\n")


def test_note_without_quick_captures_gets_the_heading_at_the_end(cfg):
    note = put(cfg, NOTE, "# 2026-12-06\n\nsome notes\n")
    daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    assert note.read_text() == "# 2026-12-06\n\nsome notes\n\n## Quick Captures\n- 07:00 idea\n"


@pytest.mark.parametrize("thought", ["", "   ", "\n\t "])
def test_empty_thought_is_invalid(cfg, thought):
    with pytest.raises(ToolError) as err:
        daily.add_thought(cfg, thought, now=datetime(2026, 12, 6, 7, 0))
    assert err.value.code == INVALID
    assert not (cfg.vault_dir / NOTE).exists()


def test_thought_is_journaled_for_the_agent_commit(cfg):
    daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    entries = journal(cfg)
    assert [e["path"] for e in entries] == [NOTE]
    assert entries[0]["post"] == history.store_blob(cfg, (cfg.vault_dir / NOTE).read_text())


def test_thought_retries_when_a_device_edit_lands_mid_write(cfg, monkeypatch):
    note = put(cfg, NOTE, "# 2026-12-06\n\n## Quick Captures\n- 08:00 first\n")
    real = history.snapshot_path
    calls = []

    def device_edit_then_snapshot(cfg_, rel):
        calls.append(rel)
        if len(calls) == 1:  # a Nextcloud upload lands after add_thought read the note
            note.write_text("# 2026-12-06\n\n## Quick Captures\n- 08:00 first\n- 08:30 phone\n")
        return real(cfg_, rel)

    monkeypatch.setattr(history, "snapshot_path", device_edit_then_snapshot)
    out = daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 10, 0))
    assert len(calls) == 2
    text = note.read_text()
    assert text == "# 2026-12-06\n\n## Quick Captures\n- 08:00 first\n- 08:30 phone\n- 10:00 second\n"
    assert out["hash"] == vault.digest(text)


def test_thought_gives_up_with_conflict_after_repeated_device_edits(cfg, monkeypatch):
    note = put(cfg, NOTE, "# 2026-12-06\n")
    real = history.snapshot_path
    calls = []

    def always_edit(cfg_, rel):
        calls.append(rel)
        note.write_text(f"# 2026-12-06\n\nedit {len(calls)}\n")
        return real(cfg_, rel)

    monkeypatch.setattr(history, "snapshot_path", always_edit)
    with pytest.raises(ToolError) as err:
        daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    assert err.value.code == CONFLICT
    assert len(calls) == daily.ATTEMPTS
    assert "idea" not in note.read_text()
