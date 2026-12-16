"""vault-lint: a report for the librarian (it changes nothing).

- broken: [[links]] that resolve to no file;
- shared_to_personal: a shared note linking a note work clients cannot read;
- unindexed: agent-maintained notes in Sources/ and 30-Resources/ missing from _meta/index.md.

Links resolve like Obsidian: by name, case-insensitive, the shortest path when
several notes share it; `#heading` and `|alias` are ignored."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from . import access, vault
from .common import Config

INDEX = "_meta/index.md"
INDEXED_FOLDERS = ("Sources/", "30-Resources/")
SKIP_FOLDERS = ("Templates/",)  # placeholders, not links
_LINK = re.compile(r"!?\[\[([^\]\n]+?)\]\]")
_FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_DATE = re.compile(r"\d{4}-\d\d-\d\d")  # daily-note navigation: tomorrow's note does not exist yet


def _targets(text: str) -> list[str]:
    body = _INLINE_CODE.sub("", _FENCE.sub("", text))
    out = []
    for raw in _LINK.findall(body):
        target = raw.split("|", 1)[0].split("#", 1)[0].strip()
        if target and "{{" not in target:
            out.append(target)
    return out


class _Resolver:
    def __init__(self, files: list[str]):
        self._by_name: dict[str, list[str]] = {}
        self._paths = {f.lower(): f for f in files}
        for f in files:
            p = PurePosixPath(f)
            key = (p.stem if p.suffix == ".md" else p.name).lower()
            self._by_name.setdefault(key, []).append(f)
        for v in self._by_name.values():
            v.sort(key=lambda f: (f.count("/"), len(f), f))

    def resolve(self, target: str) -> str | None:
        t = target.strip("/").lower()
        for cand in (t, f"{t}.md"):
            if cand in self._paths:
                return self._paths[cand]
        t = t.removesuffix(".md")
        candidates = self._by_name.get(PurePosixPath(t).name, [])
        if "/" in t:  # a partial path such as [[sub/Deep]]
            candidates = [f for f in candidates if f.lower().removesuffix(".md").endswith("/" + t)]
        return candidates[0] if candidates else None


def report(cfg: Config) -> dict[str, Any]:
    root = cfg.vault_dir
    files = sorted(
        rel for p in root.rglob("*") if p.is_file() and not access.hidden(rel := p.relative_to(root).as_posix())
    )
    resolver = _Resolver(files)
    notes: dict[str, str] = {}
    for rel in files:
        if rel.endswith(".md"):
            try:
                notes[rel] = (root / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

    def readable_by_work(rel: str) -> bool:
        return rel not in notes or access.visible(cfg, rel, notes[rel], "work")  # attachments: not notes

    broken, leaks = [], []
    for rel, text in notes.items():
        if rel.startswith(SKIP_FOLDERS):
            continue
        shared = access.visible(cfg, rel, text, "work")
        for target in dict.fromkeys(_targets(text)):
            hit = resolver.resolve(target)
            if hit is None:
                if not _DATE.fullmatch(target):
                    broken.append({"from": rel, "link": target})
            elif shared and not readable_by_work(hit):
                leaks.append({"from": rel, "to": hit})
    index = notes.get(INDEX, "")
    listed = {resolver.resolve(t) for t in _targets(index)}
    unindexed = [
        rel for rel, text in notes.items()
        if rel.startswith(INDEXED_FOLDERS) and vault.frontmatter(text).get("maintained_by") == "agent" and rel not in listed
    ]  # fmt: skip
    return {
        "broken": sorted(broken, key=lambda b: (b["from"], b["link"])),
        "shared_to_personal": sorted({(x["from"], x["to"]): x for x in leaks}.values(), key=lambda x: (x["from"], x["to"])),
        "unindexed": sorted(unindexed),
    }
