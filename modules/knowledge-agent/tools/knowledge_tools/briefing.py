"""Small read-mostly commands for the digest, the morning brief and the review.

  remember --kind K --subject S [--meta JSON]   stdin -> one OB1 thought
  inbox-status                                  notes in 00-Inbox awaiting review
  open-tasks                                    agent proposals not yet done
  review-prepare [--days 7]                     a capture holding the week's
                                                OB1 patterns, for capture-finish
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime, timedelta
from typing import Any

from . import frontmatter, ob1client
from .common import ToolError, config, run_cli
from .ob1client import OB1Error

KINDS = ("email", "calendar", "observation", "review")


def remember(kind: str, subject: str, meta: dict[str, Any]) -> dict[str, Any]:
    content = sys.stdin.read().strip()
    if not content:
        raise ToolError("nothing to remember (stdin was empty)", code=2)
    try:
        return ob1client.add_thought(content[:6000], kind, subject[:200], meta)
    except OB1Error as err:
        raise ToolError(str(err)) from err


def inbox_status() -> dict[str, Any]:
    cfg = config()
    now = datetime.now()
    waiting = []
    for path in sorted(cfg.inbox.glob("*.md")):
        if frontmatter.read_field(path, "status") != "needs-review":
            continue
        age = (now - datetime.fromtimestamp(path.stat().st_mtime)).days
        waiting.append(
            {"file": path.name, "title": frontmatter.read_field(path, "title") or path.stem, "days_old": age}
        )
    return {"needs_review": len(waiting), "notes": waiting[:20]}


def open_tasks() -> dict[str, Any]:
    try:
        rows = ob1client.call("GET", "/api/v1/proposals?state=open")
    except OB1Error as err:
        raise ToolError(str(err)) from err
    return {"open": len(rows), "tasks": [{"title": r["title"], "since": r["created_at"][:10]} for r in rows]}


def _render(stats: dict[str, Any], days: int) -> str:
    def lines(mapping: dict[str, Any]) -> str:
        return "\n".join(f"- {k}: {v}" for k, v in mapping.items()) or "- (none)"

    stale = "\n".join(f"- {p['title']} (proposed {p['created_at'][:10]})" for p in stats["stale_proposals"]) or "- (none)"
    return (
        f"Week in numbers (last {days} days)\n"
        f"- thoughts saved: {stats['thoughts']}\n- captures: {stats['captures']}\n"
        f"- tasks proposed: {stats['proposed']}, completed: {stats['completed']}, deleted: {stats['deleted']}\n"
        f"- acceptance rate (all time): {stats['acceptance_rate']}\n\n"
        f"## Thoughts by kind\n{lines(stats['by_kind'])}\n\n"
        f"## Recurring topics (this week)\n{lines(stats['topics'])}\n\n"
        f"## Topics that keep coming back (4 weeks)\n{lines(stats['recurring_4w'])}\n\n"
        f"## Proposals ignored for over a week\n{stale}\n\n"
        f"## Captures this week\n" + ("\n".join(f"- {t}" for t in stats["capture_titles"]) or "- (none)")
    )


def review_prepare(days: int) -> dict[str, Any]:
    cfg = config()
    try:
        stats = ob1client.call("GET", f"/api/v1/review?days={days}")
    except OB1Error as err:
        raise ToolError(str(err)) from err
    today = datetime.now()
    week = f"{today:%G}-W{today:%V}"
    extraction = {
        "title": f"Weekly review {week}",
        "text": _render(stats, days),
        "meta": {"type": "note", "source_url": "", "extractor": "ob1-review", "chars": 0, "stats": stats},
    }
    capture_id = f"{today:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    cdir = cfg.capture_dir / capture_id
    cdir.mkdir(parents=True)
    (cdir / "extraction.json").write_text(json.dumps(extraction, ensure_ascii=False, indent=1))
    (cdir / "capture.json").write_text(json.dumps({"source": None}))
    (cdir / "text.md").write_text(extraction["text"])
    since = (today - timedelta(days=days)).date().isoformat()
    return {
        "capture_id": capture_id,
        "type": "note",
        "title": extraction["title"],
        "period": f"{since} .. {today.date().isoformat()}",
        "text_file": str(cdir / "text.md"),
        "summary_file": str(cdir / "summary.json"),
    }


def remember_main() -> None:
    p = argparse.ArgumentParser(description="Save stdin as one OB1 thought.")
    p.add_argument("--kind", choices=KINDS, required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--meta", default="{}", help="JSON object of extra metadata")
    a = p.parse_args()

    def run():
        try:
            meta = json.loads(a.meta)
        except ValueError as err:
            raise ToolError(f"--meta is not JSON: {err}", code=2) from err
        return remember(a.kind, a.subject, meta if isinstance(meta, dict) else {})

    run_cli(run)


def inbox_status_main() -> None:
    run_cli(inbox_status)


def open_tasks_main() -> None:
    run_cli(open_tasks)


def review_prepare_main() -> None:
    p = argparse.ArgumentParser(description="Collect the week's OB1 patterns into a capture.")
    p.add_argument("--days", type=int, default=7)
    a = p.parse_args()
    run_cli(lambda: review_prepare(a.days))
