"""Hermes' skill self-edits become proposals for the owner instead of changes.

Hermes runs `sb-propose-hook` before every skill_manage call (a pre_tool_call
shell hook, fail_closed). Reads pass; writes are appended to proposals.jsonl and
blocked. `sb-proposals` lists what is pending (identical repeats merged) and
records decisions in proposals-decisions.jsonl. Both files are append-only.
"""

from __future__ import annotations

import fcntl
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .common import INVALID, Config, ToolError

WRITE_ACTIONS = frozenset({"create", "edit", "patch", "delete", "write_file", "remove_file"})
DECISIONS = ("done", "rejected")


def _files(cfg: Config) -> tuple[Path, Path]:
    return cfg.state_dir / "proposals.jsonl", cfg.state_dir / "proposals-decisions.jsonl"


@contextmanager
def _locked(cfg: Config) -> Iterator[None]:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    with (cfg.state_dir / "proposals.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(path: Path, obj: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")


def _key(p: dict[str, Any]) -> str:
    return json.dumps([p.get("skill"), p.get("action"), p.get("args")], sort_keys=True, ensure_ascii=False)


def hook(cfg: Config, event: dict[str, Any], now: datetime) -> dict[str, Any]:
    """A Hermes pre_tool_call payload -> the hook's reply ({} lets the call run)."""
    if event.get("tool_name") != "skill_manage":
        return {}
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    action = str(args.get("action") or "")
    if action not in WRITE_ACTIONS:
        return {}
    entry = {
        "time": now.isoformat(timespec="seconds"),
        "session": event.get("session_id"),
        "skill": args.get("name"),
        "action": action,
        "args": {k: v for k, v in args.items() if k not in ("action", "name")},
    }
    proposals_file, _ = _files(cfg)
    with _locked(cfg):
        pid = len(_read(proposals_file)) + 1
        _append(proposals_file, {"id": pid, **entry})
    return {
        "action": "block",
        "message": (
            f"Recorded as proposal #{pid} for the owner's review. It is not applied; "
            "do not retry it or change the skill another way."
        ),
    }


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
    return {i for d in _read(_files(cfg)[1]) for i in d["ids"]}


def pending(cfg: Config) -> list[dict[str, Any]]:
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
    return f"{n} Hermes skill {noun} {verb} waiting for review (sb-proposals)."
