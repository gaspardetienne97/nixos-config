from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import icalendar
import pytest

from second_brain import mail, tasks
from second_brain.common import INVALID, ToolError


class FakeStore:
    def __init__(self):
        self.items: dict[str, str] = {}

    def add(self, ical: str) -> None:
        uid = str(icalendar.Calendar.from_ical(ical).walk("VTODO")[0]["uid"])
        self.items[uid] = ical

    def all(self) -> list[str]:
        return list(self.items.values())

    def replace(self, uid: str, ical: str) -> None:
        if uid not in self.items:
            raise KeyError(uid)
        self.items[uid] = ical


def test_agenda_combines_sources_and_keeps_partial_results(cfg, monkeypatch):
    local = mail._event("All day", date(2026, 12, 17), date(2026, 12, 18))
    google = mail._event("Appointment", datetime(2026, 12, 17, 15, tzinfo=UTC),
                         datetime(2026, 12, 17, 16, tzinfo=UTC))
    google.add("description", "Private meeting notes")
    monkeypatch.setattr(tasks, "_nextcloud_events", lambda *_: [local])

    def unavailable(*_):
        raise ToolError("provider failed")

    accounts = {"google": SimpleNamespace(calendar_events=lambda *_: [google]),
                "outlook": SimpleNamespace(calendar_events=unavailable)}
    result = tasks.calendar_agenda(replace(cfg, calendar_id="personal", calendar_timezone="America/New_York"),
                                   1, "2026-12-17", accounts)
    assert result == {
        "timezone": "America/New_York",
        "events": [
            {"source": "Nextcloud", "title": "All day", "start": "2026-12-17", "end": "2026-12-18", "all_day": True},
            {"source": "Google", "title": "Appointment", "start": "2026-12-17T10:00:00-05:00",
             "end": "2026-12-17T11:00:00-05:00", "all_day": False},
        ],
        "unavailable": ["Outlook"],
    }


@pytest.mark.parametrize(("provider", "path"), [("google", "/drafts"), ("outlook", "/messages")])
def test_draft_and_archive_use_explicit_mailbox_endpoints(provider, path, tmp_path, monkeypatch):
    office = mail.OfficeAccount(provider, tmp_path / provider)
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {"id": "result"}

    monkeypatch.setattr(office, "request", request)
    assert office.draft("owner@example.net", "Subject", "Proposed reply") == {"draft_id": "result"}
    assert calls[0][:2] == ("POST", path)
    office.organize("original", "archive")
    assert calls[-1][1] == "/messages/original/" + ("modify" if provider == "google" else "move")
    with pytest.raises(ToolError, match="unknown organization action"):
        office.organize("original", "send")
    assert len(calls) == 2


def test_reply_draft_preserves_the_original_gmail_thread(tmp_path, monkeypatch):
    import base64
    from email import message_from_bytes

    account = mail.OfficeAccount("google", tmp_path / "google")

    def request(method, path, **kwargs):
        if method == "GET":
            assert path == "/messages/original"
            return {"threadId": "thread", "payload": {"headers": [
                {"name": "Subject", "value": "Original subject"},
                {"name": "From", "value": "sender@example.net"},
                {"name": "Reply-To", "value": "replies@example.net"},
                {"name": "Message-ID", "value": "<original@example.net>"},
            ]}}
        assert (method, path) == ("POST", "/drafts")
        draft = kwargs["json"]["message"]
        assert draft["threadId"] == "thread"
        message = message_from_bytes(base64.urlsafe_b64decode(draft["raw"]))
        assert message["To"] == "replies@example.net"
        assert message["In-Reply-To"] == "<original@example.net>"
        assert message["Subject"] == "Original subject"
        return {"id": "draft-id"}

    monkeypatch.setattr(account, "request", request)
    assert account.draft("", "", "A reply", "original") == {"draft_id": "draft-id"}


def test_yahoo_uses_server_folder_flags_and_rejects_stale_message_ids(tmp_path):
    account = mail.YahooAccount(tmp_path / "yahoo")
    client = SimpleNamespace(list=lambda: ("OK", [
        rb'(\HasNoChildren \Drafts) "/" "Draft"',
        rb'(\HasNoChildren \Trash) "/" "Trash"',
        rb'(\HasNoChildren \Archive) "/" "Mail Archive"',
    ]))
    assert account._folder(client, "\\Drafts", "Drafts") == b'"Draft"'
    assert account._folder(client, "\\Archive", "Archive") == b'"Mail Archive"'
    with pytest.raises(ToolError, match="folder not found"):
        account._folder(client, None, "Trash")
    assert account._uid("15:37", "15") == "37"
    with pytest.raises(ToolError, match="stale"):
        account._uid("15:37", "16")


def test_create_list_complete():
    s = FakeStore()
    t = tasks.create(
        s, "Call the luthier", notes="about the neck", due="2026-12-19", scope="personal",
        source="claude-app", link="obsidian://open?file=x",
    )  # fmt: skip
    tasks.create(s, "Review on-call doc", scope="work", source="al")
    assert t["due"] == "2026-12-19" and t["scope"] == "personal" and "From claude-app." in t["notes"]
    assert {x["title"] for x in tasks.listing(s, "open", "personal")} == {"Call the luthier", "Review on-call doc"}
    assert [x["title"] for x in tasks.listing(s, "open", "work")] == ["Review on-call doc"]
    tasks.complete(s, t["id"], "personal", note="booked for Saturday")
    done = tasks.listing(s, "done", "personal")
    assert [x["title"] for x in done] == ["Call the luthier"]
    assert "booked for Saturday" in done[0]["notes"]
    assert [x["title"] for x in tasks.listing(s, "open", "personal")] == ["Review on-call doc"]


def test_work_cannot_see_or_complete_a_personal_task():
    s = FakeStore()
    t = tasks.create(s, "Private thing", scope="personal", source="c")
    with pytest.raises(ToolError) as err:
        tasks.complete(s, t["id"], "work")
    assert err.value.code == INVALID and "no such task" in str(err.value)
    assert tasks.listing(s, "open", "work") == []


def test_completing_twice_changes_nothing():
    s = FakeStore()
    t = tasks.create(s, "x", scope="personal", source="c")
    tasks.complete(s, t["id"], "personal")
    before = dict(s.items)
    assert tasks.complete(s, t["id"], "personal")["done"] is True
    assert s.items == before


def test_work_category_among_others():
    s = FakeStore()
    s.add(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:sp\r\nBEGIN:VTODO\r\nUID:sp-1\r\nSUMMARY:From SP\r\n"
        "CATEGORIES:home\r\nCATEGORIES:work,x\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
    )
    assert [x["id"] for x in tasks.listing(s, "open", "work")] == ["sp-1"]


@pytest.mark.parametrize("due", ["tomorrow", "2026-13-01", "12/19/2026"])
def test_bad_due(due):
    with pytest.raises(ToolError) as err:
        tasks.create(FakeStore(), "x", due=due, scope="personal", source="c")
    assert err.value.code == INVALID


@pytest.mark.parametrize(
    ("title", "notes", "scope"), [("", "", "personal"), ("x" * 201, "", "personal"), ("x", "n" * 4001, "personal"), ("x", "", "team")]
)
def test_bad_create(title, notes, scope):
    with pytest.raises(ToolError) as err:
        tasks.create(FakeStore(), title, notes=notes, scope=scope, source="c")
    assert err.value.code == INVALID


def test_bad_status():
    with pytest.raises(ToolError) as err:
        tasks.listing(FakeStore(), "all", "personal")
    assert err.value.code == INVALID
