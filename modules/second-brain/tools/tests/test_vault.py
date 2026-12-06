import pytest

from second_brain import vault
from second_brain.common import CONFLICT, INVALID, ToolError


def put(cfg, rel, text):
    path = cfg.vault_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.mark.parametrize(
    "rel", ["../etc/passwd.md", "/abs.md", ".obsidian/app.md", "Sources/.hidden.md", "Sources/x.txt", ""]
)
def test_normalize_rejects(rel):
    with pytest.raises(ToolError) as e:
        vault.normalize(rel)
    assert e.value.code == INVALID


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
    assert cfg.pending_file.read_text().splitlines() == ["Sources/a.md", "Sources/b.md"]


def test_search_ranks_filename_matches_and_skips_hidden(cfg):
    put(cfg, "30-Resources/Sourdough.md", "starter feeding\n")
    put(cfg, "Sources/bread.md", "a note about sourdough starter\n")
    put(cfg, ".obsidian/sourdough.md", "sourdough\n")
    results = vault.search(cfg, "sourdough")["results"]
    assert [r["path"] for r in results] == ["30-Resources/Sourdough.md", "Sources/bread.md"]
    assert results[1]["lines"] == ["a note about sourdough starter"]


def test_seed_meta_creates_agent_maintained_index_and_log(cfg):
    assert vault.seed_meta(cfg) == ["_meta/index.md", "_meta/log.md"]
    assert vault.read(cfg, "_meta/index.md")["maintained_by"] == "agent"
    assert vault.seed_meta(cfg) == []
