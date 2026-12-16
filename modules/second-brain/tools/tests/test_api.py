import inspect
import os
import time

import pytest

from second_brain import api, history, inbox, vault
from second_brain.common import INVALID, ToolError

ME = api.Caller("vault-mcp", "personal")
WORK = api.Caller("vault-mcp-work", "work", agent="al")
SHARED = "---\naccess: shared\n---\n"


def test_work_cannot_tell_a_personal_note_from_a_missing_one(cfg):
    vault.create(cfg, "30-Resources/Secret.md", "# s\n")
    vault.create(cfg, "30-Resources/Open.md", SHARED + "# o\n")
    with pytest.raises(ToolError) as hidden:
        api.read(cfg, WORK, "30-Resources/Secret.md")
    with pytest.raises(ToolError) as missing:
        api.read(cfg, WORK, "30-Resources/Nope.md")
    assert str(hidden.value).replace("Secret", "X") == str(missing.value).replace("Nope", "X")
    assert hidden.value.code == missing.value.code == INVALID
    assert api.read(cfg, WORK, "30-Resources/Open.md")["text"].endswith("# o\n")
    assert api.read(cfg, ME, "30-Resources/Secret.md")["hash"]


def test_work_is_forced_to_work_scope(cfg):
    vault.seed_meta(cfg)
    api.remember(cfg, WORK, "Prefers small PRs.", scope="personal")
    [item] = inbox.pending(cfg)
    assert item["scope"] == "work" and item["client"] == "vault-mcp-work (al)"


def test_every_write_commits_with_the_client(cfg):
    vault.seed_meta(cfg)
    for out in (
        api.remember(cfg, ME, "a fact", scope="personal"),
        api.capture(cfg, ME, "https://ex.com/x", scope="personal", comment="read later"),
        api.dump(cfg, ME, "thoughts", scope="personal"),
        api.add_to_list(cfg, ME, "Books", "Piranesi"),
    ):
        assert out["commit"] and history.commit_client(cfg, out["commit"]) == "vault-mcp"


def test_a_duplicate_list_item_makes_no_commit(cfg):
    api.add_to_list(cfg, ME, "Books", "Piranesi")
    assert "commit" not in api.add_to_list(cfg, ME, "books", "piranesi")


def test_undo_only_own_writes(cfg):
    vault.seed_meta(cfg)
    mine = api.remember(cfg, ME, "mine", scope="personal")["commit"]
    theirs = api.remember(cfg, WORK, "theirs", scope="work")["commit"]
    with pytest.raises(ToolError) as err:
        api.undo(cfg, ME, theirs)
    assert err.value.code == INVALID
    vault.create(cfg, "Sources/h.md", "# h\n")
    hermes = history.commit(cfg, "Capture: h")["commit"]
    with pytest.raises(ToolError):
        api.undo(cfg, ME, hermes)  # a Hermes capture has no client
    with pytest.raises(ToolError):
        api.undo(cfg, ME, "HEAD")
    api.undo(cfg, ME, mine)
    assert [i["text"] for i in inbox.pending(cfg)] == ["theirs"]


def test_briefing(cfg):
    vault.create(cfg, "_meta/briefs/2026-12-14.md", "# old personal\n")
    vault.create(cfg, "_meta/briefs/2026-12-15.md", "# personal\n")
    vault.create(cfg, "_meta/briefs/2026-12-15 work.md", SHARED + "# work\n")
    vault.create(cfg, "_meta/briefs/notes.md", "# not a brief\n")
    vault.create(cfg, "30-Resources/About me.md", SHARED + "# about\n")
    vault.create(cfg, "30-Resources/About me (personal).md", "# about, personal\n")
    w = api.briefing(cfg, WORK)
    assert w["date"] == "2026-12-15" and w["stale"] is True
    assert [t.splitlines()[-1] for t in w["brief"]] == ["# work"]
    assert [t.splitlines()[-1] for t in w["about_me"]] == ["# about"]
    p = api.briefing(cfg, ME)
    assert [t.splitlines()[-1] for t in p["brief"]] == ["# work", "# personal"]
    assert [t.splitlines()[-1] for t in p["about_me"]] == ["# about", "# about, personal"]


def test_briefing_hides_an_unshared_work_brief(cfg):
    vault.create(cfg, "_meta/briefs/2026-12-15 work.md", "# not marked shared\n")
    assert api.briefing(cfg, WORK)["brief"] == []


def test_lists_and_work(cfg):
    api.add_to_list(cfg, ME, "Date places", "Bar Mercurio")
    for name in ("Date places", "date places"):
        with pytest.raises(ToolError) as err:
            api.add_to_list(cfg, WORK, name, "Somewhere")
        assert err.value.code == INVALID and "no such list" in str(err.value)
    out = api.add_to_list(cfg, WORK, "Reading", "SICP")
    assert vault.frontmatter(vault.current(cfg, out["path"]))["access"] == "shared"
    assert api.add_to_list(cfg, WORK, "reading", "Refactoring")["commit"]
    assert api.list_names(cfg, WORK) == ["Reading"]
    assert api.list_names(cfg, ME) == ["Date places", "Reading"]


def test_recent(cfg):
    vault.create(cfg, "Sources/2026-12-15 New.md", "---\naccess: shared\ntype: article\n---\n# n\n")
    vault.create(cfg, "30-Resources/Old.md", SHARED + "# o\n")
    old = time.time() - 30 * 86400
    os.utime(cfg.vault_dir / "30-Resources/Old.md", (old, old))
    vault.create(cfg, "30-Resources/Private.md", "# p\n")
    vault.create(cfg, "_meta/log.md", "---\nmaintained_by: agent\naccess: shared\n---\n")
    assert [r["path"] for r in api.recent(cfg, WORK)] == ["Sources/2026-12-15 New.md"]
    assert {r["path"] for r in api.recent(cfg, ME)} == {"Sources/2026-12-15 New.md", "30-Resources/Private.md"}
    assert [r["path"] for r in api.recent(cfg, ME, folder="30-Resources")] == ["30-Resources/Private.md"]
    for bad in ("../x", ".obsidian"):
        with pytest.raises(ToolError):
            api.recent(cfg, ME, folder=bad)
    with pytest.raises(ToolError):
        api.recent(cfg, ME, days=0)


def test_agent_names_are_checked():
    assert api.with_agent(ME, "claude-code").label == "vault-mcp (claude-code)"
    with pytest.raises(ToolError):
        api.with_agent(ME, "x)\nSb-Client: vault-mcp")


def test_no_write_takes_a_path():
    for f in (api.remember, api.capture, api.dump, api.add_to_list, api.undo, api.add_task, api.complete_task):
        assert "path" not in inspect.signature(f).parameters
