import pytest

from second_brain import lists, vault
from second_brain.common import INVALID, ToolError


def test_add_creates_then_appends(cfg):
    r = lists.add(cfg, "Date places", "Bar Mercurio", note="wine bar, tiny", client="claude-app", today="2026-12-14")
    assert r["created"] is True and r["list"] == "Date places"
    lists.add(cfg, "Date places", "Kayak at sunset", client="hermes", today="2026-12-14")
    text = vault.current(cfg, "30-Resources/Lists/Date places.md")
    assert vault.frontmatter(text) == {"maintained_by": "agent", "access": "personal", "type": "list"}
    assert "- [ ] Bar Mercurio — wine bar, tiny (2026-12-14, claude-app)" in text
    assert text.endswith("- [ ] Kayak at sunset (2026-12-14, hermes)\n")


def test_a_work_client_creates_a_shared_list(cfg):
    lists.add(cfg, "Reading", "SICP", client="al", access="shared")
    assert vault.frontmatter(vault.current(cfg, "30-Resources/Lists/Reading.md"))["access"] == "shared"


def test_duplicate_item_is_not_added_twice(cfg):
    lists.add(cfg, "Guitar hunt", "Fender Telecaster '72 reissue", note="sunburst", client="a")
    r = lists.add(cfg, "guitar hunt", "fender  telecaster '72 reissue", client="b")
    assert r["duplicate"] is True and r["list"] == "Guitar hunt"
    assert vault.current(cfg, "30-Resources/Lists/Guitar hunt.md").count("Telecaster") == 1


def test_a_longer_item_is_not_a_duplicate(cfg):
    vault.create(cfg, "30-Resources/Lists/Books.md", "# Books\n\n- [x] Dune Messiah\n")
    assert lists.add(cfg, "Books", "Dune", client="c")["duplicate"] is False
    assert lists.add(cfg, "Books", "dune messiah", client="c")["duplicate"] is True  # done items count


def test_owner_made_list_is_appended(cfg):
    vault.create(cfg, "30-Resources/Lists/Books.md", "# Books\n\n- [ ] Dune\n")
    lists.add(cfg, "Books", "Piranesi", client="c", today="2026-12-14")
    assert vault.current(cfg, "30-Resources/Lists/Books.md").endswith("- [ ] Dune\n- [ ] Piranesi (2026-12-14, c)\n")


@pytest.mark.parametrize("name", ["", "../x", "a/b", "x" * 61, "[[x]]", ".hidden", "x."])
def test_bad_names(cfg, name):
    with pytest.raises(ToolError) as err:
        lists.add(cfg, name, "item", client="c")
    assert err.value.code == INVALID


@pytest.mark.parametrize("item", ["", "   ", "x" * 301])
def test_bad_items(cfg, item):
    with pytest.raises(ToolError) as err:
        lists.add(cfg, "L", item, client="c")
    assert err.value.code == INVALID


def test_names(cfg):
    lists.add(cfg, "B list", "x", client="c")
    lists.add(cfg, "A list", "y", client="c")
    assert lists.names(cfg) == ["A list", "B list"]
