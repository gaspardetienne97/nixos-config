"""Phase 2: duplicate detection, task proposals, reconciliation (OB1 faked)."""

import json
import os

import pytest

from knowledge_tools import capture, frontmatter, ob1client, reconcile

NOTE = """---
id: 11111111-2222-3333-4444-555555555555
type: article
title: Sourdough
status: needs-review
publish: false
tags:
- sourdough-baking
task_uid: ''
task_url: ''
---

# Sourdough

My own paragraph, edited by hand.
"""


def test_update_changes_only_given_keys(tmp_path):
    note = tmp_path / "n.md"
    note.write_text(NOTE)
    assert frontmatter.update(note, {"status": "processed", "completed": "2026-09-28"})
    text = note.read_text()
    assert "status: processed\n" in text and "completed: '2026-09-28'\n" in text
    assert "My own paragraph, edited by hand." in text
    assert text.replace("status: processed\n", "status: needs-review\n").replace("completed: '2026-09-28'\n", "") == NOTE
    assert note.stat().st_mode & 0o777 == 0o660


def test_update_refuses_to_clobber_a_concurrent_edit(tmp_path, monkeypatch):
    note = tmp_path / "n.md"
    note.write_text(NOTE)
    real_stat = type(note).stat
    calls = {"n": 0}

    def stat_after_edit(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:  # the re-check just before replacing
            self.write_text(NOTE + "\nTyped in Obsidian meanwhile.\n")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(type(note), "stat", stat_after_edit)
    assert frontmatter.update(note, {"status": "processed"}) is False
    assert "Typed in Obsidian meanwhile." in note.read_text()
    assert [p.name for p in tmp_path.iterdir()] == ["n.md"]  # no temp file left


def test_read_field(tmp_path):
    note = tmp_path / "n.md"
    note.write_text(NOTE)
    assert frontmatter.read_field(note, "id") == "11111111-2222-3333-4444-555555555555"
    assert frontmatter.read_field(note, "missing") is None


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "00-Inbox").mkdir(parents=True)
    (v / "30-Resources").mkdir()
    monkeypatch.setenv("KA_VAULT_DIR", str(v))
    monkeypatch.setenv("KA_CAPTURE_DIR", str(tmp_path / "captures"))
    return v


def test_reconcile_finds_moved_notes_and_records_outcomes(vault, monkeypatch):
    (vault / "30-Resources" / "moved.md").write_text(NOTE)  # I filed it after capture
    closed = []
    monkeypatch.setattr(
        ob1client,
        "changes",
        lambda: [
            {"uid": "ka-done", "state": "completed", "completed_at": "2026-09-28T10:00:00+00:00",
             "note_id": "11111111-2222-3333-4444-555555555555", "note_path": "00-Inbox/old-name.md"},
            {"uid": "ka-gone", "state": "deleted", "completed_at": None, "note_id": None, "note_path": None},
        ],  # fmt: skip
    )
    monkeypatch.setattr(ob1client, "close", lambda uid, state: closed.append((uid, state)) or True)

    report = reconcile.reconcile()
    assert report["completed"] == ["30-Resources/moved.md"]
    assert report["deleted"] == ["ka-gone"]
    assert closed == [("ka-done", "completed"), ("ka-gone", "deleted")]
    text = (vault / "30-Resources" / "moved.md").read_text()
    assert "status: processed" in text and "completed: '2026-09-28'" in text


def test_reconcile_retries_when_the_note_is_being_edited(vault, monkeypatch):
    (vault / "00-Inbox" / "n.md").write_text(NOTE)
    monkeypatch.setattr(ob1client, "changes", lambda: [
        {"uid": "ka-1", "state": "completed", "completed_at": None,
         "note_id": "11111111-2222-3333-4444-555555555555", "note_path": "00-Inbox/n.md"}])  # fmt: skip
    monkeypatch.setattr(frontmatter, "update", lambda path, updates: False)
    monkeypatch.setattr(ob1client, "close", lambda *a: pytest.fail("must not close while retrying"))
    assert reconcile.reconcile()["retry"] == ["00-Inbox/n.md"]


def test_duplicate_link_stops_before_extracting(vault, monkeypatch):
    monkeypatch.setattr(
        ob1client,
        "lookup",
        lambda url, record: {
            "known": True,
            "canonical_url": "https://www.youtube.com/watch?v=aircAruvnKk",
            "source": {"title": "Neural networks", "note_path": "30-Resources/nn.md",
                       "first_seen": "2026-09-27T05:10:50", "capture_count": 2},  # fmt: skip
        },
    )
    monkeypatch.setattr(capture, "_extract", lambda *a: pytest.fail("must not extract a duplicate"))
    out = capture.prepare("https://youtu.be/aircAruvnKk?si=x", None)
    assert out["duplicate"] is True and out["note_path"] == "30-Resources/nn.md"


def test_finish_proposes_first_task_and_links_it(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(capture, "classify", lambda *a: {"category": "Resource", "tags": ["a", "b", "c"], "classifier": "t"})
    monkeypatch.setattr(ob1client, "record_run", lambda *a, **k: None)
    monkeypatch.setattr(ob1client, "register_source", lambda *a: {})
    monkeypatch.setattr(ob1client, "add_thought", lambda *a: {"id": "t1"})
    proposed = {}

    def propose(title, description, note_id, note_path):
        proposed.update(title=title, description=description, note_path=note_path)
        return {"uid": "ka-42", "task_url": "https://cloud.example/apps/tasks/calendars/agent-inbox/tasks/ka-42.ics"}

    monkeypatch.setattr(ob1client, "propose", propose)

    cid = "20260927-120000-abcdef"
    cdir = tmp_path / "captures" / cid
    cdir.mkdir(parents=True)
    (cdir / "extraction.json").write_text(json.dumps({"title": "T", "text": "x", "meta": {"type": "article", "source_url": "https://ex.com/p"}}))
    (cdir / "capture.json").write_text(json.dumps({"source": "https://ex.com/p?utm_source=x"}))
    (cdir / "summary.json").write_text(json.dumps({
        "title": "Starters", "summary": "S.", "key_points": ["k"], "confidence": 0.8,
        "tasks": [{"title": "Buy a thermometer", "reason": "keep 24-26 C"},
                  {"title": "Try rye", "reason": "flavour"}]}))  # fmt: skip

    out = capture.finish(cid)
    assert out["task"]["uid"] == "ka-42"
    assert proposed["title"] == "Buy a thermometer"
    assert "obsidian://open?vault=obsidian&file=00-Inbox%2F" in proposed["description"]
    assert "- Try rye" in proposed["description"]
    note = (vault / out["path"]).read_text()
    assert "task_uid: ka-42" in note and "task_url: https://cloud.example/" in note
    assert "warnings" not in out


def test_ob1_down_never_loses_the_note(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("KA_OB1_TOKEN_FILE", str(tmp_path / "missing-token"))
    monkeypatch.setattr(capture, "classify", lambda *a: {"category": "Resource", "tags": ["a", "b", "c"], "classifier": "t"})
    note = tmp_path / "voice.txt"
    note.write_text("Remember to try the 22:30 bedtime.")
    prepared = capture.prepare(None, note)
    (tmp_path / "captures" / prepared["capture_id"] / "summary.json").write_text(json.dumps(
        {"title": "Bedtime", "summary": "Try 22:30.", "key_points": ["k"], "tasks": [{"title": "t", "reason": "r"}],
         "confidence": 0.9}))  # fmt: skip
    out = capture.finish(prepared["capture_id"])
    assert os.path.exists(vault / out["path"])
    assert any("OB1" in w or "token" in w for w in out["warnings"])
    assert out["task"] is None
