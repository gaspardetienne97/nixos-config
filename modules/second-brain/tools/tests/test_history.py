import pytest

from second_brain import history, vault
from second_brain.common import CONFLICT, INVALID, ToolError


def log(cfg):
    return history.git(cfg, "log", "--format=%an|%s").stdout.splitlines()


def inflight(cfg):
    return cfg.pending_file.with_suffix(".inflight")


def tracked(cfg, rev="HEAD"):
    out = history.git(cfg, "ls-tree", "-r", "-z", "--name-only", rev).stdout
    return [p for p in out.split("\0") if p]


def put(cfg, rel, text):
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_init_is_idempotent_and_keeps_git_out_of_the_vault(cfg):
    (cfg.vault_dir / "Welcome.md").write_text("hi\n")
    assert history.init(cfg) == {"created": True}
    assert history.init(cfg) == {"created": False}
    assert not (cfg.vault_dir / ".git").exists()
    assert log(cfg) == ["Hermes|Vault before agent v2"]


def test_init_starts_with_an_empty_journal(cfg):
    cfg.state_dir.mkdir()
    cfg.pending_file.write_text("Sources/a.md\n")
    inflight(cfg).write_text("Sources/b.md\n")
    history.init(cfg)
    assert not cfg.pending_file.exists()
    assert not inflight(cfg).exists()


def test_commit_separates_device_edits_from_agent_writes(cfg):
    (cfg.vault_dir / "Mine.md").write_text("v1\n")
    history.init(cfg)
    (cfg.vault_dir / "Mine.md").write_text("v2 from the phone\n")
    vault.create(cfg, "Sources/a.md", "agent\n")
    out = history.commit(cfg, "Capture: A")
    assert out["files"] == ["Sources/a.md"]
    assert out["device_commit"]
    assert log(cfg)[:2] == ["Hermes|Capture: A", "Devices|Edits from devices"]
    assert not cfg.pending_file.exists()
    assert not inflight(cfg).exists()
    assert cfg.scan_request.exists()


def test_commit_with_nothing_to_do(cfg):
    history.init(cfg)
    assert history.commit(cfg, "noop") == {"commit": None, "device_commit": None, "files": []}
    assert not cfg.scan_request.exists()


def test_journaled_paths_are_literal_not_globs(cfg):
    history.init(cfg)
    put(cfg, "Sources/a?.md", "agent\n")
    put(cfg, "Sources/ab.md", "phone\n")
    cfg.pending_file.write_text("Sources/a?.md\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a?.md"]
    assert history.git(cfg, "show", "--name-only", "--format=", out["device_commit"]).stdout.split() == [
        "Sources/ab.md"
    ]


def test_journal_lines_split_only_on_newlines(cfg):
    history.init(cfg)
    rel = "Sources/a\u2028b\x85c.md"
    vault.create(cfg, rel, "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == [rel]
    assert out["device_commit"] is None


def test_journaled_note_deleted_before_commit_does_not_block(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.vault_dir / "Sources/a.md").unlink()
    assert history.commit(cfg, "Capture") == {"commit": None, "device_commit": None, "files": []}
    assert not cfg.pending_file.exists()
    assert not inflight(cfg).exists()


def test_journaled_note_renamed_on_the_phone_before_commit(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    (cfg.vault_dir / "Sources/a.md").rename(cfg.vault_dir / "Sources/b.md")
    vault.create(cfg, "Sources/c.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/c.md"]
    assert out["device_commit"]
    assert "Sources/b.md" in tracked(cfg)


def test_tracked_journaled_note_deleted_on_the_phone_is_an_agent_deletion(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    (cfg.vault_dir / "30-Resources/AI.md").unlink()
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["30-Resources/AI.md"]
    assert out["device_commit"] is None
    assert "30-Resources/AI.md" not in tracked(cfg)


def test_journal_of_a_crashed_commit_is_committed_next_time(cfg, monkeypatch):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")

    def boom(*_args):
        raise ToolError("disk full")

    monkeypatch.setattr(history, "_commit_device_edits", boom)
    with pytest.raises(ToolError, match="disk full"):
        history.commit(cfg, "Capture: A")
    assert not cfg.pending_file.exists()
    assert inflight(cfg).read_text() == "Sources/a.md\n"
    monkeypatch.undo()

    vault.create(cfg, "Sources/b.md", "agent\n")
    out = history.commit(cfg, "Capture: B")
    assert out["files"] == ["Sources/a.md", "Sources/b.md"]
    assert out["device_commit"] is None
    assert not cfg.pending_file.exists()
    assert not inflight(cfg).exists()


def test_leftover_inflight_is_merged_not_overwritten(cfg):
    history.init(cfg)
    put(cfg, "Sources/a.md", "agent\n")
    inflight(cfg).write_text("Sources/a.md\n")
    vault.create(cfg, "Sources/b.md", "agent\n")
    out = history.commit(cfg, "Capture")
    assert out["files"] == ["Sources/a.md", "Sources/b.md"]
    assert out["device_commit"] is None


def test_undo_reverts_an_agent_commit(cfg):
    history.init(cfg)
    vault.create(cfg, "Sources/a.md", "agent\n")
    sha = history.commit(cfg, "Capture: A")["commit"]
    out = history.undo(cfg, sha)
    assert not (cfg.vault_dir / "Sources/a.md").exists()
    assert out["files"] == ["Sources/a.md"]


def test_undo_refuses_device_commits(cfg):
    (cfg.vault_dir / "Mine.md").write_text("v1\n")
    history.init(cfg)
    (cfg.vault_dir / "Mine.md").write_text("v2\n")
    device = history.commit(cfg, "unused")["device_commit"]
    with pytest.raises(ToolError, match="not made by the agent"):
        history.undo(cfg, device)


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
    assert "edited on the phone" in note.read_text()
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
    assert history.git(cfg, "show", "--name-only", "--format=", out["pending_commit"]).stdout.split() == [
        "Sources/b.md"
    ]
    assert not cfg.pending_file.exists()
    assert history.commit(cfg, "noop")["commit"] is None
    history.undo(cfg, out["pending_commit"])  # the earlier pending write is undoable
    assert not (cfg.vault_dir / "Sources/b.md").exists()


@pytest.mark.parametrize("rev", ["--output=OUT", "-p", "HEAD", "main", "abc", "a" * 41, "ABCDEF12", "abcd~1"])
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
