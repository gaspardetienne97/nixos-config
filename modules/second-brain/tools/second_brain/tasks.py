"""Tasks in Nextcloud (CalDAV VTODOs in one list, imported by Super
Productivity). Work-scope tasks carry CATEGORIES:work and are the only ones
work clients see or complete."""

from __future__ import annotations

import hashlib
import re
import sys
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import icalendar

from .common import INVALID, Config, ToolError

WORK = "work"
SCOPES = ("personal", WORK)
TITLE_MAX, NOTES_MAX, DONE_NOTE_MAX, UPDATE_NOTE_MAX = 200, 4000, 500, 2000
SHORT_ID = re.compile(r"[0-9a-f]{5}")


def short_id(uid: str) -> str:
    """A task's short id, for saying "task 3fa9c": derived from its UID, so it
    never changes and tasks made in other apps have one too."""
    return hashlib.sha256(uid.encode()).hexdigest()[:5]


_TAG = re.compile(r"\s*\[[0-9a-f]{5}\]$")


def _bare(summary: str) -> str:
    return _TAG.sub("", summary)


def _titled(title: str, uid: str) -> str:
    """The title the task list stores: the id on the end, so Super Productivity
    (which shows only the title) shows it too. Brackets, not "#": that is its tag syntax."""
    return f"{_bare(title)} [{short_id(uid)}]"


def _touch(t: icalendar.Todo) -> None:
    now = datetime.now(UTC)
    t.pop("last-modified", None)
    t.add("last-modified", now)
    t.pop("dtstamp", None)
    t.add("dtstamp", now)
    t["sequence"] = int(t.get("sequence", 0)) + 1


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
        "id": short_id(str(t["uid"])),
        "uid": str(t["uid"]),
        "title": _bare(str(t.get("summary", ""))),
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
    uid = f"sb-{uuid.uuid4()}"
    t.add("uid", uid)
    t.add("dtstamp", now)
    t.add("created", now)
    t.add("summary", _titled(title, uid))
    t.add("status", "NEEDS-ACTION")
    origin = f"From {' '.join(source.split())[:80]}." + (f" {link}" if link else "")
    t.add("description", "\n\n".join(x for x in (notes.strip(), origin) if x))
    if due_date:
        t.add("due", due_date)
    if scope == WORK:
        t.add("categories", [WORK])
    cal = icalendar.Calendar()
    cal.add("prodid", "-//second-brain//sba-mcp//EN")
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


def _find(store: Store, task_id: str, scope: str) -> tuple[icalendar.Calendar, icalendar.Todo]:
    """A task by its short id or full UID, among the tasks this scope can see
    (work learns nothing about personal ones: the same answer as a missing task)."""
    task_id = task_id.strip()
    short = task_id.lower().lstrip("#")
    matches = []
    for ical in store.all():
        cal = icalendar.Calendar.from_ical(ical)
        todos = cal.walk("VTODO")
        if not todos or (scope == WORK and not _is_work(todos[0])):
            continue
        uid = str(todos[0]["uid"])
        if uid == task_id:
            return cal, todos[0]
        if SHORT_ID.fullmatch(short) and short_id(uid) == short:
            matches.append((cal, todos[0]))
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ToolError(f"{len(matches)} tasks share the id {short}; use the uid from list_tasks", code=INVALID)
    raise ToolError(f"no such task: {task_id}", code=INVALID)


def update(
    store: Store, uid: str, scope: str, source: str, *, title: str | None = None,
    due: str | None = None, clear_due: bool = False, note: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Retitle, move or clear the due date, or append a dated note. Never
    replaces the notes, deletes, or changes scope: a bad edit stays visible."""
    _scope(scope)
    if title is None and due is None and not clear_due and not note:
        raise ToolError("nothing to change: give a title, due, clear_due or note", code=INVALID)
    if due is not None and clear_due:
        raise ToolError("give due or clear_due, not both", code=INVALID)
    if title is not None:
        title = " ".join(title.split())
        if not 0 < len(title) <= TITLE_MAX:
            raise ToolError(f"a title is 1 to {TITLE_MAX} characters", code=INVALID)
    try:
        due_date = date.fromisoformat(due) if due is not None else None
    except ValueError:
        raise ToolError("due must be YYYY-MM-DD", code=INVALID) from None
    if note is not None:
        note = " ".join(note.split())
        if len(note) > UPDATE_NOTE_MAX:
            raise ToolError(f"a note is at most {UPDATE_NOTE_MAX} characters", code=INVALID)
    cal, t = _find(store, uid, scope)
    uid = str(t["uid"])
    if title is not None:
        t["summary"] = _titled(title, uid)
    if due_date is not None or clear_due:
        t.pop("due", None)
        if due_date is not None:
            t.add("due", due_date)
    if note:
        stamp = datetime.now(UTC).date().isoformat()
        who = " ".join(source.split())[:80]
        t["description"] = f"{t.get('description', '')}\n\n{stamp}, from {who}: {note}".strip()
    _touch(t)
    store.replace(uid, cal.to_ical().decode())
    return _view(t)


def complete(store: Store, uid: str, scope: str, note: str | None = None) -> dict[str, Any]:
    _scope(scope)
    cal, t = _find(store, uid, scope)
    if _done(t):
        return _view(t)
    t["status"] = "COMPLETED"
    t.add("completed", datetime.now(UTC))
    t["percent-complete"] = 100
    if note and (n := " ".join(note.split())[:DONE_NOTE_MAX]):
        t["description"] = f"{t.get('description', '')}\n\nDone: {n}".strip()
    store.replace(str(t["uid"]), cal.to_ical().decode())
    return _view(t)


def stamp_ids(store: Store) -> int:
    """Put the id on the end of every open task's title that lacks it (tasks
    made in Super Productivity or before ids). Returns how many changed."""
    changed = 0
    for ical in store.all():
        cal = icalendar.Calendar.from_ical(ical)
        todos = cal.walk("VTODO")
        if not todos or _done(todos[0]):
            continue
        t, uid = todos[0], str(todos[0]["uid"])
        summary = str(t.get("summary", ""))
        if summary.strip() and summary != _titled(summary, uid):
            t["summary"] = _titled(summary, uid)
            _touch(t)
            store.replace(uid, cal.to_ical().decode())
            changed += 1
    return changed


def caldav_client(cfg: Config, *, timeout: int = 30):
    import caldav  # heavy; only the server needs it

    if not (cfg.caldav_url and cfg.caldav_password_file):
        raise ToolError("Nextcloud CalDAV is not configured on this server")
    return caldav.DAVClient(
        url=cfg.caldav_url, username=cfg.caldav_user,
        password=cfg.caldav_password_file.read_text().strip(), timeout=timeout,
    )  # fmt: skip


def _nextcloud_events(cfg: Config, start: datetime, end: datetime) -> list[icalendar.Event]:
    with caldav_client(cfg, timeout=8) as client:
        for calendar in client.get_principal().get_calendars():
            if unquote(str(calendar.url)).rstrip("/").endswith(f"/{cfg.calendar_id}"):
                return [result.component for result in calendar.search(event=True, start=start, end=end, expand=True)]
    raise ToolError("Hermes's Nextcloud calendar could not be found")


def calendar_agenda(cfg: Config, days: int, on: str | None = None, accounts=None) -> dict[str, Any]:
    """Read the configured event calendars over a bounded range of local dates."""
    if not (cfg.calendar_id or accounts):
        raise ToolError("Hermes's calendar is not configured")
    if type(days) is not int or not 1 <= days <= 14:
        raise ToolError("days must be between 1 and 14", code=INVALID)
    tz = ZoneInfo(cfg.calendar_timezone)
    try:
        first = date.fromisoformat(on) if on is not None else datetime.now(tz).date()
        last = first + timedelta(days=days)
    except (ValueError, OverflowError):
        raise ToolError("date must be a valid YYYY-MM-DD", code=INVALID) from None

    start, end = (datetime.combine(day, time.min, tz) for day in (first, last))

    def local(value: date) -> str:
        if isinstance(value, datetime):
            aware = value if value.tzinfo is not None else value.replace(tzinfo=tz)
            return aware.astimezone(tz).isoformat()
        return value.isoformat()

    def view(source: str, event: icalendar.Event) -> dict[str, Any]:
        return {
            "source": source,
            "title": str(event.get("summary", "")).strip() or "(untitled event)",
            "start": local(event.start),
            "end": local(event.end),
            "all_day": not isinstance(event.start, datetime),
        }

    events, unavailable = [], []

    def add_source(name, read):
        try:
            source_events = [
                view(name, event) for event in read()
                if str(event.get("status", "")).upper() != "CANCELLED"
            ]
        except Exception as err:
            # Provider errors can include the private subscription URL; ours name only the cause.
            print(f"calendar {name}: {err if isinstance(err, ToolError) else type(err).__name__}", file=sys.stderr)
            unavailable.append(name)
        else:
            events.extend(source_events)

    if cfg.calendar_id:
        add_source("Nextcloud", lambda: _nextcloud_events(cfg, start, end))
    for account_id, account in (accounts or {}).items():
        name = {"google": "Google", "outlook": "Outlook"}.get(account_id, account_id)
        add_source(name, lambda: account.calendar_events(start, end))
    return {
        "timezone": tz.key,
        "events": sorted(events, key=lambda event: event["start"]),
        "unavailable": unavailable,
    }


class CalDAVStore:
    """The one Nextcloud task list, created (VTODO only) on first use."""

    def __init__(self, cfg: Config):
        self._client = caldav_client(cfg)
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
