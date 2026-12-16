"""Git history for the vault. The git directory lives in the agent's state
dir (core.worktree = the vault), so nothing git-related reaches Nextcloud.

Commits are split by author:
- "Snapshot": the vault as it was when the history started (never undone);
- "Devices": whatever changed on the owner's devices;
- "Hermes": the agent's writes, exactly the bytes it wrote (recorded as blobs
  at write time), marked with an `Sb-Agent:` trailer. Only these can be
  undone, except vault-init's `Sb-Agent: seed` commit of _meta/.

Before the agent overwrites a note, the note's current state is committed as
Devices, so an owner's edit never ends up inside an agent commit; an edit that
lands after the agent's write is committed as Devices after the agent commit,
so undoing the agent commit conflicts instead of erasing it.

Every mutation (vault writes, commit, undo, init) holds one exclusive lock.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .common import CONFLICT, INVALID, Config, ToolError

AGENT_NAME, AGENT_EMAIL = "Hermes", "hermes@localhost"
DEVICES = "Devices <devices@localhost>"
SNAPSHOT = "Snapshot <snapshot@localhost>"
DEVICE_MESSAGE = "Edits from devices"
MARKER = "Sb-Agent"  # trailer on agent commits: "capture", "undo" or "seed"
CAPTURE, UNDO, SEED = "capture", "undo", "seed"  # a seed (vault-init's _meta) is never undone
CLIENT = "Sb-Client"  # trailer on MCP commits: "<oauth client> (<agent name>)"
HASH = re.compile(r"[0-9a-f]{7,40}")  # undo takes hashes only: no refs, no options
OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
LOCK_TIMEOUT = 60.0
LOCK_POLL = 0.2
# `git add --ignore-errors` names each file it could not read (permissions, I/O).
UNINDEXABLE = re.compile(r"^error: unable to index file '(.*)'$", re.MULTILINE)
EXCLUDES = [
    ".obsidian/workspace*.json",
    ".sb-tmp-*",
    ".stignore",  # Syncthing's; not readable by the vault group
    ".stfolder/",
    ".stversions/",
    ".trash/",
    "_remotely-save-metadata-on-remote.json",
]

# Lock files this thread holds -> nesting depth (commit() calls init(), ...).
# Per thread: another thread (vault-mcp runs tools in a pool) must take the
# flock itself, on its own descriptor, and so wait for this one.
_local = threading.local()


def _held_now() -> dict[Path, int]:
    held = getattr(_local, "held", None)
    if held is None:
        held = _local.held = {}
    return held


os.register_at_fork(after_in_child=lambda: _held_now().clear())


def _git_env() -> dict[str, str]:
    """The caller's environment without any GIT_* variable (GIT_DIR, GIT_INDEX_FILE,
    GIT_AUTHOR_*, ...) and without system or user git config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    return env


def _git_cmd(cfg: Config, args: tuple[str, ...]) -> list[str]:
    return [
        "git",
        "--literal-pathspecs",  # journaled paths are file names, never globs
        f"--git-dir={cfg.git_dir}",
        f"--work-tree={cfg.vault_dir}",
        "-c", f"user.name={AGENT_NAME}",
        "-c", f"user.email={AGENT_EMAIL}",
        "-c", "commit.gpgsign=false",
        "-c", "core.quotepath=false",
        "-c", "core.hooksPath=/dev/null",
        "-c", "core.autocrlf=false",
        # The agent can write the git dir's config: no fsmonitor hook, no cache.
        "-c", "core.fsmonitor=false",
        "-c", "core.untrackedCache=false",
        # Auto-maintenance must finish under our lock: a detached one would
        # still hold git's lock files when _recover deletes them.
        "-c", "maintenance.autoDetach=false",
        "-c", "gc.autoDetach=false",
        *args,
    ]  # fmt: skip


def git(
    cfg: Config, *args: str, check: bool = True, input: str | bytes | None = None
) -> subprocess.CompletedProcess[str]:
    # cwd = the vault root, so pathspecs and output paths are vault-relative.
    # Bytes, decoded by hand: text mode would turn "\r\n" (and a lone "\r") into "\n".
    if isinstance(input, str):
        input = input.encode("utf-8", "surrogateescape")
    raw = subprocess.run(
        _git_cmd(cfg, args),
        capture_output=True,
        input=input,
        cwd=cfg.vault_dir,
        env=_git_env(),
    )
    res = subprocess.CompletedProcess(
        raw.args,
        raw.returncode,
        raw.stdout.decode("utf-8", "surrogateescape"),
        raw.stderr.decode("utf-8", "surrogateescape"),
    )
    if check and res.returncode != 0:
        raise ToolError(f"git {args[0]} failed: {res.stderr.strip()[-500:]}")
    return res


@contextmanager
def locked(cfg: Config) -> Iterator[None]:
    """Hold the vault lock (reentrant within a process); recover on first entry.

    Never fork without exec while holding it: the child would share the flock.
    """
    path = cfg.state_dir / "vault.lock"
    _held = _held_now()
    if path in _held:
        _held[path] += 1
        try:
            yield
        finally:
            _held[path] -= 1
        return
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o660)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ToolError("vault is busy; retry in a minute") from None
                time.sleep(LOCK_POLL)
        _held[path] = 1
        try:
            _recover(cfg)
            yield
        finally:
            del _held[path]
    finally:
        os.close(fd)  # releases the flock


def _recover(cfg: Config) -> None:
    """Undo what a killed git or tool left behind. Safe: we hold the lock, and
    nothing else runs git on this repository."""
    if not (cfg.git_dir / "HEAD").exists():
        return
    for lock in [*cfg.git_dir.glob("*.lock"), *cfg.git_dir.glob("refs/heads/*.lock")]:
        lock.unlink(missing_ok=True)
    if (cfg.git_dir / "REVERT_HEAD").exists() or (cfg.git_dir / "sequencer").exists():
        # A crash between a conflicting revert and its abort: drop the
        # conflict markers before anything commits them.
        git(cfg, "revert", "--abort", check=False)
        if (cfg.git_dir / "REVERT_HEAD").exists() or (cfg.git_dir / "sequencer").exists():
            fix = shlex.join(
                ["git", f"--git-dir={cfg.git_dir}", f"--work-tree={cfg.vault_dir}", "revert", "--abort"]
            )
            raise ToolError(f"an interrupted undo could not be cleaned up; ask the owner to run: {fix}")
    if _has_head(cfg):
        git(cfg, "reset", "-q")  # index = HEAD: nothing half-staged gets committed


def _has_head(cfg: Config) -> bool:
    return git(cfg, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0


def _inflight(cfg: Config) -> Path:
    """The journal a commit is working on; kept until the commit succeeds."""
    return cfg.pending_file.with_suffix(".inflight")


def _claimed(cfg: Config) -> Path:
    """The journal just taken from the writers, before it joins the inflight one."""
    return cfg.pending_file.with_suffix(".claim")


def _own_journals(cfg: Config) -> tuple[Path, Path, Path]:
    return (_inflight(cfg), _claimed(cfg), cfg.pending_file)  # oldest first


def _other_journals(cfg: Config) -> list[Path]:
    """Every other writer's journals (pending, .claim, .inflight): writes it made
    but has not committed yet, even after a failed commit."""
    own = set(_own_journals(cfg))
    return sorted(j for j in cfg.state_dir.glob("pending-paths*") if j not in own)


def _other_entries(cfg: Config) -> dict[str, str]:
    """{path: blob} other writers have written but not committed."""
    text = ""
    for journal in _other_journals(cfg):
        try:
            text += journal.read_text(encoding="utf-8", errors="replace") + "\n"
        except OSError:
            continue
    return _journal_entries(text)


def init(cfg: Config) -> dict[str, Any]:
    """Start the history with a snapshot of the vault; finishes a half-done init."""
    with locked(cfg):
        if _has_head(cfg):
            return {"created": False}
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(cfg.git_dir)],
            check=True,
            capture_output=True,
            env=_git_env(),
        )
        git(cfg, "symbolic-ref", "HEAD", "refs/heads/main")  # unborn: just names the branch
        git(cfg, "config", "core.bare", "false")
        git(cfg, "config", "core.worktree", str(cfg.vault_dir))
        (cfg.git_dir / "info").mkdir(exist_ok=True)
        (cfg.git_dir / "info" / "exclude").write_text("\n".join(EXCLUDES) + "\n")
        skipped = _add_all(cfg)
        git(cfg, "commit", "-q", "--allow-empty", f"--author={SNAPSHOT}", "-m", "Vault before agent v2")
        # The snapshot took every writer's uncommitted writes with it.
        for journal in cfg.state_dir.glob("pending-paths*"):
            journal.unlink(missing_ok=True)
        return {"created": True, **_unreadable(skipped)}


def store_blob(cfg: Config, data: str | bytes) -> str:
    """Store `data` (text as UTF-8, as vault.write writes it) as a blob; return its id."""
    return git(cfg, "hash-object", "-w", "--stdin", input=data).stdout.strip()


def _staged(cfg: Config) -> bool:
    return git(cfg, "diff", "--cached", "--quiet", check=False).returncode == 1


def _head(cfg: Config) -> str:
    return git(cfg, "rev-parse", "--short", "HEAD").stdout.strip()


def _files(cfg: Config, rev: str) -> list[str]:
    out = git(cfg, "diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", rev).stdout
    return [f for f in out.split("\0") if f]


def _commit_devices(cfg: Config) -> str | None:
    if not _staged(cfg):
        return None
    git(cfg, "commit", "-q", f"--author={DEVICES}", "-m", DEVICE_MESSAGE)
    return _head(cfg)


def _on_disk_blob(cfg: Config, rel: str) -> str | None:
    """The blob id of the file at `rel` as stored, or None if there is no file."""
    path = cfg.vault_dir / rel
    if not path.is_file() or path.is_symlink():
        return None
    return git(cfg, "hash-object", "--no-filters", "--", rel).stdout.strip()


def _pending_blob(cfg: Config, rel: str) -> str | None:
    """The blob of the agent's last uncommitted write to `rel`, if any."""
    text = ""
    for journal in _own_journals(cfg):
        if journal.exists():
            text += journal.read_text(encoding="utf-8", errors="replace") + "\n"
    return _journal_entries(text).get(rel)


def snapshot_path(cfg: Config, rel: str) -> str | None:
    """Before the agent writes `rel`: commit its current state if it differs
    from HEAD (edited, deleted or new on a device), as Devices.

    If the agent already wrote `rel` since the last commit, the difference is
    the agent's own: nothing to do, unless a device changed it on top, in which
    case the pending agent writes are committed first (the device edit then
    lands in its own commit after them).
    """
    with locked(cfg):
        init(cfg)
        pending = _pending_blob(cfg, rel)
        if pending is not None:
            if _on_disk_blob(cfg, rel) == pending:
                return None
            _, _, after, _ = _commit_pending(cfg, "Agent writes before a device edit")
            return after
        if rel in _other_entries(cfg):
            # Another writer's uncommitted write (a device edit on top of it, if
            # any, is committed after that writer's own commit).
            return None
        tracked = bool(git(cfg, "ls-files", "-z", "--", rel).stdout)
        if not (tracked or os.path.lexists(cfg.vault_dir / rel)):
            return None
        git(cfg, "add", "-A", "--", rel)
        return _commit_devices(cfg)


def _absorb(src: Path, dst: Path) -> None:
    """Append journal `src` to `dst`, then remove `src`."""
    text = src.read_text(encoding="utf-8", errors="replace")
    if text and not text.endswith("\n"):  # a write cut short; keep lines apart
        text += "\n"
    with dst.open("a", encoding="utf-8") as f:
        f.write(text)
    src.unlink()


def _sane(rel: str) -> bool:
    p = PurePosixPath(rel)
    return (
        bool(rel)
        and str(p) == rel
        and not p.is_absolute()
        and "\0" not in rel
        and all(part not in (".", "..") and part.lower() != ".git" for part in p.parts)
    )


def _parse_journal(cfg: Config, text: str) -> dict[str, str]:
    """{path: blob of the agent's last write}, for blobs that exist."""
    entries = _journal_entries(text)
    if entries:  # a missing blob would fail every commit from now on
        out = git(cfg, "cat-file", "--batch-check", input="".join(f"{p}\n" for p in entries.values()))
        missing = {ln.split()[0] for ln in out.stdout.splitlines() if ln.endswith(" missing")}
        entries = {rel: post for rel, post in entries.items() if post not in missing}
    return entries


def _journal_entries(text: str) -> dict[str, str]:
    """{path: blob of the agent's last write}; unreadable lines are skipped."""
    entries: dict[str, str] = {}
    for line in text.split("\n"):  # not splitlines(): JSON keeps "\n" out of a line
        try:
            item = json.loads(line)
            rel, post = item["path"], item["post"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(rel, str) and isinstance(post, str) and OID.fullmatch(post) and _sane(rel):
            entries.pop(rel, None)
            entries[rel] = post
    return entries


def _claim_journal(cfg: Config) -> dict[str, str]:
    """Take the journal from the writers and merge it into the inflight one.

    The inflight journal outlives a failed commit and is committed next time;
    the .claim step makes the merge safe against a crash.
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
        return {}
    return _parse_journal(cfg, inflight.read_text(encoding="utf-8", errors="replace"))


def _add_all(cfg: Config) -> list[str]:
    """`git add -A`, skipping files git cannot read: one unreadable file (say a
    0600 file a sync tool owns) must not block every commit. Returns them."""
    res = git(cfg, "add", "-A", "--ignore-errors", check=False)
    skipped = UNINDEXABLE.findall(res.stderr)
    if res.returncode != 0 and not skipped:
        raise ToolError(f"git add failed: {res.stderr.strip()[-500:]}")
    return skipped


def _unreadable(paths: list[str]) -> dict[str, list[str]]:
    return {"unreadable": sorted(set(paths))} if paths else {}


def _commit_device_edits(cfg: Config, exclude: list[str]) -> tuple[str | None, list[str]]:
    """Commit device edits except `exclude`; also returns the unreadable files."""
    skipped = _add_all(cfg)
    if exclude:
        git(
            cfg, "reset", "-q", "--pathspec-from-file=-", "--pathspec-file-nul",
            input="".join(f"{p}\0" for p in exclude),
        )  # fmt: skip
    return _commit_devices(cfg), skipped


def request_scan(cfg: Config) -> None:
    """Touch the file a systemd path unit watches; it runs `occ files:scan`."""
    cfg.scan_request.parent.mkdir(parents=True, exist_ok=True)
    cfg.scan_request.write_text(datetime.now().isoformat() + "\n")


def _superseded(cfg: Config, rel: str, post: str) -> bool:
    """The note changed since our write, and HEAD already holds that change.

    Device edits are never committed over a pending agent write (the paths
    are excluded), so a HEAD that matches the disk here came from another
    writer's commit, made after it wrote on top of ours."""
    disk = _on_disk_blob(cfg, rel)
    if disk is None or disk == post:
        return False
    head = git(cfg, "rev-parse", "-q", "--verify", f"HEAD:{rel}", check=False).stdout.strip()
    return head == disk


def _commit_pending(
    cfg: Config, message: str, mark: str = CAPTURE, client: str | None = None
) -> tuple[str | None, str | None, str | None, list[str]]:
    """Commit device edits, then the agent's journaled writes, then whatever
    devices changed after those writes.

    Returns (agent, devices, devices after, files git could not read)."""
    with locked(cfg):
        init(cfg)
        entries = _claim_journal(cfg)
        # A write another writer then built on and committed is in history
        # through that commit; staging ours now would turn the note back.
        paths = sorted(p for p in entries if not _superseded(cfg, p, entries[p]))
        # Other writers' uncommitted writes are theirs to commit, not a device's.
        others = sorted(_other_entries(cfg).keys() - entries.keys())
        before, skipped = _commit_device_edits(cfg, paths + others)
        agent = None
        if paths:
            # Stage the agent's bytes, not the disk: the owner may have edited since.
            info = "".join(f"100644 {entries[p]}\t{p}\0" for p in paths)
            git(cfg, "update-index", "-z", "--index-info", input=info)
            if _staged(cfg):
                trailers = ["--trailer", f"{MARKER}: {mark}"]
                if client:
                    trailers += ["--trailer", f"{CLIENT}: {' '.join(client.split())}"]
                git(cfg, "commit", "-q", "-m", message, *trailers)
                agent = _head(cfg)
        after, skipped_after = _commit_device_edits(cfg, others)
        _inflight(cfg).unlink(missing_ok=True)
        if agent or before or after:
            request_scan(cfg)
        return agent, before, after, skipped + skipped_after


def commit_client(cfg: Config, rev: str) -> str | None:
    """The Sb-Client trailer of `rev` (an MCP commit), or None."""
    out = git(cfg, "log", "-1", f"--format=%(trailers:key={CLIENT},valueonly)", "--end-of-options", rev).stdout
    return out.strip() or None


def commit(cfg: Config, message: str, mark: str = CAPTURE, client: str | None = None) -> dict[str, Any]:
    # One line, never empty: an empty message would leave the Sb-Agent trailer
    # as the subject (not a trailer, so undo would refuse the commit forever),
    # and a multi-line one could swallow the trailer into its own paragraph.
    subject = " ".join(message.split())
    if not subject:
        raise ToolError(
            "empty commit message; describe the capture, e.g. 'Capture: <title>'", code=INVALID
        )
    agent, before, after, skipped = _commit_pending(cfg, subject, mark, client)
    return {
        "commit": agent,
        "device_commit": before,
        "device_commit_after": after,
        "files": _files(cfg, agent) if agent else [],
        **_unreadable(skipped),
    }


# Agent-maintained notes that only ever gain lines at the end. Each capture
# appends to them, so the next capture's lines sit right after this one's and
# a plain revert of an older capture conflicts there. They are resolved by
# removing exactly the lines the reverted commit added. The agents' inbox and
# running lists also only gain lines from agents (the librarian and the owner
# remove or tick them), so the same holds: a line already gone stays gone.
APPEND_ONLY = ("_meta/index.md", "_meta/log.md", "_meta/inbox.md")
APPEND_ONLY_FOLDERS = ("30-Resources/Lists/",)


def _append_only(rel: str) -> bool:
    return rel in APPEND_ONLY or (rel.startswith(APPEND_ONLY_FOLDERS) and rel.count("/") == 2)


def _resolve_append_only(cfg: Config, full: str) -> bool:
    """After a conflicted revert: if every conflict is in an APPEND_ONLY note,
    resolve those and return True; otherwise leave everything for the abort."""
    unmerged = git(cfg, "diff", "--name-only", "--diff-filter=U").stdout.split("\n")
    unmerged = [p for p in unmerged if p]
    if not unmerged or not all(_append_only(p) for p in unmerged):
        return False
    for rel in unmerged:
        ours = git(cfg, "show", f"HEAD:{rel}").stdout
        diff = git(cfg, "diff", "--no-color", "-U0", f"{full}^", full, "--", rel).stdout
        # Entries only ("- …" lines): when the reverted commit created the note
        # (a list's first item), its frontmatter and heading stay for the later entries.
        added = [ln[1:] for ln in diff.split("\n") if ln.startswith("+- ")]
        lines = ours.splitlines(keepends=True)
        for line in added:
            for i, cur in enumerate(lines):
                if cur.rstrip("\r\n") == line.rstrip("\r"):
                    del lines[i]
                    break
        with (cfg.vault_dir / rel).open("w", encoding="utf-8", newline="") as f:
            f.write("".join(lines))
        git(cfg, "add", "--", rel)
    return True


def undo(cfg: Config, rev: str) -> dict[str, Any]:
    if not HASH.fullmatch(rev):
        raise ToolError(f"not a commit hash: {rev!r}", code=INVALID)
    with locked(cfg):
        init(cfg)
        res = git(cfg, "rev-parse", "--verify", "-q", "--end-of-options", f"{rev}^{{commit}}", check=False)
        if res.returncode != 0:
            raise ToolError(f"unknown commit {rev}", code=INVALID)
        full = res.stdout.strip()
        if len(git(cfg, "rev-list", "--parents", "-n1", "--end-of-options", full).stdout.split()) != 2:
            raise ToolError(f"{rev} cannot be undone (initial snapshot or merge)", code=INVALID)
        author = git(cfg, "log", "-1", "--format=%ae", "--end-of-options", full).stdout.strip()
        marks = git(
            cfg, "log", "-1", f"--format=%(trailers:key={MARKER},valueonly)", "--end-of-options", full
        ).stdout.split()
        if author == AGENT_EMAIL and SEED in marks:  # undoing it would delete _meta/
            raise ToolError("the _meta seed cannot be undone", code=INVALID)
        if author != AGENT_EMAIL or not {CAPTURE, UNDO} & set(marks):
            raise ToolError(
                f"{rev} is not an agent commit; only the agent's own commits can be undone", code=INVALID
            )
        # Uncommitted agent writes would otherwise end up in a Devices commit.
        pending, before, after, skipped = _commit_pending(cfg, "Agent writes before undo")
        extra = {
            "pending_commit": pending,
            "device_commit": before,
            "device_commit_after": after,
            **_unreadable(skipped),
        }
        res = git(cfg, "revert", "--no-commit", "--end-of-options", full, check=False)
        if res.returncode != 0 and not _resolve_append_only(cfg, full):
            conflicted = (cfg.git_dir / "REVERT_HEAD").exists() or bool(git(cfg, "ls-files", "-u").stdout)
            git(cfg, "revert", "--abort", check=False)
            if conflicted:
                raise ToolError(
                    f"cannot undo {rev}: a later edit changed the same lines; fix it by hand in Obsidian",
                    code=CONFLICT,
                    **extra,
                )
            raise ToolError(f"cannot undo {rev}: {res.stderr.strip()[-500:]}", **extra)
        if not _staged(cfg):
            git(cfg, "revert", "--quit", check=False)
            return {"reverted": full, "commit": None, "files": [], "already_undone": True, **extra}
        subject = git(cfg, "log", "-1", "--format=%s", "--end-of-options", full).stdout.strip()
        git(
            cfg, "commit", "-q", "-m", f'Revert "{subject}"\n\nThis reverts commit {full}.',
            "--trailer", f"{MARKER}: {UNDO}",
        )  # fmt: skip
        request_scan(cfg)
        return {
            "reverted": full,
            "commit": _head(cfg),
            "files": _files(cfg, "HEAD"),
            "already_undone": False,
            **extra,
        }
