"""Hermes' skill self-edits become proposals for the owner instead of changes.

Hermes runs `sba-propose-hook` before every skill_manage call (a pre_tool_call
shell hook, fail_closed). skill_manage only changes skills (reading is skill_view /
skills_list), so every call, whatever its shape, is appended to proposals.jsonl and
blocked. `sba-proposals` lists what is pending (identical repeats merged) and
records decisions in proposals-decisions.jsonl. Both files are append-only.
"""

from __future__ import annotations

import fcntl
import json
import os
import pwd
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

from .common import INVALID, Config, ToolError

DECISIONS = ("done", "rejected")


def _files(cfg: Config) -> tuple[Path, Path]:
    return cfg.state_dir / "proposals.jsonl", cfg.state_dir / "proposals-decisions.jsonl"


@contextmanager
def _locked(cfg: Config) -> Iterator[None]:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with (cfg.state_dir / "proposals.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def require_owner(cfg: Config) -> None:
    """Files created by another user (root via plain sudo) would break the hook, which runs as Hermes."""
    try:
        owner = cfg.state_dir.stat().st_uid
    except FileNotFoundError:
        return
    if os.geteuid() != owner:
        try:
            name = pwd.getpwuid(owner).pw_name
        except KeyError:
            name = str(owner)
        raise ToolError(f"run as the state directory's owner: sudo -u {name} sba-proposals ...", code=INVALID)


def _read(path: Path) -> list[dict[str, Any]]:
    """The file's records; a line that is not one (a write torn by a crash or a full disk) is
    skipped with a note, so one bad line cannot block every skill call or the review."""
    if not path.exists():
        return []
    records = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict):
            records.append(record)
        else:
            print(f"{path.name} line {n} is not a JSON object; skipped", file=sys.stderr)
    return records


def _append(path: Path, obj: dict[str, Any]) -> None:
    line = json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("ab+") as f:
        # After a torn last line, start a new one: gluing onto it would lose this record too.
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                line = "\n" + line
        f.write(line.encode("utf-8"))


def _key(p: dict[str, Any]) -> str:
    return json.dumps([p.get("skill"), p.get("action"), p.get("args")], sort_keys=True, ensure_ascii=False)


def _joined(values: Iterable[Any]) -> str | None:
    """Distinct non-empty values in order, joined with ", " (None if there are none)."""
    return ", ".join(dict.fromkeys(str(v) for v in values if v not in (None, ""))) or None


def _field(args: dict[str, Any], field: str) -> str | None:
    """`field` of the call's operations (Hermes' shape), else of the legacy flat call."""
    ops = args.get("operations")
    # Arg repair can leave an op as a string: it names nothing (it is still in args).
    ops = [op for op in ops if isinstance(op, dict)] if isinstance(ops, list) else []
    return _joined(op.get(field) for op in ops) or _joined([args.get(field)])


def _next_id(proposals: list[dict[str, Any]]) -> int:
    # Not len + 1: a skipped or hand-deleted line would make ids collide.
    return max((p["id"] for p in proposals if isinstance(p.get("id"), int)), default=0) + 1


def hook(cfg: Config, event: dict[str, Any], now: datetime) -> dict[str, Any]:
    """A Hermes pre_tool_call payload -> the hook's reply ({} lets the call run)."""
    if event.get("tool_name") != "skill_manage":
        return {}
    # Every skill_manage call changes skills; an unknown shape is recorded too, never let through.
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    entry = {
        "time": now.isoformat(timespec="seconds"),
        "session": event.get("session_id"),
        "skill": _field(args, "name"),
        "action": _field(args, "action") or "unknown",
        "args": args,
    }
    proposals_file, decisions_file = _files(cfg)
    with _locked(cfg):
        proposals = _read(proposals_file)
        pid = _next_id(proposals)
        _append(proposals_file, {"id": pid, **entry})
        same = [p["id"] for p in proposals if _key(p) == _key(entry)]
        decision = next((d for d in _read(decisions_file) if set(d.get("ids") or ()) & set(same)), None)
    if decision is None:
        message = (f"Recorded as proposal #{pid} for the owner's review. It is not applied; "
                   "do not retry it or change the skill another way.")
    else:
        # The owner already answered this exact change; say so, or the agent keeps proposing it.
        verdict = "applied" if decision.get("decision") == "done" else "rejected"
        reason = f": {decision['reason']}" if decision.get("reason") else ""
        message = (f"Recorded as proposal #{pid}; identical to #{same[0]}, already {verdict}{reason}. "
                   "Not applied; do not retry.")
    return {"action": "block", "message": message}


IDEA_MAX = 2000


def add(cfg: Config, text: str, now: datetime) -> dict[str, Any]:
    """A change the owner asked Hermes to propose (a feature, a fix, a new
    habit), kept with the skill proposals so one list holds everything to review."""
    text = " ".join((text or "").split())
    if not 0 < len(text) <= IDEA_MAX:
        raise ToolError(f"a proposal is 1 to {IDEA_MAX} characters", code=INVALID)
    entry = {"time": now.isoformat(timespec="seconds"), "session": None, "skill": None,
             "action": "requested", "args": {"text": text}}  # fmt: skip
    with _locked(cfg):
        proposals = _read(_files(cfg)[0])
        same = next((p["id"] for p in proposals if _key(p) == _key(entry)), None)
        if same is not None and same not in _decided(cfg):
            return {"id": same, "already_pending": True}
        pid = _next_id(proposals)
        _append(_files(cfg)[0], {"id": pid, **entry})
    return {"id": pid}


def _groups(cfg: Config) -> list[dict[str, Any]]:
    """All proposals, identical repeats merged into their first entry (with `ids`)."""
    groups: dict[str, dict[str, Any]] = {}
    for p in _read(_files(cfg)[0]):
        key = _key(p)
        if key in groups:
            groups[key]["ids"].append(p["id"])
        else:
            groups[key] = {**p, "ids": [p["id"]]}
    return list(groups.values())


def _decided(cfg: Config) -> set[int]:
    return {i for d in _read(_files(cfg)[1]) for i in d.get("ids") or ()}


def pending(cfg: Config) -> list[dict[str, Any]]:
    with _locked(cfg):  # not half of a hook's or a decision's write
        decided = _decided(cfg)
        return [g for g in _groups(cfg) if g["id"] not in decided]


def decide(cfg: Config, pid: int, decision: str, reason: str | None, now: datetime) -> dict[str, Any]:
    if decision not in DECISIONS:
        raise ToolError(f"decision must be one of {', '.join(DECISIONS)}", code=INVALID)
    with _locked(cfg):
        group = next((g for g in _groups(cfg) if pid in g["ids"]), None)
        if group is None:
            raise ToolError(f"no proposal #{pid}", code=INVALID)
        if set(group["ids"]) & _decided(cfg):
            raise ToolError(f"proposal #{pid} is already decided", code=INVALID)
        _append(_files(cfg)[1], {"ids": group["ids"], "decision": decision, "reason": reason,
                                 "time": now.isoformat(timespec="seconds")})
    return {"decided": group["ids"], "decision": decision}


def reminder(cfg: Config) -> str:
    """One line for the weekly cron (empty = Hermes stays silent)."""
    n = len(pending(cfg))
    if not n:
        return ""
    noun, verb = ("proposal", "is") if n == 1 else ("proposals", "are")
    return f"{n} Hermes {noun} {verb} waiting for review (sba-proposals)."
