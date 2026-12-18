from second_brain import lint, vault

SHARED = "---\naccess: shared\n---\n"
AGENT = "---\nmaintained_by: agent\n---\n"


def test_shared_linking_personal_is_reported(cfg):
    vault.create(cfg, "30-Resources/Open.md", SHARED + "See [[Secret]] and [[Also open]].\n")
    vault.create(cfg, "30-Resources/Secret.md", "# s\n")
    vault.create(cfg, "30-Resources/Also open.md", SHARED + "Back to [[Open]] and [[Secret]].\n")
    r = lint.report(cfg)
    assert r["shared_to_personal"] == [
        {"from": "30-Resources/Also open.md", "to": "30-Resources/Secret.md"},
        {"from": "30-Resources/Open.md", "to": "30-Resources/Secret.md"},
    ]


def test_personal_linking_shared_is_fine(cfg):
    vault.create(cfg, "30-Resources/Secret.md", "[[Open]]\n")
    vault.create(cfg, "30-Resources/Open.md", SHARED)
    assert lint.report(cfg)["shared_to_personal"] == []


def test_broken_links(cfg):
    vault.create(cfg, "30-Resources/A.md", "[[Missing]] [[Note#Heading|alias]] [[sub/Deep]] ![[pic.png]] [[2026-12-17]]\n")
    vault.create(cfg, "30-Resources/x/Note.md", "# n\n")
    vault.create(cfg, "10-Projects/sub/Deep.md", "# d\n")
    (cfg.vault_dir / "Attachments").mkdir()
    (cfg.vault_dir / "Attachments/pic.png").write_bytes(b"png")
    assert lint.report(cfg)["broken"] == [{"from": "30-Resources/A.md", "link": "Missing"}]


def test_links_in_code_and_templates_are_ignored(cfg):
    vault.create(cfg, "30-Resources/C.md", "```\n[[Not a link]]\n```\nFormat: `- [[path]] — summary`.\n")
    (cfg.vault_dir / "Templates").mkdir()
    (cfg.vault_dir / "Templates/Daily Note.md").write_text("[[{{yesterday}}]] [[Nowhere]]\n")
    assert lint.report(cfg)["broken"] == []


def test_case_insensitive_and_shortest_path(cfg):
    vault.create(cfg, "30-Resources/A.md", SHARED + "[[guitars]]\n")
    vault.create(cfg, "30-Resources/Guitars.md", SHARED)
    (cfg.vault_dir / "40-Archive/old").mkdir(parents=True)
    (cfg.vault_dir / "40-Archive/old/Guitars.md").write_text("# personal duplicate deeper down\n")
    r = lint.report(cfg)
    assert r["broken"] == [] and r["shared_to_personal"] == []


def test_unindexed_agent_notes(cfg):
    vault.seed_meta(cfg)
    vault.create(cfg, "Sources/2026-12-01 In.md", AGENT)
    vault.create(cfg, "Sources/2026-12-01 Out.md", AGENT)
    vault.create(cfg, "30-Resources/Mine.md", "# owner's\n")
    vault.add_line(cfg, "_meta/index.md", "- [[Sources/2026-12-01 In]] — indexed")
    assert lint.report(cfg)["unindexed"] == ["Sources/2026-12-01 Out.md"]
