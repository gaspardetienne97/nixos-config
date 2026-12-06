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


def fill(template, day="2026-12-06", yesterday="2026-12-05", tomorrow="2026-12-07"):
    return (
        template.replace("{{date}}", day).replace("{{yesterday}}", yesterday).replace("{{tomorrow}}", tomorrow)
    )


PHONE = fill(TEMPLATE)  # what the phone's daily-notes plugin creates
YESTERDAY = "Periodic Notes/Daily/2026-12-05.md"


def captures(cfg, rel=NOTE):
    text = (cfg.vault_dir / rel).read_text()
    section = text.split("## Quick Captures\n", 1)[1]
    return [ln for ln in section.split("\n") if ln.startswith("- ")]


def test_phone_copy_created_mid_write_keeps_both(cfg, monkeypatch):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    real = history.snapshot_path
    calls = []

    def phone_creates_note(cfg_, rel):
        calls.append(rel)
        if len(calls) == 1:  # synced in after add_thought saw no note
            put(cfg, NOTE, PHONE.replace("- [ ] Main priority", "- [ ] Feed the starter"))
        return real(cfg_, rel)

    monkeypatch.setattr(history, "snapshot_path", phone_creates_note)
    out = daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    text = (cfg.vault_dir / NOTE).read_text()
    assert "- [ ] Feed the starter" in text
    assert text.count("idea") == 1
    assert "## Quick Captures\n- 07:00 idea\n\n## Reflections" in text
    assert out["created"] is False
    assert out["healed"] == []


def test_created_flag(cfg):
    first = daily.add_thought(cfg, "one", now=datetime(2026, 12, 6, 7, 0))
    second = daily.add_thought(cfg, "two", now=datetime(2026, 12, 6, 8, 0))
    assert (first["created"], second["created"]) == (True, False)


def test_every_thought_goes_to_the_ledger(cfg):
    daily.add_thought(cfg, "one", now=datetime(2026, 12, 6, 7, 0))
    daily.add_thought(cfg, " two\nlines ", now=datetime(2026, 12, 6, 8, 0))
    led = cfg.state_dir / "captures/2026-12-06.jsonl"
    entries = [json.loads(ln) for ln in led.read_text().split("\n") if ln]
    assert entries == [
        {"day": "2026-12-06", "line": "- 07:00 one"},
        {"day": "2026-12-06", "line": "- 08:00 two lines"},
    ]


def test_failed_thought_is_not_in_the_ledger(cfg, monkeypatch):
    def boom(*args, **kwargs):
        raise vault.ToolError("disk full")

    monkeypatch.setattr(vault, "write", boom)
    with pytest.raises(ToolError):
        daily.add_thought(cfg, "lost", now=datetime(2026, 12, 6, 7, 0))
    assert not (cfg.state_dir / "captures/2026-12-06.jsonl").exists()


def test_note_replaced_wholesale_is_healed(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))
    put(cfg, NOTE, PHONE)  # the sync kept the phone's fresh copy
    out = daily.add_thought(cfg, "third", now=datetime(2026, 12, 6, 10, 0))
    assert captures(cfg) == ["- 08:00 first", "- 09:00 second", "- 10:00 third"]
    assert out["healed"] == ["2026-12-06"]
    assert out["created"] is False


def test_owner_deleting_one_capture_is_respected(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))
    note = cfg.vault_dir / NOTE
    note.write_text(note.read_text().replace("- 08:00 first\n", ""))
    out = daily.add_thought(cfg, "third", now=datetime(2026, 12, 6, 10, 0))
    assert captures(cfg) == ["- 09:00 second", "- 10:00 third"]
    assert out["healed"] == []


def test_deleted_note_is_recreated_with_earlier_captures(cfg):
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    (cfg.vault_dir / NOTE).unlink()
    out = daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))
    assert (cfg.vault_dir / NOTE).read_text() == (
        "# 2026-12-06\n\n## Quick Captures\n- 08:00 first\n- 09:00 second\n"
    )
    assert out["created"] is True
    assert out["healed"] == ["2026-12-06"]


def test_yesterday_replaced_wholesale_is_healed(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "late", now=datetime(2026, 12, 5, 23, 50))
    put(cfg, YESTERDAY, fill(TEMPLATE, "2026-12-05", "2026-12-04", "2026-12-06"))
    out = daily.add_thought(cfg, "early", now=datetime(2026, 12, 6, 0, 10))
    assert captures(cfg, YESTERDAY) == ["- 23:50 late"]
    assert captures(cfg) == ["- 00:10 early"]
    assert out["healed"] == ["2026-12-05"]


def test_yesterday_left_alone_when_deleted_or_partly_kept(cfg):
    daily.add_thought(cfg, "a", now=datetime(2026, 12, 5, 20, 0))
    daily.add_thought(cfg, "b", now=datetime(2026, 12, 5, 21, 0))
    note = cfg.vault_dir / YESTERDAY
    note.write_text(note.read_text().replace("- 20:00 a\n", ""))
    out = daily.add_thought(cfg, "c", now=datetime(2026, 12, 6, 7, 0))
    assert captures(cfg, YESTERDAY) == ["- 21:00 b"]
    assert out["healed"] == []
    note.unlink()
    out = daily.add_thought(cfg, "d", now=datetime(2026, 12, 6, 8, 0))
    assert not note.exists()
    assert out["healed"] == []


def test_older_days_are_not_healed(cfg):
    daily.add_thought(cfg, "old", now=datetime(2026, 12, 4, 9, 0))
    put(cfg, "Periodic Notes/Daily/2026-12-04.md", "# 2026-12-04\n")
    out = daily.add_thought(cfg, "new", now=datetime(2026, 12, 6, 9, 0))
    assert (cfg.vault_dir / "Periodic Notes/Daily/2026-12-04.md").read_text() == "# 2026-12-04\n"
    assert out["healed"] == []


def test_template_title_and_time_are_filled(cfg):
    put(cfg, "Templates/Daily Note.md", "# {{title}}\ncreated {{time}}\n\n## Quick Captures\n")
    daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 5))
    assert (cfg.vault_dir / NOTE).read_text() == (
        "# 2026-12-06\ncreated 07:05\n\n## Quick Captures\n- 07:05 idea\n"
    )


def test_unsupported_template_variable_falls_back(cfg):
    put(cfg, "Templates/Daily Note.md", "# {{date:dddd}} {{date}}\n\n## Quick Captures\n")
    daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 7, 0))
    assert (cfg.vault_dir / NOTE).read_text() == "# 2026-12-06\n\n## Quick Captures\n- 07:00 idea\n"


YESTERDAY_PHONE = fill(TEMPLATE, "2026-12-05", "2026-12-04", "2026-12-06")


def test_edited_capture_is_not_readded(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "idea", now=datetime(2026, 12, 6, 9, 0))
    note = cfg.vault_dir / NOTE
    note.write_text(note.read_text().replace("- 09:00 idea", "- 09:00 idea [[Project X]]"))
    out = daily.add_thought(cfg, "next", now=datetime(2026, 12, 6, 10, 0))
    assert captures(cfg) == ["- 09:00 idea [[Project X]]", "- 10:00 next"]
    assert out["healed"] == []


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t.replace("## Reflections\n", "## Reflections\nGood day.\n"),
        lambda t: t.replace("- [ ] Main priority", "- [x] Main priority"),
    ],
)
def test_triaged_yesterday_is_not_restored(cfg, edit):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "late", now=datetime(2026, 12, 5, 22, 0))
    put(cfg, YESTERDAY, edit(YESTERDAY_PHONE))  # captures cleared, something else edited
    out = daily.add_thought(cfg, "early", now=datetime(2026, 12, 6, 7, 0))
    assert "22:00" not in (cfg.vault_dir / YESTERDAY).read_text()
    assert out["healed"] == []


def test_untouched_template_copy_is_healed_once(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    put(cfg, NOTE, PHONE)
    assert daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))["healed"] == ["2026-12-06"]
    put(cfg, NOTE, PHONE)  # cleared again later
    out = daily.add_thought(cfg, "third", now=datetime(2026, 12, 6, 10, 0))
    assert captures(cfg) == ["- 10:00 third"]
    assert out["healed"] == []


def test_yesterday_healed_once(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "late", now=datetime(2026, 12, 5, 22, 0))
    put(cfg, YESTERDAY, YESTERDAY_PHONE)
    assert daily.add_thought(cfg, "a", now=datetime(2026, 12, 6, 7, 0))["healed"] == ["2026-12-05"]
    put(cfg, YESTERDAY, YESTERDAY_PHONE)
    assert daily.add_thought(cfg, "b", now=datetime(2026, 12, 6, 8, 0))["healed"] == []
    assert captures(cfg, YESTERDAY) == []


def test_heal_marker_is_not_a_capture(cfg):
    put(cfg, "Templates/Daily Note.md", TEMPLATE)
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    put(cfg, NOTE, PHONE)
    daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))
    assert daily.ledger(cfg, datetime(2026, 12, 6).date()) == ["- 08:00 first", "- 09:00 second"]


def test_template_copy_rendered_at_another_time_still_heals(cfg):
    tpl = "# {{title}}\ncreated {{time}}\n\n## Quick Captures\n\n## Reflections\n"
    put(cfg, "Templates/Daily Note.md", tpl)
    daily.add_thought(cfg, "first", now=datetime(2026, 12, 6, 8, 0))
    # the phone rendered it at 06:55, with trailing spaces and no final newline
    put(cfg, NOTE, "# 2026-12-06  \ncreated 06:55\n\n## Quick Captures\n\n## Reflections")
    out = daily.add_thought(cfg, "second", now=datetime(2026, 12, 6, 9, 0))
    assert captures(cfg) == ["- 08:00 first", "- 09:00 second"]
    assert out["healed"] == ["2026-12-06"]


def test_unreadable_yesterday_does_not_block_today(cfg):
    daily.add_thought(cfg, "late", now=datetime(2026, 12, 5, 22, 0))
    (cfg.vault_dir / YESTERDAY).write_bytes(b"\xff\xfe not utf-8")
    out = daily.add_thought(cfg, "early", now=datetime(2026, 12, 6, 7, 0))
    assert captures(cfg) == ["- 07:00 early"]
    assert out["healed"] == []
    assert (cfg.vault_dir / YESTERDAY).read_bytes() == b"\xff\xfe not utf-8"
