import dataclasses

import pytest

from second_brain import access, vault
from second_brain.common import CONFLICT, INVALID, ToolError

SHARED = "---\naccess: shared\n---\n# A\n"
PERSONAL = "---\naccess: personal\n---\n# B\n"
BARE = "# C\n"


@pytest.fixture
def pcfg(cfg):
    return dataclasses.replace(cfg, private_folders=("20-Areas/Finance",))


@pytest.mark.parametrize(
    ("rel", "text", "work", "personal"),
    [
        ("30-Resources/A.md", SHARED, True, True),
        ("30-Resources/B.md", PERSONAL, False, True),
        ("30-Resources/C.md", BARE, False, True),  # default: personal
        ("30-Resources/D.md", "---\naccess: Shared\n---\n", False, True),  # exact value only
        ("20-Areas/Finance/Tax.md", SHARED, False, True),  # private floor beats shared
        ("20-Areas/Finance Notes.md", SHARED, True, True),  # a prefix of a folder name is not the folder
        (".obsidian/x.md", SHARED, False, False),  # hidden folders never
    ],
)
def test_visible(pcfg, rel, text, work, personal):
    assert access.visible(pcfg, rel, text, "work") is work
    assert access.visible(pcfg, rel, text, "personal") is personal


def test_set_access_only_adds(cfg):
    vault.create(cfg, "30-Resources/n.md", "---\ntitle: n\n---\nbody\n")
    h = vault.read(cfg, "30-Resources/n.md")["hash"]
    access.set_access(cfg, "30-Resources/n.md", "shared", h)
    text = vault.current(cfg, "30-Resources/n.md")
    assert vault.frontmatter(text) == {"access": "shared", "title": "n"} and text.endswith("body\n")
    h2 = vault.read(cfg, "30-Resources/n.md")["hash"]
    with pytest.raises(ToolError) as err:  # already set: the owner's (or an earlier) choice stands
        access.set_access(cfg, "30-Resources/n.md", "personal", h2)
    assert err.value.code == INVALID


def test_set_access_adds_frontmatter_when_missing(cfg):
    vault.create(cfg, "30-Resources/m.md", "# m\n")
    access.set_access(cfg, "30-Resources/m.md", "personal", vault.read(cfg, "30-Resources/m.md")["hash"])
    assert vault.current(cfg, "30-Resources/m.md") == "---\naccess: personal\n---\n# m\n"


def test_set_access_keeps_crlf(cfg):
    vault.create(cfg, "30-Resources/w.md", "---\r\ntitle: w\r\n---\r\nbody\r\n")
    access.set_access(cfg, "30-Resources/w.md", "shared", vault.read(cfg, "30-Resources/w.md")["hash"])
    assert vault.current(cfg, "30-Resources/w.md") == "---\r\naccess: shared\r\ntitle: w\r\n---\r\nbody\r\n"


def test_set_access_checks_hash_and_value(cfg):
    vault.create(cfg, "30-Resources/k.md", "# k\n")
    with pytest.raises(ToolError) as err:
        access.set_access(cfg, "30-Resources/k.md", "shared", "0" * 16)
    assert err.value.code == CONFLICT
    with pytest.raises(ToolError) as err:
        access.set_access(cfg, "30-Resources/k.md", "public", vault.read(cfg, "30-Resources/k.md")["hash"])
    assert err.value.code == INVALID
