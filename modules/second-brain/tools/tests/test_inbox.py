import pytest

from second_brain import inbox, vault
from second_brain.common import INVALID, ToolError


@pytest.fixture
def seeded(cfg):
    vault.seed_meta(cfg)
    return cfg


def test_add_and_pending(seeded):
    cfg = seeded
    a = inbox.add(cfg, kind="fact", text="Prefers small PRs.\nAlways.", scope="work", client="al", topic="work-style")
    b = inbox.add(cfg, kind="link", text="worth a read", scope="personal", client="claude-app", url="https://ex.com/a")
    items = inbox.pending(cfg)
    assert [i["id"] for i in items] == [a["id"], b["id"]]
    assert items[0]["text"] == "Prefers small PRs. Always."  # one line
    assert items[0]["topic"] == "work-style" and items[0]["scope"] == "work" and items[0]["client"] == "al"
    assert items[1]["url"] == "https://ex.com/a" and items[1]["text"] == "worth a read" and items[1]["topic"] is None
    assert [i["id"] for i in inbox.pending(cfg, kinds={"link", "dump"})] == [b["id"]]


def test_line_format(seeded):
    inbox.add(seeded, kind="fact", text="x", scope="personal", client="claude-app", topic="guitars", now="2026-12-14 21:03")
    assert vault.current(seeded, inbox.INBOX).endswith(
        "\n- 2026-12-14 21:03 · personal · claude-app · fact · topic: guitars · x\n"
    )


def test_a_link_without_comment(seeded):
    a = inbox.add(seeded, kind="link", text="", scope="personal", client="c", url="https://ex.com/b")
    [item] = inbox.pending(seeded)
    assert item["id"] == a["id"] and item["url"] == "https://ex.com/b" and item["text"] == ""


@pytest.mark.parametrize(
    ("kind", "text", "url"),
    [
        ("fact", "x" * 4001, None),
        ("dump", "x" * 20001, None),
        ("link", "ok", "ftp://x"),
        ("link", "ok", None),
        ("nope", "x", None),
        ("fact", "  ", None),
    ],
)
def test_refusals(seeded, kind, text, url):
    with pytest.raises(ToolError) as err:
        inbox.add(seeded, kind=kind, text=text, scope="personal", client="c", url=url)
    assert err.value.code == INVALID


def test_separators_in_fields(seeded):
    inbox.add(seeded, kind="fact", text="a · b · fact · c", scope="personal", client="x · fact · y", topic="t · u")
    [item] = inbox.pending(seeded)
    assert item["text"] == "a · b · fact · c" and item["client"] == "x - fact - y" and item["topic"] == "t - u"


def test_done_moves_items_to_the_archive(seeded):
    cfg = seeded
    a = inbox.add(cfg, kind="fact", text="one", scope="personal", client="c")
    b = inbox.add(cfg, kind="fact", text="two", scope="personal", client="c")
    assert inbox.done(cfg, [a["id"]], outcome="→ [[About me (personal)]]", now="2026-12-15 03:01") == {"done": [a["id"]]}
    assert [i["id"] for i in inbox.pending(cfg)] == [b["id"]]  # ids stay stable
    archive = vault.current(cfg, "_meta/inbox-archive/2026-12.md")
    assert vault.frontmatter(archive) == {"maintained_by": "agent", "access": "personal"}
    line = archive.splitlines()[-1]
    assert "· one" in line and line.endswith("— filed 2026-12-15 03:01 → [[About me (personal)]]")


def test_done_unknown_id_changes_nothing(seeded):
    a = inbox.add(seeded, kind="fact", text="one", scope="personal", client="c")
    with pytest.raises(ToolError) as err:
        inbox.done(seeded, [a["id"], "0123456789"], outcome="x")
    assert err.value.code == INVALID
    assert [i["id"] for i in inbox.pending(seeded)] == [a["id"]]
