"""Tasks in Nextcloud (CalDAV VTODOs in one list, imported by Super
Productivity). Work-scope tasks carry CATEGORIES:work and are the only ones
work clients see or complete."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any, Protocol
from urllib.parse import unquote

import icalendar

from .common import INVALID, Config, ToolError

WORK = "work"
SCOPES = ("personal", WORK)
TITLE_MAX, NOTES_MAX, DONE_NOTE_MAX = 200, 4000, 500


class Store(Protocol):
    def add(self, ical: str) -> None: ...
    def all(self) -> list[str]: ...
    def replace(self, uid: str, ical: str) -> None: ...


def _scope(scope: str) -> str:
    if scope not in SCOPES:
        raise ToolError("scope must be personal or work", code=INVALID)
    return scope


def _todos(ical: str) -> list[icalendar.Todo]:
    return icalendar.Calendar.from_ical(ical).walk("VTODO")


def _is_work(t: icalendar.Todo) -> bool:
    cats = t.get("categories")
    props = [] if cats is None else (cats if isinstance(cats, list) else [cats])
    return any(WORK in (str(c).strip().lower() for c in p.cats) for p in props)


def _done(t: icalendar.Todo) -> bool:
    return str(t.get("status", "")).upper() == "COMPLETED"


def _view(t: icalendar.Todo) -> dict[str, Any]:
    due = t.get("due")
    return {
        "id": str(t["uid"]),
        "title": str(t.get("summary", "")),
        "notes": str(t.get("description", "")),
        "due": due.dt.isoformat() if due else None,
        "done": _done(t),
        "scope": WORK if _is_work(t) else "personal",
    }


def create(
    store: Store, title: str, *, scope: str, source: str, notes: str = "",
    due: str | None = None, link: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    _scope(scope)
    title = " ".join(title.split())
    if not 0 < len(title) <= TITLE_MAX or len(notes) > NOTES_MAX:
        raise ToolError(f"a title is 1 to {TITLE_MAX} characters, notes at most {NOTES_MAX}", code=INVALID)
    try:
        due_date = date.fromisoformat(due) if due else None
    except ValueError:
        raise ToolError("due must be YYYY-MM-DD", code=INVALID) from None
    now = datetime.now(UTC)
    t = icalendar.Todo()
    t.add("uid", f"sb-{uuid.uuid4()}")
    t.add("dtstamp", now)
    t.add("created", now)
    t.add("summary", title)
    t.add("status", "NEEDS-ACTION")
    origin = f"From {' '.join(source.split())[:80]}." + (f" {link}" if link else "")
    t.add("description", "\n\n".join(x for x in (notes.strip(), origin) if x))
    if due_date:
        t.add("due", due_date)
    if scope == WORK:
        t.add("categories", [WORK])
    cal = icalendar.Calendar()
    cal.add("prodid", "-//second-brain//vault-mcp//EN")
    cal.add("version", "2.0")
    cal.add_component(t)
    store.add(cal.to_ical().decode())
    return _view(t)


def listing(store: Store, status: str, scope: str) -> list[dict[str, Any]]:
    _scope(scope)
    if status not in ("open", "done"):
        raise ToolError("status must be open or done", code=INVALID)
    out = []
    for ical in store.all():
        for t in _todos(ical):
            if (scope == WORK and not _is_work(t)) or _done(t) != (status == "done"):
                continue
            out.append(_view(t))
    return sorted(out, key=lambda v: (v["due"] or "9999", v["title"]))


def complete(store: Store, uid: str, scope: str, note: str | None = None) -> dict[str, Any]:
    _scope(scope)
    for ical in store.all():
        cal = icalendar.Calendar.from_ical(ical)
        todos = cal.walk("VTODO")
        if not todos or str(todos[0]["uid"]) != uid:
            continue
        t = todos[0]
        if scope == WORK and not _is_work(t):
            break  # the same answer as a missing task: work learns nothing about personal ones
        if _done(t):
            return _view(t)
        t["status"] = "COMPLETED"
        t.add("completed", datetime.now(UTC))
        t["percent-complete"] = 100
        if note and (n := " ".join(note.split())[:DONE_NOTE_MAX]):
            t["description"] = f"{t.get('description', '')}\n\nDone: {n}".strip()
        store.replace(uid, cal.to_ical().decode())
        return _view(t)
    raise ToolError(f"no such task: {uid}", code=INVALID)


class CalDAVStore:
    """The one Nextcloud task list, created (VTODO only) on first use."""

    def __init__(self, cfg: Config):
        import caldav  # heavy; only the server needs it

        if not (cfg.caldav_url and cfg.caldav_password_file):
            raise ToolError("tasks are not configured on this server")
        self._client = caldav.DAVClient(
            url=cfg.caldav_url, username=cfg.caldav_user,
            password=cfg.caldav_password_file.read_text().strip(), timeout=30,
        )  # fmt: skip
        principal = self._client.get_principal()
        for c in principal.get_calendars():
            if unquote(str(c.url)).rstrip("/").endswith(f"/{cfg.task_list}"):
                self._cal = c
                break
        else:
            self._cal = principal.make_calendar(
                name="Agent inbox", cal_id=cfg.task_list, supported_calendar_component_set=["VTODO"]
            )

    def add(self, ical: str) -> None:
        self._cal.add_todo(ical=ical)

    def all(self) -> list[str]:
        return [t.data for t in self._cal.get_todos(include_completed=True)]

    def replace(self, uid: str, ical: str) -> None:
        todo = self._cal.get_todo_by_uid(uid)
        todo.data = ical
        todo.save()
