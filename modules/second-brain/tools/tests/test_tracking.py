"""Links lose their tracking wherever text enters the vault; the owner's text is left alone."""

from datetime import datetime

from second_brain import daily, extract, inbox, lists, vault

DIRTY, CLEAN = "https://e.com/a?utm_source=x", "https://e.com/a"


def test_notes_lists_and_thoughts(cfg):
    rel = "30-Resources/n.md"
    vault.create(cfg, rel, f"---\nmaintained_by: agent\n---\n{DIRTY}\n")
    vault.add_line(cfg, rel, f"- {DIRTY}")
    vault.append_learned(cfg, rel, f"see {DIRTY}", vault.read(cfg, rel)["hash"])
    text = vault.current(cfg, rel)
    assert text.count(CLEAN) == 3 and "utm_" not in text
    vault.replace(cfg, rel, text + DIRTY + "\n", vault.digest(text))
    assert "utm_" not in vault.current(cfg, rel)
    lists.add(cfg, "Reading", DIRTY, "t", note=DIRTY)
    assert lists.add(cfg, "Reading", CLEAN, "t")["duplicate"]
    now = datetime(2026, 12, 29, 9, 0)
    daily.add_thought(cfg, f"look at {DIRTY}", now)
    assert f"look at {CLEAN}\n" in vault.current(cfg, daily.daily_rel(now.date()))
    assert [r["path"] for r in vault.search(cfg, DIRTY)["results"]].count(rel) == 1


def test_the_owners_text_is_not_rewritten(cfg):
    path = cfg.vault_dir / "30-Resources/own.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"mine: {DIRTY}\n")
    vault.append_learned(cfg, "30-Resources/own.md", "new", vault.read(cfg, "30-Resources/own.md")["hash"])
    assert f"mine: {DIRTY}\n" in path.read_text()


def test_an_inbox_item_keeps_its_id(cfg):
    vault.seed_meta(cfg)
    got = inbox.add(cfg, kind="link", url=DIRTY, text=f"and {DIRTY}", scope="personal", client="t")
    (item,) = inbox.pending(cfg)
    assert item["id"] == got["id"] and item["url"] == CLEAN and item["text"] == f"and {CLEAN}"
    assert inbox.done(cfg, [got["id"]], "x")["done"] == [got["id"]]


def test_extract(monkeypatch, cfg):
    monkeypatch.setattr(extract, "content_type", lambda url: "text/html")
    meta = {"type": "article", "source_url": DIRTY, "requested_url": DIRTY, "canonical_url": None}
    monkeypatch.setattr(extract.article, "extract_article", lambda url, _s: {"title": "T", "text": "b", "meta": meta})
    out = extract.extract(cfg, DIRTY)["meta"]
    assert out["source_url"] == out["requested_url"] == CLEAN and out["canonical_url"] is None
