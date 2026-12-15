from datetime import datetime, timezone

import pytest

from second_brain import proposals
from second_brain.common import ToolError

NOW = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)


def _event(action="patch", tool="skill_manage", **args):
    return {"hook_event_name": "pre_tool_call", "tool_name": tool, "session_id": "s1",
            "tool_input": {"action": action, "name": "capture", **args}}


@pytest.mark.parametrize("action", ["view", "list", "", None])
def test_reads_pass(cfg, action):
    assert proposals.hook(cfg, _event(action=action), NOW) == {}
    assert proposals.pending(cfg) == []


def test_other_tools_pass(cfg):
    assert proposals.hook(cfg, _event(tool="memory"), NOW) == {}


@pytest.mark.parametrize("action", sorted(proposals.WRITE_ACTIONS))
def test_writes_are_recorded_and_blocked(cfg, action):
    got = proposals.hook(cfg, _event(action=action, old_string="a", new_string="b"), NOW)
    assert got["action"] == "block" and "proposal #1" in got["message"] and "do not retry" in got["message"]
    [p] = proposals.pending(cfg)
    assert p == {"id": 1, "time": "2026-12-15T09:30:00+00:00", "session": "s1", "skill": "capture",
                 "action": action, "args": {"old_string": "a", "new_string": "b"}, "ids": [1]}


def test_identical_repeats_are_merged(cfg):
    for _ in range(3):
        proposals.hook(cfg, _event(old_string="a", new_string="b"), NOW)
    proposals.hook(cfg, _event(old_string="a", new_string="c"), NOW)
    assert [(p["id"], p["ids"]) for p in proposals.pending(cfg)] == [(1, [1, 2, 3]), (4, [4])]


def test_decisions_cover_the_repeats(cfg):
    for _ in range(2):
        proposals.hook(cfg, _event(old_string="a", new_string="b"), NOW)
    proposals.hook(cfg, _event(old_string="x", new_string="y"), NOW)
    assert proposals.decide(cfg, 1, "done", None, NOW) == {"decided": [1, 2], "decision": "done"}
    assert proposals.decide(cfg, 3, "rejected", "too specific", NOW)["decided"] == [3]
    assert proposals.pending(cfg) == []


@pytest.mark.parametrize("pid", [0, 9])
def test_unknown_proposal(cfg, pid):
    proposals.hook(cfg, _event(), NOW)
    with pytest.raises(ToolError) as e:
        proposals.decide(cfg, pid, "done", None, NOW)
    assert e.value.code == 2


def test_deciding_twice(cfg):
    proposals.hook(cfg, _event(), NOW)
    proposals.decide(cfg, 1, "done", None, NOW)
    with pytest.raises(ToolError) as e:
        proposals.decide(cfg, 1, "rejected", "no", NOW)
    assert "already decided" in str(e.value)


def test_reminder(cfg):
    assert proposals.reminder(cfg) == ""
    proposals.hook(cfg, _event(), NOW)
    assert proposals.reminder(cfg) == "1 Hermes skill proposal is waiting for review (sb-proposals)."
    proposals.hook(cfg, _event(old_string="z"), NOW)
    assert proposals.reminder(cfg).startswith("2 Hermes skill proposals are")
