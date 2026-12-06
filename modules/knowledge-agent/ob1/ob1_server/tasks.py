"""CalDAV broker for the agent-inbox task list in Nextcloud.

This service is the only holder of the Nextcloud app password, and this
module only ever touches one calendar: the agent can propose tasks (VTODOs in
agent-inbox) and learn what became of them, and nothing else in Nextcloud.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import unquote

import caldav
import icalendar

from .config import config

PRIORITY = 9  # lowest; proposals must not outrank my own tasks


def render_vtodo(uid: str, summary: str, description: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    cal = icalendar.Calendar()
    cal.add("prodid", "-//knowledge-agent//ob1//EN")
    cal.add("version", "2.0")
    todo = icalendar.Todo()
    todo.add("uid", uid)
    todo.add("dtstamp", now)
    todo.add("created", now)
    todo.add("summary", summary)
    todo.add("description", description)
    todo.add("priority", PRIORITY)
    todo.add("status", "NEEDS-ACTION")
    cal.add_component(todo)
    return cal.to_ical().decode()


@dataclass(frozen=True)
class Change:
    uid: str
    state: str  # completed | deleted
    completed_at: str | None


def _client() -> caldav.DAVClient:
    cfg = config()
    return caldav.DAVClient(
        url=cfg.caldav_url,
        username=cfg.caldav_user,
        password=cfg.caldav_password_file.read_text().strip(),
    )


def _calendar(client: caldav.DAVClient):
    """The agent-inbox calendar, created (tasks only) on first use."""
    cfg = config()
    principal = client.principal()
    for cal in principal.get_calendars():
        if unquote(str(cal.url)).rstrip("/").endswith(f"/{cfg.calendar_id}"):
            return cal
    return principal.make_calendar(
        name=cfg.calendar_id, cal_id=cfg.calendar_id, supported_calendar_component_set=["VTODO"]
    )


def create_task(summary: str, description: str) -> tuple[str, str]:
    """Add a VTODO; returns (uid, task_url in the Nextcloud Tasks web app)."""
    cfg = config()
    uid = f"ka-{uuid.uuid4()}"
    with _client() as client:
        todo = _calendar(client).add_todo(ical=render_vtodo(uid, summary, description))
    resource = unquote(str(todo.url)).rstrip("/").rsplit("/", 1)[-1]
    return uid, f"{cfg.tasks_web_base}/calendars/{cfg.calendar_id}/tasks/{resource}"


def changes(open_uids: set[str]) -> list[Change]:
    """For open proposals: which were completed, which were deleted."""
    with _client() as client:
        todos = _calendar(client).get_todos(include_completed=True)
    by_uid = {}
    for t in todos:
        comp = t.icalendar_component
        by_uid[str(comp.get("uid"))] = comp
    out: list[Change] = []
    for uid in sorted(open_uids):
        comp = by_uid.get(uid)
        if comp is None:
            out.append(Change(uid, "deleted", None))
        elif str(comp.get("status", "")).upper() == "COMPLETED" or comp.get("completed") is not None:
            done = comp.get("completed")
            out.append(Change(uid, "completed", done.dt.isoformat() if done is not None else None))
    return out
