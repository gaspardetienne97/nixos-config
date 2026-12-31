"""The weekday Telegram briefing: today's calendar, tasks due, the oldest overdue
ones and what the librarian left for the owner.

Plain text from data, no model: titles in invitations are written by other people
and must never reach the agent as a prompt, and a script cannot invent a meeting.
Calendar events go into this message only, never into the vault.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from .common import Config, ToolError

BRIEFS = "_meta/briefs"
OVERDUE_MAX, NEEDS_MAX, EVENTS_MAX, DUE_MAX, LINE_MAX = 3, 5, 15, 10, 220
SOURCES = {"outlook-hotmail": "Hotmail", "outlook-personal": "Outlook (personal)"}
_WIKILINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]|]*)\]\]")
# Hermes attaches the file a "MEDIA:<path>" in a message names.
_MEDIA = re.compile(r"MEDIA\s*:", re.I)


def _clean(text: str) -> str:
    """One line without Markdown, links or Hermes' delivery markers."""
    text = _WIKILINK.sub(lambda m: m[1].rsplit("/", 1)[-1], text)
    text = _MEDIA.sub("media -", re.sub(r"[*_`~\[\]<>|]", " ", text))
    text = " ".join(text.split())
    return text if len(text) <= LINE_MAX else text[: LINE_MAX - 1].rstrip() + "…"


def _day(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}" + ("" if d.year == date.today().year else f" {d.year}")


def _local_date(value: str) -> date:
    if len(value) == 10:
        return date.fromisoformat(value)
    moment = datetime.fromisoformat(value)
    return (moment.astimezone() if moment.tzinfo else moment).date()


def _when(event: dict[str, Any], today: date) -> str:
    if event["all_day"]:
        return "All day"
    start, end = (datetime.fromisoformat(event[k]) for k in ("start", "end"))
    before, after = start.date() < today, end.date() > today
    if before and after:
        return "All day"
    if before:
        return f"Until {end:%H:%M}"
    return f"{start:%H:%M}" if after or end == start else f"{start:%H:%M}–{end:%H:%M}"


def _capped(lines: list[str], most: int) -> list[str]:
    return lines if len(lines) <= most else [*lines[:most], f"- and {len(lines) - most} more"]


def calendar_section(agenda: dict[str, Any], today: date) -> list[str]:
    seen, lines = set(), []
    # The same meeting is often in two calendars. All-day events first.
    for e in sorted(agenda["events"], key=lambda e: (not e["all_day"], e["start"])):
        key = (e["title"], e["start"], e["end"])
        if key not in seen:
            seen.add(key)
            lines.append(f"- {_when(e, today)}: {_clean(e['title'])}")
    lines = _capped(lines, EVENTS_MAX) or ["- Nothing scheduled"]
    if agenda["unavailable"]:
        lines.append(f"- Could not read: {', '.join(SOURCES.get(s, s) for s in agenda['unavailable'])}")
    return ["Calendar", *lines]


def task_sections(tasks: list[dict[str, Any]], today: date) -> list[list[str]]:
    dated = sorted(((_local_date(t["due"]), t) for t in tasks if t["due"]), key=lambda p: p[0])
    due = [f"- {_clean(t['title'])} (#{t['id']})" for d, t in dated if d == today]
    late = [f"- {_clean(t['title'])} (#{t['id']}, {_day(d)})" for d, t in dated if d < today]
    out = [["Due today", *(_capped(due, DUE_MAX) or ["- Nothing due"])]]
    if late:
        out.append([f"Overdue ({len(late)})", *_capped(late, OVERDUE_MAX)])
    return out


def needs_you(cfg: Config, today: date) -> list[str]:
    """The bullets under "Needs you" in tonight's brief."""
    path = cfg.vault_dir / BRIEFS / f"{today.isoformat()}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ["Needs you", "- Last night's brief was not written"]
    section = re.search(r"^## Needs you[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    lines = [_clean(m) for m in re.findall(r"^[-*] (.+)$", section[1] if section else "", re.M)]
    lines = [f"- {line}" for line in lines if line and not re.fullmatch(r"(nothing|none)\.?", line, re.I)]
    return ["Needs you", *_capped(lines, NEEDS_MAX)] if lines else []


def message(cfg: Config, call: Callable[[str, dict[str, Any]], Any], today: date) -> str:
    """`call(tool, args)` reaches sba-mcp. One source failing does not hide the others."""
    sections: list[list[str]] = []
    errors: list[ToolError] = []
    try:
        sections.append(calendar_section(call("calendar_agenda", {"days": 1, "date": today.isoformat()}), today))
    except ToolError as err:
        errors.append(err)
        sections.append(["Calendar", "- Could not be read"])
    try:
        sections.extend(task_sections(call("list_tasks", {"status": "open"}), today))
    except ToolError as err:
        errors.append(err)
        sections.append(["Tasks", "- Could not be read"])
    if len(errors) == 2:
        raise errors[0]  # sba-mcp is down: let the cron job report the failure
    sections.append(needs_you(cfg, today))
    head = f"Good morning. {_day(today)}"
    return "\n\n".join([head, *("\n".join([f"**{s[0]}**", *s[1:]]) for s in sections if s)])
