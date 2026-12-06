"""Thoughts go under `## Quick Captures` in today's daily note."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from . import history, vault
from .common import CONFLICT, INVALID, Config, ToolError

QUICK = "## Quick Captures"
TEMPLATE = "Templates/Daily Note.md"
FALLBACK = "# {{date}}\n\n" + QUICK + "\n"
# A device (Nextcloud) may write the note between our read and our publish;
# the append is redone on the fresh text this many times in all.
ATTEMPTS = 3


def daily_rel(day: date) -> str:
    return f"Periodic Notes/Daily/{day:%Y-%m-%d}.md"


def new_daily(cfg: Config, day: date) -> str:
    """Today's note from the vault's template (or a minimal one).

    Only Obsidian's plain {{date}}, {{yesterday}} and {{tomorrow}} are filled;
    formatted variables like {{date:YYYY}} are left as they are.
    """
    tpl = cfg.vault_dir / TEMPLATE
    try:
        text = tpl.read_text(encoding="utf-8") if tpl.is_file() else FALLBACK
    except (OSError, UnicodeDecodeError):  # a broken template must not lose the thought
        text = FALLBACK
    fmt = "%Y-%m-%d"
    return (
        text.replace("{{date}}", day.strftime(fmt))
        .replace("{{yesterday}}", (day - timedelta(days=1)).strftime(fmt))
        .replace("{{tomorrow}}", (day + timedelta(days=1)).strftime(fmt))
    )


def add_thought(cfg: Config, thought: str, now: datetime | None = None) -> dict[str, Any]:
    """Append `- HH:MM thought` (one line) under Quick Captures in today's note."""
    now = now or datetime.now()
    flat = " ".join(thought.split())  # one line: no injected headings
    if not flat:
        raise ToolError("empty thought", code=INVALID)
    rel = daily_rel(now.date())
    line = f"- {now:%H:%M} {flat}"
    with history.locked(cfg):
        for attempt in range(ATTEMPTS):
            base = vault.current(cfg, rel)
            text = base if base is not None else new_daily(cfg, now.date())
            try:
                return vault.write(
                    cfg,
                    rel,
                    vault.insert_under_heading(text, QUICK, line),
                    exclusive=base is None,
                    expected=vault.digest(base),
                )
            except ToolError as err:
                if err.code != CONFLICT or attempt == ATTEMPTS - 1:
                    raise
    raise AssertionError("unreachable")
