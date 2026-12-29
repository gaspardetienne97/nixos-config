"""Thoughts go under `## Quick Captures` in today's daily note.

The phone's Obsidian may create the same day's note from the template before
it syncs, and the sync may keep that copy over the agent's. So every capture
also goes to a ledger outside the vault (state_dir/captures/YYYY-MM-DD.jsonl),
and today's or yesterday's note gets its captures back on the next thought,
but only when it looks exactly like that sync loss (see `_should_heal`):
anything the owner edited, triaged or cleared by hand is left alone.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from . import history, vault
from .common import CONFLICT, INVALID, Config, ToolError, clean_links

# Folder, file name format and template mirror the owner's Periodic Notes
# plugin settings (.obsidian/plugins/periodic-notes/data.json: folder
# "Periodic Notes/Daily", template "Templates/Daily Note", default YYYY-MM-DD).
FOLDER = "Periodic Notes/Daily"
TEMPLATE = "Templates/Daily Note.md"
QUICK = "## Quick Captures"
FALLBACK = "# {{date}}\n\n" + QUICK + "\n"
CAPTURE = re.compile(r"- \d\d:\d\d ")
CLOCK = re.compile(r"\b\d\d:\d\d\b")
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


def _read_ledger(cfg: Config, day: date) -> tuple[list[str], bool]:
    """(capture lines recorded for `day` oldest first, whether its note was healed)."""
    path = _ledger_path(cfg, day)
    if not path.is_file():
        return [], False
    lines, healed = [], False
    for raw in path.read_text(encoding="utf-8").split("\n"):
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:  # blank or torn last line
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("healed") is True:
            healed = True
        elif isinstance(entry.get("line"), str):
            lines.append(entry["line"])
    return lines, healed


def ledger(cfg: Config, day: date) -> list[str]:
    """The capture lines recorded for `day`, oldest first."""
    return _read_ledger(cfg, day)[0]


def _append(cfg: Config, day: date, entry: dict[str, Any]) -> None:
    path = _ledger_path(cfg, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"day": f"{day:%Y-%m-%d}", **entry}) + "\n")


def _has_capture(text: str) -> bool:
    """True if the Quick Captures section holds any `- HH:MM ` line (even edited)."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.rstrip() == QUICK), None)
    if start is None:
        return False
    for ln in lines[start + 1 :]:
        if vault.SECTION_END.match(ln) or ln.rstrip() == "---":
            return False
        if CAPTURE.match(ln):
            return True
    return False


def _shape(text: str) -> list[str]:
    """Lines without trailing whitespace or trailing blank lines, every HH:MM
    masked (the phone renders {{time}} at another moment than we do)."""
    lines = [CLOCK.sub("HH:MM", ln.rstrip()) for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _should_heal(cfg: Config, day: date, text: str) -> list[str]:
    """The ledger lines to restore into `day`'s note `text`, or [].

    Only an untouched template copy (the phone's note that won a sync
    conflict) is healed, and only once per day: no capture line in its
    section, nothing else edited (it equals a fresh render of the template,
    see `_shape`), and never healed before. A template using placeholders we
    cannot render never matches, so such notes are never healed.
    """
    recorded, healed_before = _read_ledger(cfg, day)
    if not recorded or healed_before or _has_capture(text):
        return []
    if _shape(text) != _shape(new_daily(cfg, datetime.combine(day, time()))):
        return []
    return recorded


def _with_lines(text: str, lines: list[str]) -> str:
    for line in lines:
        text = vault.insert_under_heading(text, QUICK, line)
    return text


def _heal_yesterday(cfg: Config, day: date) -> bool:
    """Restore yesterday's captures into its sync-lost note; never recreate it."""
    rel = daily_rel(day)
    text = vault.current(cfg, rel)
    if text is None:
        return False
    restore = _should_heal(cfg, day, text)
    if not restore:
        return False
    vault.write(cfg, rel, _with_lines(text, restore), expected=vault.digest(text))
    _append(cfg, day, {"healed": True})
    return True


def add_thought(cfg: Config, thought: str, now: datetime | None = None) -> dict[str, Any]:
    """Append `- HH:MM thought` (one line) under Quick Captures in today's note."""
    now = now or datetime.now()
    flat = clean_links(" ".join(thought.split()))  # one line: no injected headings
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
                try:  # best effort: yesterday's note must not block today's capture
                    if _heal_yesterday(cfg, yesterday):
                        healed.append(f"{yesterday:%Y-%m-%d}")
                except ToolError as err:
                    if err.code == CONFLICT:
                        raise
                except OSError:
                    pass
                base = vault.current(cfg, rel)
                text = base if base is not None else new_daily(cfg, now)
                restore = _should_heal(cfg, today, text)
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
            _append(cfg, today, {"line": line})
            if restore:
                _append(cfg, today, {"healed": True})
                healed.append(f"{today:%Y-%m-%d}")
            return {**out, "created": base is None, "healed": healed}
    raise AssertionError("unreachable")
