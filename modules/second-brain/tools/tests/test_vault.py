import json
import stat

import pytest

from second_brain import history, vault
from second_brain.common import CONFLICT, INVALID, ToolError


def put(cfg, rel, text):
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def journal(cfg):
    return [json.loads(ln) for ln in cfg.pending_file.read_text().split("\n") if ln]


def journaled(cfg):
    return [e["path"] for e in journal(cfg)]


@pytest.mark.parametrize(
    "rel",
    [
        "../etc/passwd.md",
        "/abs.md",
        ".obsidian/app.md",
        "Sources/.hidden.md",
        "Sources/x.txt",
        "",
        "Sources/AC:DC.md",
        "Sources/a?b.md",
        "Sources/a\nb.md",
        "Sources/[x].md",
        "Sources/a#b.md",
    ],
)
def test_normalize_rejects(rel):
    with pytest.raises(ToolError) as e:
        vault.normalize(rel)
    assert e.value.code == INVALID


def test_normalize_names_forbidden_characters():
    with pytest.raises(ToolError, match="forbidden characters"):
        vault.normalize("Sources/AC:DC.md")


def test_normalize_cleans_valid_paths():
    assert vault.normalize("Sources/./a.md") == "Sources/a.md"


@pytest.mark.parametrize("rel", ["Templates/x.md", "40-Archive/x.md", "Welcome.md", "00-Inbox/x.md"])
def test_create_refuses_unwritable_folders(cfg, rel):
    with pytest.raises(ToolError, match="may not write"):
        vault.create(cfg, rel, "hi\n")


def test_create_then_conflict_on_existing(cfg):
    out = vault.create(cfg, "Sources/a.md", "hello\n")
    assert (cfg.vault_dir / "Sources/a.md").read_text() == "hello\n"
    assert out == {"path": "Sources/a.md", "hash": vault.digest("hello\n")}
    with pytest.raises(ToolError) as e:
        vault.create(cfg, "Sources/a.md", "again\n")
    assert e.value.code == CONFLICT


def test_append_learned_creates_section_and_dedupes(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n\nMy own prose.\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    out = vault.append_learned(cfg, "30-Resources/AI.md", "Verification beats autonomy ([[Sources/x]])", h)
    assert (cfg.vault_dir / "30-Resources/AI.md").read_text() == (
        "# AI\n\nMy own prose.\n\n## Learned\n- Verification beats autonomy ([[Sources/x]])\n"
    )
    again = vault.append_learned(
        cfg, "30-Resources/AI.md", "- Verification beats autonomy ([[Sources/x]])", out["hash"]
    )
    assert again["unchanged"] is True


def test_append_learned_goes_to_end_of_existing_section(cfg):
    put(cfg, "20-Areas/Craft.md", "# Craft\n\n## Learned\n- one\n\n## Later\ntext\n")
    h = vault.read(cfg, "20-Areas/Craft.md")["hash"]
    vault.append_learned(cfg, "20-Areas/Craft.md", "two", h)
    assert (cfg.vault_dir / "20-Areas/Craft.md").read_text() == (
        "# Craft\n\n## Learned\n- one\n- two\n\n## Later\ntext\n"
    )


def test_stale_hash_is_a_conflict_and_changes_nothing(cfg):
    put(cfg, "30-Resources/AI.md", "v1\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    put(cfg, "30-Resources/AI.md", "v2 edited on the phone\n")
    with pytest.raises(ToolError) as e:
        vault.append_learned(cfg, "30-Resources/AI.md", "x", h)
    assert e.value.code == CONFLICT
    assert (cfg.vault_dir / "30-Resources/AI.md").read_text() == "v2 edited on the phone\n"


def test_replace_only_agent_maintained_notes(cfg):
    put(cfg, "30-Resources/Mine.md", "# Mine\n")
    with pytest.raises(ToolError, match="not agent-maintained"):
        vault.replace(
            cfg,
            "30-Resources/Mine.md",
            "---\nmaintained_by: agent\n---\nx\n",
            vault.read(cfg, "30-Resources/Mine.md")["hash"],
        )
    agent = "---\nmaintained_by: agent\n---\n# Topic\n"
    put(cfg, "30-Resources/Topic.md", agent)
    h = vault.read(cfg, "30-Resources/Topic.md")["hash"]
    with pytest.raises(ToolError, match="keep maintained_by"):
        vault.replace(cfg, "30-Resources/Topic.md", "# Topic without frontmatter\n", h)
    vault.replace(cfg, "30-Resources/Topic.md", agent + "\nMore.\n", h)
    assert (cfg.vault_dir / "30-Resources/Topic.md").read_text().endswith("More.\n")


def test_writes_are_journaled_for_the_next_commit(cfg):
    vault.create(cfg, "Sources/a.md", "a\n")
    vault.create(cfg, "Sources/b.md", "b\n")
    assert journaled(cfg) == ["Sources/a.md", "Sources/b.md"]


def test_search_ranks_filename_matches_and_skips_hidden(cfg):
    put(cfg, "30-Resources/Sourdough.md", "starter feeding\n")
    put(cfg, "Sources/bread.md", "a note about sourdough starter\n")
    put(cfg, ".obsidian/sourdough.md", "sourdough\n")
    results = vault.search(cfg, "sourdough")["results"]
    assert [r["path"] for r in results] == ["30-Resources/Sourdough.md", "Sources/bread.md"]
    assert results[1]["lines"] == ["a note about sourdough starter"]


def test_seed_meta_creates_agent_maintained_index_and_log(cfg):
    assert vault.seed_meta(cfg) == ["_meta/index.md", "_meta/log.md", "_meta/inbox.md"]
    assert vault.read(cfg, "_meta/index.md")["maintained_by"] == "agent"
    assert vault.seed_meta(cfg) == []


def test_append_learned_flattens_bullet_to_one_line(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "x\n## Injected", h)
    lines = (cfg.vault_dir / "30-Resources/AI.md").read_text().splitlines()
    assert "- x ## Injected" in lines
    assert "## Injected" not in lines


@pytest.mark.parametrize("bullet", ["", "   ", "- ", "\n\t"])
def test_append_learned_rejects_empty_bullet(cfg, bullet):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    with pytest.raises(ToolError, match="empty bullet") as e:
        vault.append_learned(cfg, "30-Resources/AI.md", bullet, h)
    assert e.value.code == INVALID


def test_exclusive_write_refuses_existing_file(cfg):
    put(cfg, "Sources/a.md", "original\n")
    with pytest.raises(ToolError, match="already exists") as e:
        vault.write(cfg, "Sources/a.md", "clobber\n", exclusive=True)
    assert e.value.code == CONFLICT
    assert (cfg.vault_dir / "Sources/a.md").read_text() == "original\n"
    assert not list((cfg.vault_dir / "Sources").glob(".sb-tmp-*"))
    assert not cfg.pending_file.exists()


def test_exclusive_write_creates_and_cleans_up(cfg):
    vault.write(cfg, "Sources/new.md", "n\n", exclusive=True)
    assert (cfg.vault_dir / "Sources/new.md").read_text() == "n\n"
    assert not list((cfg.vault_dir / "Sources").glob(".sb-tmp-*"))
    assert journaled(cfg) == ["Sources/new.md"]


def test_seed_meta_keeps_existing_files(cfg):
    put(cfg, "_meta/index.md", "mine\n")
    assert vault.seed_meta(cfg) == ["_meta/log.md", "_meta/inbox.md"]
    assert (cfg.vault_dir / "_meta/index.md").read_text() == "mine\n"


def test_crlf_note_stays_crlf(cfg):
    (cfg.vault_dir / "30-Resources").mkdir(parents=True)
    path = cfg.vault_dir / "30-Resources/Win.md"
    path.write_bytes(b"# Win\r\n\r\n## Learned\r\n- one\r\n\r\n## Later\r\ntext\r\n")
    h = vault.read(cfg, "30-Resources/Win.md")["hash"]
    out = vault.append_learned(cfg, "30-Resources/Win.md", "two", h)
    assert path.read_bytes() == b"# Win\r\n\r\n## Learned\r\n- one\r\n- two\r\n\r\n## Later\r\ntext\r\n"
    again = vault.append_learned(cfg, "30-Resources/Win.md", "two", out["hash"])
    assert again["unchanged"] is True


def test_crlf_new_learned_section_stays_crlf(cfg):
    (cfg.vault_dir / "30-Resources").mkdir(parents=True)
    path = cfg.vault_dir / "30-Resources/Win.md"
    path.write_bytes(b"# Win\r\n\r\nprose\r\n")
    h = vault.read(cfg, "30-Resources/Win.md")["hash"]
    vault.append_learned(cfg, "30-Resources/Win.md", "x", h)
    data = path.read_bytes()
    assert data == b"# Win\r\n\r\nprose\r\n\r\n## Learned\r\n- x\r\n"
    assert all(line.endswith(b"\r") for line in data.split(b"\n")[:-1])


def test_heading_with_trailing_whitespace_is_not_duplicated():
    text = "# N\n\n## Learned \n- one\n\n## Later\n"
    assert vault.insert_under_heading(text, "## Learned", "- two") == (
        "# N\n\n## Learned \n- one\n- two\n\n## Later\n"
    )
    crlf = "# N\r\n## Learned\t\r\n- one\r\n"
    assert vault.insert_under_heading(crlf, "## Learned", "- two") == "# N\r\n## Learned\t\r\n- one\r\n- two\r\n"


def test_replace_recognizes_crlf_frontmatter(cfg):
    (cfg.vault_dir / "30-Resources").mkdir(parents=True)
    path = cfg.vault_dir / "30-Resources/Topic.md"
    agent = b"---\r\nmaintained_by: agent\r\n---\r\n# Topic\r\n"
    path.write_bytes(agent)
    note = vault.read(cfg, "30-Resources/Topic.md")
    assert note["maintained_by"] == "agent"
    new = agent.decode() + "More.\r\n"
    vault.replace(cfg, "30-Resources/Topic.md", new, note["hash"])
    assert path.read_bytes() == new.encode()


def test_non_utf8_note_is_invalid(cfg):
    (cfg.vault_dir / "30-Resources").mkdir(parents=True)
    (cfg.vault_dir / "30-Resources/Bad.md").write_bytes(b"\xff\xfe bad")
    with pytest.raises(ToolError, match="not UTF-8") as e:
        vault.read(cfg, "30-Resources/Bad.md")
    assert e.value.code == INVALID


def test_h1_ends_the_learned_section(cfg):
    put(cfg, "20-Areas/A.md", "# A\n## Learned\n- one\n# B\ntext\n")
    h = vault.read(cfg, "20-Areas/A.md")["hash"]
    vault.append_learned(cfg, "20-Areas/A.md", "two", h)
    assert (cfg.vault_dir / "20-Areas/A.md").read_text() == "# A\n## Learned\n- one\n- two\n# B\ntext\n"


def test_append_and_replace_are_journaled(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    agent = "---\nmaintained_by: agent\n---\n# Topic\n"
    put(cfg, "30-Resources/Topic.md", agent)
    vault.append_learned(cfg, "30-Resources/AI.md", "x", vault.read(cfg, "30-Resources/AI.md")["hash"])
    vault.replace(
        cfg, "30-Resources/Topic.md", agent + "More.\n", vault.read(cfg, "30-Resources/Topic.md")["hash"]
    )
    assert journaled(cfg) == ["30-Resources/AI.md", "30-Resources/Topic.md"]


def test_conflict_leaves_journal_untouched(cfg):
    put(cfg, "30-Resources/AI.md", "v1\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    put(cfg, "30-Resources/AI.md", "v2\n")
    with pytest.raises(ToolError):
        vault.append_learned(cfg, "30-Resources/AI.md", "x", h)
    with pytest.raises(ToolError):
        vault.replace(cfg, "30-Resources/AI.md", "---\nmaintained_by: agent\n---\n", h)
    assert not cfg.pending_file.exists()


def test_written_files_are_group_writable(cfg):
    vault.create(cfg, "Sources/a.md", "a\n")
    assert stat.S_IMODE((cfg.vault_dir / "Sources/a.md").stat().st_mode) == 0o660


def test_journal_records_the_exact_bytes_written(cfg):
    text = "crlf\r\nand   unicode\n"
    vault.create(cfg, "Sources/a b.md", text)
    [entry] = journal(cfg)
    assert entry["path"] == "Sources/a b.md"
    assert " " not in cfg.pending_file.read_text()  # one entry per line, whatever the path
    blob = history.git(cfg, "cat-file", "blob", entry["post"]).stdout
    assert blob == text


def test_owner_edit_is_snapshotted_before_the_agent_writes(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    history.init(cfg)
    put(cfg, "30-Resources/AI.md", "# AI\nfrom the phone\n")
    put(cfg, "Sources/other.md", "also from the phone, committed later\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    vault.append_learned(cfg, "30-Resources/AI.md", "agent line", h)
    assert history.git(cfg, "log", "--format=%an|%s").stdout.splitlines() == [
        "Devices|Edits from devices",
        "Snapshot|Vault before agent v2",
    ]
    assert history.git(cfg, "show", "--name-only", "--format=", "HEAD").stdout == "30-Resources/AI.md\n"
    head = history.git(cfg, "show", "HEAD:30-Resources/AI.md").stdout
    assert head == "# AI\nfrom the phone\n"


def test_write_waits_for_the_vault_lock(cfg, monkeypatch):
    import fcntl
    import os

    monkeypatch.setattr(history, "LOCK_TIMEOUT", 0.5)
    cfg.state_dir.mkdir()
    fd = os.open(cfg.state_dir / "vault.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(ToolError, match="vault is busy") as e:
            vault.create(cfg, "Sources/a.md", "a\n")
        assert e.value.code == 1
    finally:
        os.close(fd)
    assert not (cfg.vault_dir / "Sources/a.md").exists()
    vault.create(cfg, "Sources/a.md", "a\n")


def test_owner_edit_during_the_write_is_not_overwritten(cfg, monkeypatch):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    h = vault.read(cfg, "30-Resources/AI.md")["hash"]
    real = history.store_blob

    def owner_edits_meanwhile(c, text):
        put(cfg, "30-Resources/AI.md", "# AI\nphone\n")
        return real(c, text)

    monkeypatch.setattr(history, "store_blob", owner_edits_meanwhile)
    with pytest.raises(ToolError, match="changed since it was read") as e:
        vault.append_learned(cfg, "30-Resources/AI.md", "x", h)
    assert e.value.code == CONFLICT
    assert (cfg.vault_dir / "30-Resources/AI.md").read_text() == "# AI\nphone\n"
    assert not cfg.pending_file.exists()
    assert not list((cfg.vault_dir / "30-Resources").glob(".sb-tmp-*"))


def test_note_created_during_the_create_is_not_overwritten(cfg, monkeypatch):
    real = history.store_blob

    def owner_creates_meanwhile(c, text):
        put(cfg, "Sources/a.md", "phone\n")
        return real(c, text)

    monkeypatch.setattr(history, "store_blob", owner_creates_meanwhile)
    with pytest.raises(ToolError) as e:
        vault.create(cfg, "Sources/a.md", "agent\n")
    assert e.value.code == CONFLICT
    assert (cfg.vault_dir / "Sources/a.md").read_text() == "phone\n"
    assert not cfg.pending_file.exists()


# add_line

AGENT_NOTE = "---\nmaintained_by: agent\n---\n# Index\n\n- [[Sources/A]] — a\n"


def test_add_line_appends_to_an_agent_note(cfg):
    put(cfg, "_meta/index.md", AGENT_NOTE)
    out = vault.add_line(cfg, "_meta/index.md", "- [[Sources/B]] — b")
    text = (cfg.vault_dir / "_meta/index.md").read_text()
    assert text == AGENT_NOTE + "- [[Sources/B]] — b\n"
    assert out == {"path": "_meta/index.md", "hash": vault.digest(text)}
    assert journaled(cfg) == ["_meta/index.md"]


@pytest.mark.parametrize("ending", ["", "\n\n\n"])
def test_add_line_leaves_exactly_one_newline_before_the_line(cfg, ending):
    put(cfg, "_meta/log.md", AGENT_NOTE.rstrip("\n") + ending)
    vault.add_line(cfg, "_meta/log.md", "x")
    assert (cfg.vault_dir / "_meta/log.md").read_text() == AGENT_NOTE + "x\n"


def test_add_line_refuses_the_owners_notes(cfg):
    put(cfg, "30-Resources/AI.md", "# AI\n")
    with pytest.raises(ToolError) as e:
        vault.add_line(cfg, "30-Resources/AI.md", "x")
    assert e.value.code == INVALID and "use append for the owner's notes" in str(e.value)
    assert (cfg.vault_dir / "30-Resources/AI.md").read_text() == "# AI\n"
    assert not cfg.pending_file.exists()


@pytest.mark.parametrize(("rel", "message"), [("_meta/none.md", "no such note"), ("Templates/T.md", "may not write")])
def test_add_line_refuses_missing_and_unwritable_notes(cfg, rel, message):
    put(cfg, "Templates/T.md", AGENT_NOTE)
    with pytest.raises(ToolError) as e:
        vault.add_line(cfg, rel, "x")
    assert e.value.code == INVALID and message in str(e.value)


def test_add_line_flattens_to_one_line(cfg):
    put(cfg, "_meta/log.md", AGENT_NOTE)
    vault.add_line(cfg, "_meta/log.md", "  2026-12-06 10:00\n\n## capture\tA  ")
    assert (cfg.vault_dir / "_meta/log.md").read_text().endswith("\n- [[Sources/A]] — a\n2026-12-06 10:00 ## capture A\n")


@pytest.mark.parametrize("line", ["", "  ", "\n\t"])
def test_add_line_refuses_an_empty_line(cfg, line):
    put(cfg, "_meta/log.md", AGENT_NOTE)
    with pytest.raises(ToolError) as e:
        vault.add_line(cfg, "_meta/log.md", line)
    assert e.value.code == INVALID
    assert (cfg.vault_dir / "_meta/log.md").read_text() == AGENT_NOTE


def test_add_line_keeps_crlf(cfg):
    path = cfg.vault_dir / "_meta/index.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(AGENT_NOTE.replace("\n", "\r\n").encode())
    vault.add_line(cfg, "_meta/index.md", "x")
    assert path.read_bytes() == (AGENT_NOTE + "x\n").replace("\n", "\r\n").encode()


def test_add_line_retries_when_a_device_edit_lands_mid_write(cfg, monkeypatch):
    put(cfg, "_meta/log.md", AGENT_NOTE)
    real = history.snapshot_path
    calls = []

    def device_edit_then_snapshot(cfg_, rel):
        calls.append(rel)
        if len(calls) == 1:
            put(cfg, "_meta/log.md", AGENT_NOTE + "from the phone\n")
        return real(cfg_, rel)

    monkeypatch.setattr(history, "snapshot_path", device_edit_then_snapshot)
    vault.add_line(cfg, "_meta/log.md", "agent")
    assert len(calls) == 2
    assert (cfg.vault_dir / "_meta/log.md").read_text() == AGENT_NOTE + "from the phone\nagent\n"


def test_add_line_gives_up_with_conflict_after_repeated_device_edits(cfg, monkeypatch):
    put(cfg, "_meta/log.md", AGENT_NOTE)
    real = history.snapshot_path
    calls = []

    def always_edit(cfg_, rel):
        calls.append(rel)
        put(cfg, "_meta/log.md", AGENT_NOTE + f"edit {len(calls)}\n")
        return real(cfg_, rel)

    monkeypatch.setattr(history, "snapshot_path", always_edit)
    with pytest.raises(ToolError) as e:
        vault.add_line(cfg, "_meta/log.md", "agent")
    assert e.value.code == CONFLICT
    assert len(calls) == vault.ATTEMPTS
    assert (cfg.vault_dir / "_meta/log.md").read_text() == AGENT_NOTE + "edit 3\n"
