import icalendar
import pytest

from second_brain import tasks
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
