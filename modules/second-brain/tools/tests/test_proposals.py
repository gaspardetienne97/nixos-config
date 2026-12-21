import json
from datetime import datetime, timezone

import pytest

from second_brain import proposals
from second_brain.common import ToolError

NOW = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)


def _event(action="patch", tool="skill_manage", **args):
    return {"hook_event_name": "pre_tool_call", "tool_name": tool, "session_id": "s1",
            "tool_input": {"action": action, "name": "capture", **args}}


def test_other_tools_pass(cfg):
    assert proposals.hook(cfg, _event(tool="memory"), NOW) == {}


def _ops_event(*ops):
    return {"hook_event_name": "pre_tool_call", "tool_name": "skill_manage", "session_id": "s1",
            "tool_input": {"operations": list(ops)}}


def _blocked(got, pid):
    return got["action"] == "block" and f"proposal #{pid}" in got["message"] and "do not retry" in got["message"]


@pytest.mark.parametrize("action", ["create", "edit", "patch", "delete", "write_file", "remove_file", "view", ""])
def test_flat_calls_are_recorded_and_blocked(cfg, action):
    # The legacy flat shape; skill_manage has no read actions, so every call is a change.
    got = proposals.hook(cfg, _event(action=action, old_string="a", new_string="b"), NOW)
    assert _blocked(got, 1)
    [p] = proposals.pending(cfg)
    assert p == {"id": 1, "time": "2026-12-15T09:30:00+00:00", "session": "s1", "skill": "capture",
                 "action": action or "unknown",
                 "args": {"action": action, "name": "capture", "old_string": "a", "new_string": "b"}, "ids": [1]}


def test_an_operations_call_is_recorded_and_blocked(cfg):
    op = {"action": "patch", "name": "capture", "old_string": "a", "new_string": "b"}
    assert _blocked(proposals.hook(cfg, _ops_event(op), NOW), 1)
    [p] = proposals.pending(cfg)
    assert (p["skill"], p["action"], p["args"]) == ("capture", "patch", {"operations": [op]})


def test_a_multi_op_call_names_every_skill_and_action(cfg):
    ops = [{"action": "patch", "name": "capture", "content": "x"},
           {"action": "write_file", "name": "capture", "file_path": "a.md", "file_content": "y"},
           {"action": "delete", "name": "old-skill"}]
    assert _blocked(proposals.hook(cfg, _ops_event(*ops), NOW), 1)
    [p] = proposals.pending(cfg)
    assert (p["skill"], p["action"]) == ("capture, old-skill", "patch, write_file, delete")
    assert p["args"] == {"operations": ops}


def test_a_string_in_operations_names_nothing(cfg):
    # Hermes' arg repair can leave an op as a string; it is still recorded, in args.
    op = {"action": "create", "name": "new", "content": "x"}
    assert _blocked(proposals.hook(cfg, _ops_event('{"action": "delete"}', op), NOW), 1)
    [p] = proposals.pending(cfg)
    assert (p["skill"], p["action"]) == ("new", "create")
    assert p["args"] == {"operations": ['{"action": "delete"}', op]}


@pytest.mark.parametrize("tool_input", [{"foo": 1}, {"operations": "garbage"}, None, "x"])
def test_an_unknown_shape_is_recorded_and_blocked(cfg, tool_input):
    event = {"tool_name": "skill_manage", "session_id": "s1", "tool_input": tool_input}
    assert _blocked(proposals.hook(cfg, event, NOW), 1)
    [p] = proposals.pending(cfg)
    assert (p["skill"], p["action"]) == (None, "unknown")
    assert p["args"] == (tool_input if isinstance(tool_input, dict) else {})


def test_operations_without_names_fall_back_to_the_top_level(cfg):
    event = _ops_event("x")
    event["tool_input"].update(action="patch", name="capture")
    proposals.hook(cfg, event, NOW)
    [p] = proposals.pending(cfg)
    assert (p["skill"], p["action"]) == ("capture", "patch")


def test_identical_operations_calls_are_merged(cfg):
    op = {"action": "patch", "name": "capture", "content": "x"}
    proposals.hook(cfg, _ops_event(op), NOW)
    proposals.hook(cfg, _ops_event(dict(op)), NOW)
    proposals.hook(cfg, _ops_event({**op, "content": "y"}), NOW)
    assert [(p["id"], p["ids"]) for p in proposals.pending(cfg)] == [(1, [1, 2]), (3, [3])]


@pytest.mark.parametrize(("decision", "reason", "words"), [
    ("rejected", "too specific", "identical to #1, already rejected: too specific. Not applied; do not retry."),
    ("done", None, "identical to #1, already applied. Not applied; do not retry."),
])
def test_a_repeat_of_a_decided_proposal_says_so(cfg, decision, reason, words):
    proposals.hook(cfg, _event(old_string="a"), NOW)
    proposals.hook(cfg, _event(old_string="b"), NOW)
    proposals.decide(cfg, 1, decision, reason, NOW)
    got = proposals.hook(cfg, _event(old_string="a"), NOW)
    assert got["action"] == "block" and got["message"] == f"Recorded as proposal #3; {words}"
    assert "already" not in proposals.hook(cfg, _event(old_string="b"), NOW)["message"]  # #2 is pending
    assert [p["ids"] for p in proposals.pending(cfg)] == [[2, 4]]
    assert [json.loads(line)["id"] for line in _log(cfg).read_text().splitlines()] == [1, 2, 3, 4]


def _log(cfg):
    return cfg.state_dir / "proposals.jsonl"


def test_a_torn_last_line_is_skipped(cfg, capsys):
    proposals.hook(cfg, _event(old_string="a"), NOW)
    with _log(cfg).open("a") as f:
        f.write('{"id": 2, "skill": "cap')  # a write cut short (disk full, crash)
    assert _blocked(proposals.hook(cfg, _event(old_string="b"), NOW), 2)
    assert [p["id"] for p in proposals.pending(cfg)] == [1, 2]
    assert proposals.reminder(cfg).startswith("2 Hermes proposals")
    assert "proposals.jsonl line 2" in capsys.readouterr().err
    lines = _log(cfg).read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[2])["id"] == 2  # on its own line, not glued to the torn one


def test_ids_do_not_collide_after_a_deleted_line(cfg):
    for s in "abc":
        proposals.hook(cfg, _event(old_string=s), NOW)
    lines = _log(cfg).read_text().splitlines()
    _log(cfg).write_text("\n".join([lines[0], lines[2]]) + "\n")  # #2 removed by hand
    assert _blocked(proposals.hook(cfg, _event(old_string="d"), NOW), 4)
    assert [p["id"] for p in proposals.pending(cfg)] == [1, 3, 4]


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
    assert proposals.reminder(cfg) == "1 Hermes proposal is waiting for review (sba-proposals)."
    proposals.hook(cfg, _event(old_string="z"), NOW)
    assert proposals.reminder(cfg).startswith("2 Hermes proposals are")


def test_a_requested_proposal_joins_the_list_once(cfg):
    got = proposals.add(cfg, "  Add a short id\nto each task ", NOW)
    assert proposals.add(cfg, "Add a short id to each task", NOW) == {"id": got["id"], "already_pending": True}
    [p] = proposals.pending(cfg)
    assert p["action"] == "requested" and p["args"] == {"text": "Add a short id to each task"}
    proposals.decide(cfg, got["id"], "done", None, NOW)
    assert proposals.add(cfg, "Add a short id to each task", NOW)["id"] != got["id"]  # asked again after it was done


def test_an_empty_requested_proposal_is_refused(cfg):
    with pytest.raises(ToolError):
        proposals.add(cfg, "   ", NOW)
