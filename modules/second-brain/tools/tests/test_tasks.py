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
    assert [x["uid"] for x in tasks.listing(s, "open", "work")] == ["sp-1"]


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


def test_update_title_due_and_appended_note():
    s = FakeStore()
    t = tasks.create(s, "Check the 18TB drive", notes="reseat cables", due="2026-01-08", scope="personal", source="claude")
    out = tasks.update(s, t["id"], "personal", "hermes", title="Check  the 18TB drive (BIOS)", due="2026-01-10",
                       note="Owner is away until the 8th.")  # fmt: skip
    assert out["title"] == "Check the 18TB drive (BIOS)" and out["due"] == "2026-01-10"
    assert out["notes"].startswith("reseat cables")  # nothing replaced
    assert out["notes"].rstrip().endswith("from hermes: Owner is away until the 8th.")
    raw = s.items[t["uid"]]
    assert "SEQUENCE:1" in raw and "LAST-MODIFIED" in raw
    out = tasks.update(s, t["id"], "personal", "hermes", clear_due=True)
    assert out["due"] is None and "SEQUENCE:2" in s.items[t["uid"]]


def test_update_keeps_scope_and_refuses_work_on_personal():
    s = FakeStore()
    mine = tasks.create(s, "Private thing", scope="personal", source="c")
    work = tasks.create(s, "Review doc", scope="work", source="al")
    with pytest.raises(ToolError) as err:
        tasks.update(s, mine["id"], "work", "al", title="peek")
    assert err.value.code == INVALID and "no such task" in str(err.value)
    assert tasks.update(s, work["id"], "work", "al", note="in progress")["scope"] == "work"


@pytest.mark.parametrize("kwargs", [
    {}, {"title": "  "}, {"title": "x" * 201}, {"due": "soon"}, {"due": "2026-01-01", "clear_due": True},
    {"note": "x" * 2001},
])  # fmt: skip
def test_bad_update(kwargs):
    s = FakeStore()
    t = tasks.create(s, "A task", scope="personal", source="c")
    with pytest.raises(ToolError) as err:
        tasks.update(s, t["id"], "personal", "c", **kwargs)
    assert err.value.code == INVALID


def test_short_id_is_stable_and_finds_the_task_like_its_uid():
    s = FakeStore()
    t = tasks.create(s, "Deep clean the kitchen", scope="personal", source="c")
    assert t["id"] == tasks.short_id(t["uid"]) and len(t["id"]) == 5
    assert [x["id"] for x in tasks.listing(s, "open", "personal")] == [t["id"]]
    assert tasks.update(s, f"#{t['id'].upper()}", "personal", "c", due="2026-12-28")["due"] == "2026-12-28"
    assert tasks.complete(s, t["uid"], "personal")["done"] is True  # the full uid still works


def test_short_id_collision_asks_for_the_uid_and_ignores_hidden_tasks(monkeypatch):
    monkeypatch.setattr(tasks, "short_id", lambda uid: "aaaaa")
    s = FakeStore()
    mine = tasks.create(s, "Private", scope="personal", source="c")
    work = tasks.create(s, "Review doc", scope="work", source="al")
    # work sees only its own task, so the shared short id is not ambiguous there
    assert tasks.update(s, "aaaaa", "work", "al", note="started")["uid"] == work["uid"]
    with pytest.raises(ToolError) as err:
        tasks.complete(s, "aaaaa", "personal")
    assert err.value.code == INVALID and "use the uid" in str(err.value)
    assert tasks.complete(s, mine["uid"], "personal")["done"] is True


def test_the_stored_title_carries_the_id_and_the_view_does_not():
    s = FakeStore()
    t = tasks.create(s, "Deep clean the kitchen", scope="personal", source="c")
    raw = icalendar.Calendar.from_ical(s.items[t["uid"]]).walk("VTODO")[0]
    assert str(raw["summary"]) == f"Deep clean the kitchen [{t['id']}]"
    assert t["title"] == "Deep clean the kitchen"
    tasks.update(s, t["id"], "personal", "c", title="Deep clean the kitchen and oven")
    raw = icalendar.Calendar.from_ical(s.items[t["uid"]]).walk("VTODO")[0]
    assert str(raw["summary"]) == f"Deep clean the kitchen and oven [{t['id']}]"  # one tag, not two


def test_stamp_ids_tags_open_tasks_made_elsewhere_once():
    s = FakeStore()
    s.add("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:sp\r\nBEGIN:VTODO\r\nUID:sp-1\r\nSUMMARY:From SP\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")
    s.add("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:sp\r\nBEGIN:VTODO\r\nUID:sp-2\r\nSUMMARY:Old\r\n"
          "STATUS:COMPLETED\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")  # fmt: skip
    mine = tasks.create(s, "Already tagged", scope="personal", source="c")
    before = s.items[mine["uid"]]
    assert tasks.stamp_ids(s) == 1
    sp = icalendar.Calendar.from_ical(s.items["sp-1"]).walk("VTODO")[0]
    assert str(sp["summary"]) == f"From SP [{tasks.short_id('sp-1')}]" and int(sp["sequence"]) == 1
    assert "SUMMARY:Old\r\n" in s.items["sp-2"] and s.items[mine["uid"]] == before  # done and tagged: untouched
    assert tasks.stamp_ids(s) == 0
