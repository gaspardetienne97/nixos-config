"""ka-reconcile: close the loop on proposed tasks (systemd timer, no LLM).

For each open proposal OB1 reports as completed in agent-inbox: set the
note's `status: processed` and `completed: <date>` (compare-and-swap, see
frontmatter.py), then record the outcome. Proposals deleted without being
completed are recorded as not accepted; their notes are left alone. A note
that changed while we worked is retried on the next run.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from . import frontmatter, ob1client
from .common import config, run_cli


def find_note(vault: Path, note_id: str | None, note_path: str | None) -> Path | None:
    """The note by its frontmatter id; I may have moved it out of 00-Inbox."""
    if note_path:
        candidate = vault / note_path
        if candidate.is_file() and (not note_id or frontmatter.read_field(candidate, "id") == note_id):
            return candidate
    if not note_id:
        return None
    for path in vault.rglob("*.md"):
        if any(part.startswith(".") for part in path.relative_to(vault).parts):
            continue  # .obsidian, .stversions (Syncthing's trash), .trash
        if frontmatter.read_field(path, "id") == note_id:
            return path
    return None


def reconcile() -> dict[str, Any]:
    vault = config().vault_dir
    report: dict[str, list[str]] = {"completed": [], "deleted": [], "note_missing": [], "retry": []}
    for change in ob1client.changes():
        uid = change["uid"]
        if change["state"] == "deleted":
            ob1client.close(uid, "deleted")
            report["deleted"].append(uid)
            continue
        note = find_note(vault, change.get("note_id"), change.get("note_path"))
        if note is None:
            # The note is gone (deleted during review); still an accepted task.
            ob1client.close(uid, "completed")
            report["note_missing"].append(uid)
            continue
        done = (change.get("completed_at") or date.today().isoformat())[:10]
        if frontmatter.update(note, {"status": "processed", "completed": done}):
            ob1client.close(uid, "completed")
            report["completed"].append(str(note.relative_to(vault)))
        else:
            report["retry"].append(str(note.relative_to(vault)))
    return report


def main() -> None:
    run_cli(reconcile)
