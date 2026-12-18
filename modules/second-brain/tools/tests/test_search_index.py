import dataclasses

import pytest

from second_brain import search_index, vault
from second_brain.common import INVALID, ToolError

TOPICS = {"date": 0, "romantic": 0, "restaurant": 0, "guitar": 1, "telecaster": 1, "tax": 2}


class FakeEmbedder:
    def _vec(self, t):
        v = [0.0, 0.0, 0.0]
        for w, i in TOPICS.items():
            if w in t.lower():
                v[i] += 1
        return v if any(v) else [0.1, 0.1, 0.1]

    def documents(self, texts):
        return [self._vec(t) for t in texts]

    def query(self, text):
        return self._vec(text)


def build(cfg):
    vault.create(
        cfg, "30-Resources/Lists/Date places.md",
        "---\naccess: personal\n---\n# Date places\n- [ ] Bar Mercurio, a candlelit date spot\n",
    )  # fmt: skip
    vault.create(cfg, "30-Resources/Telecaster.md", "---\naccess: shared\n---\n# Telecaster\nGuitar notes.\n")
    vault.create(cfg, "20-Areas/Finance/Tax.md", "---\naccess: shared\n---\n# Tax\nTax notes.\n")
    c = dataclasses.replace(cfg, private_folders=("20-Areas/Finance",))
    search_index.refresh(c, FakeEmbedder())
    return c


def test_semantic_match_finds_differently_worded_note(cfg):
    c = build(cfg)
    res = search_index.query(c, "romantic restaurant ideas", "personal", FakeEmbedder())
    assert res["results"][0]["path"] == "30-Resources/Lists/Date places.md"
    assert res["mode"] == "hybrid"


def test_work_scope_sees_only_shared_outside_private(cfg):
    c = build(cfg)
    paths = {r["path"] for r in search_index.query(c, "notes", "work", FakeEmbedder())["results"]}
    assert paths == {"30-Resources/Telecaster.md"}


def test_folder_filter(cfg):
    c = build(cfg)
    paths = {r["path"] for r in search_index.query(c, "notes", "personal", None, folder="20-Areas")["results"]}
    assert paths == {"20-Areas/Finance/Tax.md"}


def test_keyword_only_when_embedder_fails(cfg):
    c = build(cfg)

    class Broken(FakeEmbedder):
        def query(self, text):
            raise ToolError("down")

    res = search_index.query(c, "telecaster", "personal", Broken())
    assert res["mode"] == "keyword" and res["results"][0]["path"] == "30-Resources/Telecaster.md"


def test_refresh_reembeds_only_changed_notes(cfg):
    c = build(cfg)
    calls = []

    class Counting(FakeEmbedder):
        def documents(self, texts):
            calls.append(texts)
            return super().documents(texts)

    vault.write(c, "30-Resources/Telecaster.md", "---\naccess: shared\n---\n# Telecaster\nNew pickups.\n")
    stats = search_index.refresh(c, Counting())
    assert stats == {"notes": 3, "changed": 1, "removed": 0}
    assert len(calls) == 1 and "New pickups." in calls[0][0]


def test_removed_notes_leave_the_index(cfg):
    c = build(cfg)
    (c.vault_dir / "30-Resources/Telecaster.md").unlink()
    assert search_index.refresh(c, FakeEmbedder())["removed"] == 1
    assert search_index.query(c, "telecaster", "personal", None)["results"] == []


def test_embedding_outage_keeps_keyword_index_and_retries(cfg):
    class Down(FakeEmbedder):
        def documents(self, texts):
            raise ToolError("down")

    vault.create(cfg, "30-Resources/New.md", "# New\nTelecaster setup.\n")
    search_index.refresh(cfg, Down())
    assert search_index.query(cfg, "telecaster", "personal", None)["results"][0]["path"] == "30-Resources/New.md"
    assert search_index.refresh(cfg, FakeEmbedder())["changed"] == 1  # embedded on the next pass
    assert search_index.refresh(cfg, FakeEmbedder())["changed"] == 0


def test_access_change_applies_at_refresh(cfg):
    c = build(cfg)
    vault.write(c, "30-Resources/Telecaster.md", "---\naccess: personal\n---\n# Telecaster\nGuitar notes.\n")
    search_index.refresh(c, FakeEmbedder())
    assert search_index.query(c, "guitar", "work", FakeEmbedder())["results"] == []


def test_a_note_made_personal_since_the_refresh_is_hidden_at_once(cfg):
    c = build(cfg)
    (c.vault_dir / "30-Resources/Telecaster.md").write_text("---\naccess: personal\n---\n# Telecaster\nGuitar notes.\n")
    assert search_index.query(c, "guitar", "work", FakeEmbedder())["results"] == []
    assert search_index.query(c, "guitar", "personal", FakeEmbedder())["results"]


def test_empty_query(cfg):
    with pytest.raises(ToolError) as err:
        search_index.query(cfg, " ?! ", "personal", None)
    assert err.value.code == INVALID
