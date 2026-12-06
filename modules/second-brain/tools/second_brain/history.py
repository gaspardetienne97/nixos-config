"""Git history for the vault. The git directory lives in the agent's state
dir (core.worktree = the vault), so nothing git-related reaches Nextcloud.

Commits are split by author: edits that arrived from devices since the last
commit ("Devices") and the agent's journaled writes ("Hermes"). Only agent
commits can be undone.
"""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from .common import CONFLICT, INVALID, Config, ToolError

AGENT_NAME, AGENT_EMAIL = "Hermes", "hermes@localhost"
DEVICES = "Devices <devices@localhost>"
HASH = re.compile(r"[0-9a-f]{4,40}")  # undo takes hashes only: no refs, no options
EXCLUDES = [
    ".obsidian/workspace*.json",
    ".sb-tmp-*",
    ".stfolder/",
    ".stversions/",
    ".trash/",
    "_remotely-save-metadata-on-remote.json",
]


def git(cfg: Config, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = [
        "git",
        "--literal-pathspecs",  # journaled paths are file names, never globs
        f"--git-dir={cfg.git_dir}",
        f"--work-tree={cfg.vault_dir}",
        "-c", f"user.name={AGENT_NAME}",
        "-c", f"user.email={AGENT_EMAIL}",
        "-c", "commit.gpgsign=false",
        "-c", "core.quotepath=false",
        *args,
    ]  # fmt: skip
    # cwd = the vault root, so pathspecs and output paths are vault-relative.
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=cfg.vault_dir)
    if check and res.returncode != 0:
        raise ToolError(f"git {args[0]} failed: {res.stderr.strip()[-500:]}")
    return res


def _inflight(cfg: Config) -> Path:
    """The journal a commit is working on; kept until the commit succeeds."""
    return cfg.pending_file.with_suffix(".inflight")


def _claimed(cfg: Config) -> Path:
    """The journal just taken from the writers, before it joins the inflight one."""
    return cfg.pending_file.with_suffix(".claim")


def init(cfg: Config) -> dict[str, Any]:
    if (cfg.git_dir / "HEAD").exists():
        return {"created": False}
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(cfg.git_dir)], check=True, capture_output=True
    )
    git(cfg, "config", "core.bare", "false")
    git(cfg, "config", "core.worktree", str(cfg.vault_dir))
    (cfg.git_dir / "info").mkdir(exist_ok=True)
    (cfg.git_dir / "info" / "exclude").write_text("\n".join(EXCLUDES) + "\n")
    git(cfg, "add", "-A")
    git(cfg, "commit", "-q", "--allow-empty", "-m", "Vault before agent v2")
    for journal in (cfg.pending_file, _claimed(cfg), _inflight(cfg)):
        journal.unlink(missing_ok=True)
    return {"created": True}


def _staged(cfg: Config) -> bool:
    return git(cfg, "diff", "--cached", "--quiet", check=False).returncode == 1


def _head(cfg: Config) -> str:
    return git(cfg, "rev-parse", "--short", "HEAD").stdout.strip()


def _files(cfg: Config, rev: str) -> list[str]:
    out = git(cfg, "diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", rev).stdout
    return [f for f in out.split("\0") if f]


def _absorb(src: Path, dst: Path) -> None:
    """Append journal `src` to `dst`, then remove `src`."""
    text = src.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):  # a write cut short; keep lines apart
        text += "\n"
    with dst.open("a", encoding="utf-8") as f:
        f.write(text)
    src.unlink()


def _claim_journal(cfg: Config) -> list[str]:
    """Take the journal away from the writers and merge it into the inflight one.

    The rename is atomic, so a write journaled meanwhile lands in a fresh
    journal for the next commit. The inflight journal outlives a failed
    commit and is committed next time.
    """
    claimed, inflight = _claimed(cfg), _inflight(cfg)
    if claimed.exists():  # a crash between the rename and the merge
        _absorb(claimed, inflight)
    try:
        os.replace(cfg.pending_file, claimed)
    except FileNotFoundError:
        pass
    else:
        _absorb(claimed, inflight)
    if not inflight.exists():
        return []
    # Only "\n" ends a line: splitlines() would also split on \x85, \u2028, ...
    return sorted({ln for ln in inflight.read_text(encoding="utf-8").split("\n") if ln})


def _stageable(cfg: Config, paths: list[str]) -> list[str]:
    """Paths `git add -A --` accepts: present on disk, or tracked (deleted since).

    A note the agent wrote and a device renamed or deleted before any commit
    is neither; git would refuse the whole add.
    """
    if not paths:
        return []
    out = git(cfg, "ls-files", "-z", "--", *paths).stdout
    tracked = set(out.split("\0"))
    return [
        p for p in paths if p in tracked or (cfg.vault_dir / p).is_file() or (cfg.vault_dir / p).is_symlink()
    ]


def _commit_device_edits(cfg: Config, exclude: list[str]) -> str | None:
    git(cfg, "add", "-A")
    if exclude:
        git(cfg, "reset", "-q", "--", *exclude)
    if not _staged(cfg):
        return None
    git(cfg, "commit", "-q", f"--author={DEVICES}", "-m", "Edits from devices")
    return _head(cfg)


def request_scan(cfg: Config) -> None:
    """Touch the file a systemd path unit watches; it runs `occ files:scan`."""
    cfg.scan_request.parent.mkdir(parents=True, exist_ok=True)
    cfg.scan_request.write_text(datetime.now().isoformat() + "\n")


def _commit_pending(cfg: Config, message: str) -> tuple[str | None, str | None]:
    """Commit device edits ("Devices"), then the journaled agent writes ("Hermes").

    Returns (agent commit, device commit), each None when there was nothing.
    """
    init(cfg)
    pending = _stageable(cfg, _claim_journal(cfg))
    device = _commit_device_edits(cfg, pending)
    agent = None
    if pending:
        git(cfg, "add", "-A", "--", *pending)
        if _staged(cfg):
            git(cfg, "commit", "-q", "-m", message)
            agent = _head(cfg)
    _inflight(cfg).unlink(missing_ok=True)
    if agent or device:
        request_scan(cfg)
    return agent, device


def commit(cfg: Config, message: str) -> dict[str, Any]:
    agent, device = _commit_pending(cfg, message)
    return {"commit": agent, "device_commit": device, "files": _files(cfg, agent) if agent else []}


def undo(cfg: Config, rev: str) -> dict[str, Any]:
    if not HASH.fullmatch(rev):
        raise ToolError(f"not a commit hash: {rev!r}", code=INVALID)
    init(cfg)
    author = git(cfg, "log", "-1", "--format=%ae", "--end-of-options", rev, check=False)
    if author.returncode != 0:
        raise ToolError(f"unknown commit {rev}", code=INVALID)
    if author.stdout.strip() != AGENT_EMAIL:
        raise ToolError(f"{rev} was not made by the agent; only agent commits can be undone", code=INVALID)
    # Uncommitted agent writes would otherwise land in the device commit and
    # could never be undone.
    pending, device = _commit_pending(cfg, "Agent writes before undo")
    if git(cfg, "revert", "--no-edit", "--end-of-options", rev, check=False).returncode != 0:
        git(cfg, "revert", "--abort", check=False)
        raise ToolError(
            f"cannot undo {rev}: a later edit changed the same lines; fix it by hand in Obsidian",
            code=CONFLICT,
            pending_commit=pending,
            device_commit=device,
        )
    request_scan(cfg)
    return {
        "reverted": rev,
        "commit": _head(cfg),
        "files": _files(cfg, "HEAD"),
        "pending_commit": pending,
        "device_commit": device,
    }
