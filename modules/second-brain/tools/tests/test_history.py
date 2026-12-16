import json
import multiprocessing
import os
import subprocess

import pytest

from second_brain import history, vault
from second_brain.common import CONFLICT, INVALID, ToolError

NOTHING = {"commit": None, "device_commit": None, "device_commit_after": None, "files": []}


def log(cfg):
    return history.git(cfg, "log", "--format=%an|%s").stdout.splitlines()


def changed(cfg, rev):
    out = history.git(cfg, "diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", rev).stdout
    return [p for p in out.split("\0") if p]


def tracked(cfg, rev="HEAD"):
    out = history.git(cfg, "ls-tree", "-r", "-z", "--name-only", rev).stdout
    return [p for p in out.split("\0") if p]


def put(cfg, rel, text):
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def entry(cfg, rel, text):
    """A journal line, as vault.write records it."""
    return json.dumps({"path": rel, "post": history.store_blob(cfg, text)}) + "\n"


def journals(cfg):
    names = ("pending-paths", "pending-paths.claim", "pending-paths.inflight")
    return [n for n in names if (cfg.state_dir / n).exists()]


def root(cfg):
    return history.git(cfg, "rev-list", "--max-parents=0", "HEAD").stdout.strip()


# init


def test_init_is_idempotent_and_keeps_git_out_of_the_vault(cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    assert history.init(cfg) == {"created": True}
    assert history.init(cfg) == {"created": False}
    assert not (cfg.vault_dir / ".git").exists()
    assert log(cfg) == ["Snapshot|Vault before agent v2"]


def test_init_starts_with_an_empty_journal(cfg):
    cfg.state_dir.mkdir()
    for name in ("pending-paths", "pending-paths.claim", "pending-paths.inflight"):
        (cfg.state_dir / name).write_text('{"path": "Sources/a.md", "post": "0"}\n')
    history.init(cfg)
    assert journals(cfg) == []


def test_init_finishes_a_half_done_setup(cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    cfg.state_dir.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(cfg.git_dir)], check=True)
    assert history.init(cfg) == {"created": True}
    assert log(cfg) == ["Snapshot|Vault before agent v2"]
    assert tracked(cfg) == ["Welcome.md"]
    assert history.git(cfg, "config", "core.worktree").stdout.strip() == str(cfg.vault_dir)
    assert (cfg.git_dir / "info/exclude").exists()


# commit


def test_commit_separates_device_edits_from_agent_writes(cfg):
    (cfg.vault_dir / "Mine.md").write_text("v1\n")
    history.init(cfg)
    (cfg.vault_dir / "Mine.md").write_text("v2 from the phone\n")
    vault.create(cfg, "Sources/a.md", "agent\n")
    out = history.commit(cfg, "Capture: A")
    assert out["files"] == ["Sources/a.md"]
    assert out["device_commit"]
    assert out["device_commit_after"] is None
    assert log(cfg)[:2] == ["Hermes|Capture: A", "Devices|Edits from devices"]
    assert journals(cfg) == []
    assert cfg.scan_request.exists()


def test_commit_with_nothing_to_do(cfg):
    history.init(cfg)
    assert history.commit(cfg, "noop") == NOTHING
    assert not cfg.scan_request.exists()


@pytest.mark.parametrize("message", ["", "   ", "\n\t\n"])
def test_commit_refuses_an_empty_message(cfg, message):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    with pytest.raises(ToolError) as e:
        history.commit(cfg, message)
    assert e.value.code == INVALID
    assert "empty commit message" in str(e.value)
    assert log(cfg) == ["Snapshot|Vault before agent v2"]
    assert history.commit(cfg, "Capture: A")["files"] == ["Sources/a.md"]  # the write was kept


def test_commit_message_is_one_line(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    history.commit(cfg, "Capture: A\n\nSb-Agent: none\nmore  text ")
    assert log(cfg)[0] == "Hermes|Capture: A Sb-Agent: none more text"


@pytest.mark.parametrize(
    "message",
    [
        "Capture: Café — 東京 ✓",
        'Capture: "quoted" and \'single\' and `back`',
        "Sb-Agent: capture",
        "Sb-Agent: undo",
        "Sb-Agent: seed",
        "Capture: x\nSb-Agent: none",
        "# not a comment",
        "Capture: a\\nb $HOME %s %(trailers)",
    ],
)
def test_undo_works_on_commits_with_odd_messages(cfg, message):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, message)["commit"]
    out = history.undo(cfg, sha)
    assert out["files"] == ["Sources/a.md"]
    assert not (cfg.vault_dir / "Sources/a.md").exists()
    history.undo(cfg, out["commit"])  # and the undo itself is undoable
    assert (cfg.vault_dir / "Sources/a.md").read_text() == "agent\n"


def test_journaled_paths_are_literal_not_globs(cfg):
    history.init(cfg)
    put(cfg, "Sources/ab.md", "phone\n")
    vault.write(cfg, "Sources/a?.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a?.md"]
    assert changed(cfg, out["device_commit"]) == ["Sources/ab.md"]
    assert out["device_commit_after"] is None


def test_journal_lines_split_only_on_newlines(cfg):
    history.init(cfg)
    rel = "Sources/a b\x85c.md"
    vault.create(cfg, rel, "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == [rel]
    assert out["device_commit"] is None


def test_owner_edit_before_the_agent_write_survives_undo(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    put(cfg, "30-Resources/AI.md", "# AI\nphone line\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    sha = history.commit(cfg, "Capture")["commit"]
    assert log(cfg)[:2] == ["Hermes|Capture", "Devices|Edits from devices"]
    history.undo(cfg, sha)
    assert (cfg.vault_dir / "30-Resources/AI.md").read_text() == "# AI\nphone line\n"


def test_owner_edit_after_the_agent_write_is_never_lost(cfg):
    note = cfg.vault_dir / "30-Resources/AI.md"
    put(cfg, "30-Resources/AI.md", "# AI\n\nintro\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    agent_text = note.read_text()
    note.write_text(agent_text.replace("intro", "intro edited on the phone"))
    out = history.commit(cfg, "Capture")
    assert out["device_commit_after"]
    assert log(cfg)[:2] == ["Devices|Edits from devices", "Hermes|Capture"]
    assert history.git(cfg, "show", f"{out['commit']}:30-Resources/AI.md").stdout == agent_text
    try:
        history.undo(cfg, out["commit"])
    except ToolError as err:
        assert err.code == CONFLICT
    else:
        assert "agent line" not in note.read_text()
    assert "intro edited on the phone" in note.read_text()


def test_agent_note_deleted_on_the_phone_before_commit(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.vault_dir / "Sources/a.md").unlink()
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md"]
    assert "Sources/a.md" in tracked(cfg, out["commit"])
    assert changed(cfg, out["device_commit_after"]) == ["Sources/a.md"]
    assert "Sources/a.md" not in tracked(cfg)
    assert journals(cfg) == []


def test_agent_note_renamed_on_the_phone_before_commit(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.vault_dir / "Sources/a.md").rename(cfg.vault_dir / "Sources/b.md")
    vault.create(cfg, "Sources/c.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md", "Sources/c.md"]
    # The new name is a device file; the old one goes away after the agent commit.
    assert changed(cfg, out["device_commit"]) == ["Sources/b.md"]
    assert changed(cfg, out["device_commit_after"]) == ["Sources/a.md"]
    assert tracked(cfg) == ["Sources/b.md", "Sources/c.md"]


def test_tracked_note_deleted_on_the_phone_after_the_agent_write(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    (cfg.vault_dir / "30-Resources/AI.md").unlink()
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["30-Resources/AI.md"]
    assert out["device_commit"] is None
    assert changed(cfg, out["device_commit_after"]) == ["30-Resources/AI.md"]
    assert "30-Resources/AI.md" not in tracked(cfg)


def test_last_write_to_a_path_wins(cfg):
    history.init(cfg)
    vault.write(cfg, "Sources/a.md", "first\n")
    vault.write(cfg, "Sources/a.md", "second\n")
    out = history.commit(cfg, "Capture")
    assert history.git(cfg, "show", f"{out['commit']}:Sources/a.md").stdout == "second\n"
    assert out["device_commit"] is None and out["device_commit_after"] is None


def test_garbled_journal_lines_are_skipped(cfg):
    history.init(cfg)
    put(cfg, "Sources/a.md", "agent\n")
    cfg.pending_file.write_text(
        "Sources/old-format.md\n"
        '{"path": "Sources/x.md"}\n'
        '{"path": "../x.md", "post": "%s"}\n' % ("0" * 40) + entry(cfg, "Sources/a.md", "agent\n") + '{"pa'
    )
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md"]
    assert journals(cfg) == []


def test_journal_of_a_crashed_commit_is_committed_next_time(cfg, monkeypatch):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")

    def boom(*_args):
        raise ToolError("disk full")

    monkeypatch.setattr(history, "_commit_device_edits", boom)
    with pytest.raises(ToolError, match="disk full"):
        history.commit(cfg, "Capture: A")
    assert journals(cfg) == ["pending-paths.inflight"]
    monkeypatch.undo()

    vault.create(cfg, "Sources/b.md", "agent\n")
    out = history.commit(cfg, "Capture: B")
    assert out["files"] == ["Sources/a.md", "Sources/b.md"]
    assert out["device_commit"] is None
    assert journals(cfg) == []


def test_claimed_and_inflight_journals_are_merged(cfg):
    history.init(cfg)
    for rel in ("Sources/a.md", "Sources/b.md"):
        put(cfg, rel, "agent\n")
    (cfg.state_dir / "pending-paths.claim").write_text(entry(cfg, "Sources/a.md", "agent\n"))
    (cfg.state_dir / "pending-paths.inflight").write_text(entry(cfg, "Sources/b.md", "agent\n"))
    vault.create(cfg, "Sources/c.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md", "Sources/b.md", "Sources/c.md"]
    assert out["device_commit"] is None and out["device_commit_after"] is None
    assert journals(cfg) == []


def test_stale_index_lock_does_not_block_commits(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.git_dir / "index.lock").write_text("")
    assert history.commit(cfg, "Capture")["files"] == ["Sources/a.md"]


def test_half_staged_index_of_a_crashed_commit_is_reset(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    # A commit killed after staging the agent's bytes, before committing them:
    post = json.loads(cfg.pending_file.read_text())["post"]
    history.git(cfg, "update-index", "-z", "--index-info", input=f"100644 {post}\tSources/a.md\0")
    put(cfg, "30-Resources/AI.md", "# AI\nphone\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "x", h)  # snapshots AI.md as Devices
    assert changed(cfg, "HEAD") == ["30-Resources/AI.md"]
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["30-Resources/AI.md", "Sources/a.md"]


def test_interrupted_revert_is_aborted_before_the_next_commit(cfg):
    note = cfg.vault_dir / "30-Resources/AI.md"
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    sha = history.commit(cfg, "Capture")["commit"]
    note.write_text("# AI\n\n## Learned\n- agent line, edited on the phone\n")
    history.commit(cfg, "unused")
    # A crash between a conflicting revert and its --abort:
    assert history.git(cfg, "revert", "--no-commit", sha, check=False).returncode != 0
    assert "<<<<<<<" in note.read_text()
    assert history.commit(cfg, "next") == NOTHING
    assert not (cfg.git_dir / "REVERT_HEAD").exists()
    assert note.read_text() == "# AI\n\n## Learned\n- agent line, edited on the phone\n"
    assert "<<<<<<<" not in history.git(cfg, "log", "-p").stdout


def _writer(cfg, tag, n):
    for k in range(n):
        if tag != "committer":
            vault.create(cfg, f"Sources/{tag}-{k}.md", f"{tag} {k}\n")
        history.commit(cfg, f"Capture {tag}-{k}")


def test_concurrent_writes_and_commits_keep_authorship(cfg):
    history.init(cfg)
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_writer, args=(cfg, tag, 5)) for tag in ("p", "q", "committer")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    assert [p.exitcode for p in procs] == [0, 0, 0]
    history.commit(cfg, "final")
    by_author: dict[str, set[str]] = {"Hermes": set(), "Devices": set(), "Snapshot": set()}
    for sha in history.git(cfg, "rev-list", "HEAD").stdout.split():
        author = history.git(cfg, "log", "-1", "--format=%an", sha).stdout.strip()
        by_author[author].update(changed(cfg, sha))
    expected = {f"Sources/{t}-{k}.md" for t in ("p", "q") for k in range(5)}
    assert by_author["Hermes"] == expected
    assert by_author["Devices"] == set()
    assert journals(cfg) == []


# undo


def test_undo_reverts_an_agent_commit(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, "Capture: A")["commit"]
    out = history.undo(cfg, sha)
    assert not (cfg.vault_dir / "Sources/a.md").exists()
    assert out["files"] == ["Sources/a.md"]
    assert out["already_undone"] is False
    assert log(cfg)[0] == 'Hermes|Revert "Capture: A"'


def test_undo_of_an_undo_redoes(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, "Capture: A")["commit"]
    revert = history.undo(cfg, sha)["commit"]
    history.undo(cfg, revert)
    assert (cfg.vault_dir / "Sources/a.md").read_text() == "agent\n"


def test_undo_twice_reports_already_undone(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, "Capture: A")["commit"]
    history.undo(cfg, sha)
    before = log(cfg)
    out = history.undo(cfg, sha)
    assert out["already_undone"] is True
    assert out["commit"] is None
    assert log(cfg) == before
    assert not (cfg.git_dir / "REVERT_HEAD").exists()


def test_undo_refuses_device_commits(cfg):
    (cfg.vault_dir / "Mine.md").write_text("v1\n")
    history.init(cfg)
    (cfg.vault_dir / "Mine.md").write_text("v2\n")
    device = history.commit(cfg, "unused")["device_commit"]
    with pytest.raises(ToolError, match="not an agent commit") as e:
        history.undo(cfg, device)
    assert e.value.code == INVALID


def test_undo_refuses_unmarked_commits(cfg):
    history.init(cfg)
    history.git(cfg, "commit", "-q", "--allow-empty", "-m", "made by hand as Hermes")
    with pytest.raises(ToolError, match="not an agent commit"):
        history.undo(cfg, history.git(cfg, "rev-parse", "HEAD").stdout.strip())


def test_undo_refuses_the_initial_snapshot(cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    history.init(cfg)
    with pytest.raises(ToolError, match="cannot be undone") as e:
        history.undo(cfg, root(cfg))
    assert e.value.code == INVALID
    assert (cfg.vault_dir / "Welcome.md").read_text() == "hi\n"
    assert len(log(cfg)) == 1


def test_undo_conflict_is_reported_and_aborted(cfg):
    note = cfg.vault_dir / "30-Resources/AI.md"
    note.parent.mkdir()
    note.write_text("# AI\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    sha = history.commit(cfg, "Capture")["commit"]
    note.write_text("# AI\n\n## Learned\n- agent line, edited on the phone\n")
    with pytest.raises(ToolError) as e:
        history.undo(cfg, sha)
    assert e.value.code == CONFLICT
    assert e.value.extra["device_commit"]
    assert "edited on the phone" in note.read_text()
    assert not (cfg.git_dir / "REVERT_HEAD").exists()


def _capture(cfg, name):
    vault.create(cfg, f"Sources/{name}.md", f"{name}\n")
    vault.add_line(cfg, "_meta/index.md", f"- [[Sources/{name}]] — summary")
    vault.add_line(cfg, "_meta/log.md", f"- 2026-12-14 18:00 capture {name}")
    return history.commit(cfg, f"Capture: {name}")["commit"]


def test_undo_of_an_older_capture_drops_only_its_meta_lines(cfg):
    # Every capture appends to _meta/index.md and _meta/log.md, so a later
    # capture's lines sit right after an earlier one's: a plain revert conflicts.
    history.init(cfg)
    vault.seed_meta(cfg)
    history.commit(cfg, "Seed", mark=history.SEED)
    first = _capture(cfg, "First")
    _capture(cfg, "Second")
    out = history.undo(cfg, first)
    assert out["already_undone"] is False
    assert not (cfg.vault_dir / "Sources/First.md").exists()
    assert (cfg.vault_dir / "Sources/Second.md").exists()
    for rel in ("_meta/index.md", "_meta/log.md"):
        text = (cfg.vault_dir / rel).read_text()
        assert "First" not in text and "Second" in text
        assert "<<<<<<<" not in text
    assert not (cfg.git_dir / "REVERT_HEAD").exists()


def test_undo_conflict_outside_meta_is_still_refused(cfg):
    # The meta fix must not paper over a real conflict in a note.
    note = cfg.vault_dir / "30-Resources/AI.md"
    note.parent.mkdir()
    note.write_text("# AI\n")
    history.init(cfg)
    vault.seed_meta(cfg)
    history.commit(cfg, "Seed", mark=history.SEED)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    vault.add_line(cfg, "_meta/log.md", "- 2026-12-14 18:00 capture A")
    sha = history.commit(cfg, "Capture: A")["commit"]
    _capture(cfg, "Later")
    note.write_text("# AI\n\n## Learned\n- agent line, edited on the phone\n")
    with pytest.raises(ToolError) as e:
        history.undo(cfg, sha)
    assert e.value.code == CONFLICT
    assert "capture A" in (cfg.vault_dir / "_meta/log.md").read_text()  # aborted as a whole
    assert "<<<<<<<" not in (cfg.vault_dir / "_meta/log.md").read_text()
    assert not (cfg.git_dir / "REVERT_HEAD").exists()


def test_undo_first_commits_pending_agent_writes_as_the_agent(cfg):
    (cfg.vault_dir / "Mine.md").write_text("v1\n")
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, "Capture: A")["commit"]
    vault.create(cfg, "Sources/b.md", "agent, not committed yet\n")
    (cfg.vault_dir / "Mine.md").write_text("v2 from the phone\n")
    out = history.undo(cfg, sha)
    assert out["files"] == ["Sources/a.md"]
    assert out["pending_commit"]
    assert out["device_commit"]
    assert log(cfg)[:3] == [
        'Hermes|Revert "Capture: A"',
        "Hermes|Agent writes before undo",
        "Devices|Edits from devices",
    ]
    assert changed(cfg, out["pending_commit"]) == ["Sources/b.md"]
    assert journals(cfg) == []
    assert history.commit(cfg, "noop")["commit"] is None
    history.undo(cfg, out["pending_commit"])  # the earlier pending write is undoable
    assert not (cfg.vault_dir / "Sources/b.md").exists()


@pytest.mark.parametrize(
    "rev", ["--output=OUT", "-p", "HEAD", "main", "abcdef", "a" * 41, "ABCDEF12", "abcdef1~1", "abcdef1\n"]
)
def test_undo_accepts_only_commit_hashes(cfg, tmp_path, rev):
    history.init(cfg)
    out = tmp_path / "written-by-git"
    with pytest.raises(ToolError, match="not a commit hash") as e:
        history.undo(cfg, rev.replace("OUT", str(out)))
    assert e.value.code == INVALID
    assert not out.exists()


def test_undo_of_an_unknown_hash(cfg):
    history.init(cfg)
    with pytest.raises(ToolError, match="unknown commit") as e:
        history.undo(cfg, "deadbeef")
    assert e.value.code == INVALID


# repeated agent writes before a commit


def test_two_writes_before_a_commit_are_one_agent_change(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "first\n")
    vault.write(cfg, "Sources/a.md", "second\n")
    sha = history.commit(cfg, "Capture")["commit"]
    assert log(cfg) == ["Hermes|Capture", "Snapshot|Vault before agent v2"]
    history.undo(cfg, sha)
    assert not (cfg.vault_dir / "Sources/a.md").exists()


def test_two_appends_before_a_commit_are_undone_together(cfg):
    note = cfg.vault_dir / "30-Resources/AI.md"
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    for bullet in ("one", "two"):
        h = vault.read(cfg, "30-Resources/AI.md")["hash"]
        vault.append_learned(cfg, "30-Resources/AI.md", bullet, h)
    sha = history.commit(cfg, "Capture")["commit"]
    assert log(cfg) == ["Hermes|Capture", "Snapshot|Vault before agent v2"]
    history.undo(cfg, sha)
    assert note.read_text() == "# AI\n"


def test_owner_edit_between_two_agent_writes_is_kept(cfg):
    note = cfg.vault_dir / "30-Resources/AI.md"
    put(cfg, "30-Resources/AI.md", "# AI\n\nintro\n\nmore prose\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "one", h)
    note.write_text(note.read_text().replace("intro", "intro edited on the phone"))
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "two", h)
    assert log(cfg)[:2] == ["Devices|Edits from devices", "Hermes|Agent writes before a device edit"]
    sha = history.commit(cfg, "Capture")["commit"]
    history.undo(cfg, sha)
    text = note.read_text()
    assert "intro edited on the phone" in text
    assert "- one" in text
    assert "- two" not in text


def test_owner_deleting_a_pending_agent_note_before_it_is_rewritten(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.vault_dir / "Sources/a.md").unlink()
    vault.create(cfg, "Sources/a.md", "agent again\n")
    assert log(cfg)[:2] == ["Devices|Edits from devices", "Hermes|Agent writes before a device edit"]
    out = history.commit(cfg, "Capture")
    assert history.git(cfg, "show", f"{out['commit']}:Sources/a.md").stdout == "agent again\n"


# git isolation and maintenance


def test_git_runs_maintenance_in_the_foreground_without_hooks(cfg):
    cmd = history._git_cmd(cfg, ("status",))
    for opt in (
        "maintenance.autoDetach=false",
        "gc.autoDetach=false",
        "core.hooksPath=/dev/null",
        "core.autocrlf=false",
        "core.fsmonitor=false",
        "core.untrackedCache=false",
    ):
        assert cmd[cmd.index(opt) - 1] == "-c"
    assert cmd[-1] == "status"


def test_git_ignores_the_callers_git_environment(cfg, tmp_path, monkeypatch):
    excludes = tmp_path / "global-excludes"
    excludes.write_text("*.md\n")
    global_cfg = tmp_path / "gitconfig"
    global_cfg.write_text(f"[core]\n\texcludesFile = {excludes}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_cfg))
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere.git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "index"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Mallory")
    history.init(cfg)
    hook = cfg.git_dir / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    vault.create(cfg, "Sources/a.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md"]
    assert log(cfg)[0] == "Hermes|Capture"
    assert not (tmp_path / "elsewhere.git").exists()


def test_interrupted_undo_that_cannot_be_cleaned_up_names_the_fix(cfg, monkeypatch):
    history.init(cfg)
    (cfg.git_dir / "REVERT_HEAD").write_text("0" * 40 + "\n")
    real = history.git

    def failing_abort(c, *args, **kwargs):
        if args[:2] == ("revert", "--abort"):
            return subprocess.CompletedProcess(args, 1, "", "nope")
        return real(c, *args, **kwargs)

    monkeypatch.setattr(history, "git", failing_abort)
    with pytest.raises(ToolError) as e:
        history.commit(cfg, "Capture")
    assert f"git --git-dir={cfg.git_dir} --work-tree={cfg.vault_dir} revert --abort" in str(e.value)


def test_undo_refuses_the_meta_seed(cfg):
    history.init(cfg)
    vault.seed_meta(cfg)
    sha = history.commit(cfg, "Seed _meta", mark=history.SEED)["commit"]
    marks = history.git(cfg, "log", "-1", f"--format=%(trailers:key={history.MARKER},valueonly)", sha)
    assert marks.stdout.split() == ["seed"]
    before = log(cfg)
    with pytest.raises(ToolError) as e:
        history.undo(cfg, sha)
    assert e.value.code == INVALID and str(e.value) == "the _meta seed cannot be undone"
    assert log(cfg) == before
    assert sorted(p.name for p in (cfg.vault_dir / "_meta").iterdir()) == ["inbox.md", "index.md", "log.md"]


# unreadable files


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_an_unreadable_file_does_not_block_history(cfg):
    put(cfg, "Welcome.md", "hi\n")
    put(cfg, "Private/sécret \"x\".md", "secret\n")
    (cfg.vault_dir / "Private/sécret \"x\".md").chmod(0)
    assert history.init(cfg) == {"created": True, "unreadable": ['Private/sécret "x".md']}
    assert tracked(cfg) == ["Welcome.md"]
    put(cfg, "Welcome.md", "edited on the phone\n")
    vault.create(cfg, "Sources/a.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["device_commit"]
    assert out["files"] == ["Sources/a.md"]
    assert out["unreadable"] == ['Private/sécret "x".md']


def test_syncthing_ignore_file_is_not_versioned(cfg):
    (cfg.vault_dir / ".stignore").write_text("*.tmp\n")
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    history.init(cfg)
    assert tracked(cfg) == ["Welcome.md"]


# --- per-writer journals (Phase 2: Hermes and vault-mcp share one history) ---

import dataclasses


def mcp_cfg(cfg):
    return dataclasses.replace(cfg, writer="mcp")


def test_writers_keep_separate_journals(cfg):
    vault.create(cfg, "Sources/a.md", "hermes note\n")  # Hermes, not committed yet
    m = mcp_cfg(cfg)
    vault.create(m, "_meta/x.md", "---\nmaintained_by: agent\n---\nmcp\n")
    done = history.commit(m, "MCP: x", client="vault-mcp (claude-app)")
    assert done["files"] == ["_meta/x.md"]  # Hermes's write stays out
    assert done["device_commit"] is None  # and is not taken for a device edit
    assert done["device_commit_after"] is None
    later = history.commit(cfg, "Capture: a")
    assert later["files"] == ["Sources/a.md"]
    assert later["device_commit"] is None


def test_another_writers_leftover_journal_is_not_a_device_edit(cfg):
    m = mcp_cfg(cfg)
    vault.create(m, "_meta/x.md", "---\nmaintained_by: agent\n---\nmcp\n")
    # An MCP commit that failed half-way leaves its journal as .inflight.
    os.replace(m.pending_file, m.pending_file.with_suffix(".inflight"))
    vault.create(cfg, "Sources/a.md", "hermes note\n")
    done = history.commit(cfg, "Capture: a")
    assert done["files"] == ["Sources/a.md"]
    assert done["device_commit"] is None and done["device_commit_after"] is None
    assert history.commit(m, "MCP: x")["files"] == ["_meta/x.md"]


def test_snapshot_leaves_another_writers_pending_write_alone(cfg):
    vault.create(cfg, "_meta/shared.md", "---\nmaintained_by: agent\n---\nhermes\n")
    m = mcp_cfg(cfg)
    assert history.snapshot_path(m, "_meta/shared.md") is None  # Hermes's, not a device's
    assert history.commit(cfg, "Capture: shared")["files"] == ["_meta/shared.md"]


def test_client_trailer_is_recorded(cfg):
    m = mcp_cfg(cfg)
    vault.create(m, "_meta/y.md", "---\nmaintained_by: agent\n---\ny\n")
    rev = history.commit(m, "MCP: y", client="vault-mcp-work\n(al)")["commit"]
    assert history.commit_client(cfg, rev) == "vault-mcp-work (al)"
    vault.create(cfg, "Sources/b.md", "b\n")
    assert history.commit_client(cfg, history.commit(cfg, "Capture: b")["commit"]) is None


def test_writer_name_is_checked(monkeypatch):
    from second_brain import common

    monkeypatch.setenv("SB_WRITER", "../x")
    with pytest.raises(ToolError):
        common.config()
    monkeypatch.setenv("SB_WRITER", "mcp")
    monkeypatch.setenv("SB_PRIVATE_FOLDERS", '["Journal/", "Health/"]')
    c = common.config()
    assert c.writer == "mcp" and c.pending_file.name == "pending-paths-mcp"
    assert c.private_folders == ("Journal/", "Health/")


def test_a_write_another_writer_built_on_and_committed_is_not_committed_back(cfg):
    vault.create(cfg, "_meta/n.md", "---\nmaintained_by: agent\n---\n# n\n")
    history.commit(cfg, "Seed n")
    vault.add_line(cfg, "_meta/n.md", "hermes")  # Hermes: written, commit later
    m = mcp_cfg(cfg)
    vault.add_line(m, "_meta/n.md", "mcp")  # MCP builds on it and commits at once
    assert history.commit(m, "MCP: n")["files"] == ["_meta/n.md"]
    later = history.commit(cfg, "Capture: n")
    assert later["commit"] is None and later["device_commit_after"] is None
    head = history.git(cfg, "show", "HEAD:_meta/n.md").stdout
    assert head == vault.current(cfg, "_meta/n.md") and head.endswith("hermes\nmcp\n")


def test_a_device_edit_after_the_agent_write_is_still_its_own_commit(cfg):
    vault.create(cfg, "_meta/d.md", "---\nmaintained_by: agent\n---\n# d\n")
    history.commit(cfg, "Seed d")
    vault.add_line(cfg, "_meta/d.md", "agent")
    (cfg.vault_dir / "_meta/d.md").write_text("---\nmaintained_by: agent\n---\n# d\nagent\nphone\n")
    done = history.commit(cfg, "Capture: d")
    assert done["files"] == ["_meta/d.md"] and done["device_commit_after"]


def test_the_lock_holds_across_threads(cfg):
    import threading

    order = []
    inside = threading.Event()

    def other():
        inside.wait()
        with history.locked(cfg):
            order.append("other")

    t = threading.Thread(target=other)
    t.start()
    with history.locked(cfg):
        inside.set()
        t.join(0.5)  # the other thread must wait for us, not walk in
        order.append("main")
    t.join(5)
    assert order == ["main", "other"]


def test_undo_of_an_older_inbox_or_list_line(cfg):
    from second_brain import inbox, lists

    vault.seed_meta(cfg)
    history.commit(cfg, "Seed")
    inbox.add(cfg, kind="fact", text="first", scope="personal", client="c")
    lists.add(cfg, "Books", "Dune", client="c")
    first = history.commit(cfg, "Inbox and list: first")["commit"]
    inbox.add(cfg, kind="fact", text="second", scope="personal", client="c")
    lists.add(cfg, "Books", "Piranesi", client="c")
    history.commit(cfg, "Inbox and list: second")
    history.undo(cfg, first)
    assert [i["text"] for i in inbox.pending(cfg)] == ["second"]
    books = vault.current(cfg, "30-Resources/Lists/Books.md")
    assert vault.frontmatter(books)["type"] == "list" and "# Books" in books
    assert "Piranesi" in books and "Dune" not in books
