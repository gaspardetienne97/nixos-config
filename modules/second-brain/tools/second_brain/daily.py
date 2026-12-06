"""Thoughts go under `## Quick Captures` in today's daily note.

The phone's Obsidian may create the same day's note from the template before
it syncs, and the sync may keep that copy over the agent's. So every capture
also goes to a ledger outside the vault (state_dir/captures/YYYY-MM-DD.jsonl),
and a note for today or yesterday that has lost ALL its ledger lines (replaced
wholesale) gets them back on the next thought. A note keeping at least one is
left alone: the missing ones were deleted by the owner.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import history, vault
from .common import CONFLICT, INVALID, Config, ToolError

# Folder, file name format and template mirror the owner's Periodic Notes
# plugin settings (.obsidian/plugins/periodic-notes/data.json: folder
# "Periodic Notes/Daily", template "Templates/Daily Note", default YYYY-MM-DD).
FOLDER = "Periodic Notes/Daily"
TEMPLATE = "Templates/Daily Note.md"
QUICK = "## Quick Captures"
FALLBACK = "# {{date}}\n\n" + QUICK + "\n"
# A device (Nextcloud) may write the note between our read and our publish;
# the append is redone on the fresh text this many times in all.
ATTEMPTS = 3


def daily_rel(day: date) -> str:
    return f"{FOLDER}/{day:%Y-%m-%d}.md"


def _fill(text: str, now: datetime) -> str:
    day, fmt = now.date(), "%Y-%m-%d"
    return (
        text.replace("{{date}}", day.strftime(fmt))
        .replace("{{title}}", day.strftime(fmt))
        .replace("{{time}}", now.strftime("%H:%M"))
        .replace("{{yesterday}}", (day - timedelta(days=1)).strftime(fmt))
        .replace("{{tomorrow}}", (day + timedelta(days=1)).strftime(fmt))
    )


def new_daily(cfg: Config, now: datetime) -> str:
    """Today's note from the vault's template (or a minimal one).

    Obsidian's plain {{date}}, {{title}}, {{time}}, {{yesterday}} and
    {{tomorrow}} are filled; a template using anything else (e.g.
    {{date:dddd}}) gives the minimal note rather than half-filled placeholders.
    """
    tpl = cfg.vault_dir / TEMPLATE
    try:
        text = tpl.read_text(encoding="utf-8") if tpl.is_file() else FALLBACK
    except (OSError, UnicodeDecodeError):  # a broken template must not lose the thought
        text = FALLBACK
    filled = _fill(text, now)
    return filled if "{{" not in filled else _fill(FALLBACK, now)


def _ledger_path(cfg: Config, day: date) -> Path:
    return cfg.state_dir / "captures" / f"{day:%Y-%m-%d}.jsonl"


def ledger(cfg: Config, day: date) -> list[str]:
    """The capture lines recorded for `day`, oldest first."""
    path = _ledger_path(cfg, day)
    if not path.is_file():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8").split("\n"):
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:  # blank or torn last line
            continue
        if isinstance(entry, dict) and isinstance(entry.get("line"), str):
            lines.append(entry["line"])
    return lines


def _record(cfg: Config, day: date, line: str) -> None:
    path = _ledger_path(cfg, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"day": f"{day:%Y-%m-%d}", "line": line}) + "\n")


def _lost_all(text: str, recorded: list[str]) -> bool:
    """True if the note holds none of the recorded capture lines."""
    present = {ln.rstrip() for ln in text.splitlines()}
    return bool(recorded) and not any(ln in present for ln in recorded)


def _with_lines(text: str, lines: list[str]) -> str:
    for line in lines:
        text = vault.insert_under_heading(text, QUICK, line)
    return text


def _heal_yesterday(cfg: Config, day: date) -> bool:
    """Restore yesterday's captures if its note was replaced wholesale; never recreate it."""
    rel, recorded = daily_rel(day), ledger(cfg, day)
    text = vault.current(cfg, rel)
    if text is None or not _lost_all(text, recorded):
        return False
    vault.write(cfg, rel, _with_lines(text, recorded), expected=vault.digest(text))
    return True


def add_thought(cfg: Config, thought: str, now: datetime | None = None) -> dict[str, Any]:
    """Append `- HH:MM thought` (one line) under Quick Captures in today's note."""
    now = now or datetime.now()
    flat = " ".join(thought.split())  # one line: no injected headings
    if not flat:
        raise ToolError("empty thought", code=INVALID)
    today = now.date()
    yesterday = today - timedelta(days=1)
    rel = daily_rel(today)
    line = f"- {now:%H:%M} {flat}"
    healed: list[str] = []
    with history.locked(cfg):
        for attempt in range(ATTEMPTS):
            try:
                if _heal_yesterday(cfg, yesterday):
                    healed.append(f"{yesterday:%Y-%m-%d}")
                base = vault.current(cfg, rel)
                recorded = ledger(cfg, today)
                text = base if base is not None else new_daily(cfg, now)
                restore = recorded if base is None or _lost_all(base, recorded) else []
                out = vault.write(
                    cfg,
                    rel,
                    _with_lines(text, [*restore, line]),
                    exclusive=base is None,
                    expected=vault.digest(base),
                )
            except ToolError as err:
                if err.code != CONFLICT or attempt == ATTEMPTS - 1:
                    raise
                continue
            _record(cfg, today, line)
            if restore:
                healed.append(f"{today:%Y-%m-%d}")
            return {**out, "created": base is None, "healed": healed}
    raise AssertionError("unreachable")
