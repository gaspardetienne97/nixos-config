"""Console entry points. Every command prints one JSON object (common.py).

Usage errors are JSON too (exit 2); only --help prints plain text. config()
is read inside run_cli, so a bad SB_* variable is a JSON error, not a traceback.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NoReturn

from . import daily, history, vault
from .common import INVALID, ToolError, config, emit, run_cli

# Notes are small; a bigger --text-file is almost surely a raw transcript or
# extraction passed by mistake.
MAX_TEXT_BYTES = 1024 * 1024

EPILOG = """\
Prints one JSON object. Exit codes:
  0 ok
  1 failed
  2 bad input (fix and retry)
  3 rate limited (retry later)
  4 conflict (vault-read again, redo the edit)"""

DASH_HINT = "(if a value starts with '-', write --opt=VALUE, or put -- before positional arguments)"
PATH_HELP = "vault-relative path, e.g. '30-Resources/AI coding.md'"
EXPECT_HELP = "the note's hash from vault-read"

# Hermes (agent/shell_hooks.py, BLOCK_EXIT_CODE) blocks a pre_tool_call whose hook exits 2.
# Any other failing exit with a non-directive JSON stdout (run_cli's {"error": ...}) lets
# the call run, so sb-propose-hook reports its own failures this way, never via run_cli.
HOOK_BLOCK = 2


class _Parser(argparse.ArgumentParser):
    """An ArgumentParser whose usage errors are one JSON object on stdout (exit 2).

    Subparsers inherit the class (add_subparsers defaults parser_class to it),
    and with it these defaults: no abbreviated options (--text must not
    silently mean --text-file) and the exit-code epilog.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        kwargs.setdefault("epilog", EPILOG)
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        if sys.version_info >= (3, 14):
            kwargs.setdefault("color", False)  # no ANSI escapes in the JSON usage
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        if "expected one argument" in message or "required" in message:
            message = f"{message} {DASH_HINT}"
        emit({"error": f"{self.prog}: {message}", "usage": self.format_usage().strip()})
        sys.exit(INVALID)


def _positive(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1: {n}")
    return n


def _text(path: str) -> str:
    """The UTF-8 text of `path` (or stdin for "-"), at most MAX_TEXT_BYTES."""
    if path == "-" and sys.stdin.isatty():  # would wait forever for input
        raise ToolError(
            "--text-file - reads stdin, but nothing was piped in; use a heredoc: "
            "vault-write thought --text-file - <<'EOF' ... EOF",
            code=INVALID,
        )
    try:
        if path == "-":
            data = sys.stdin.buffer.read(MAX_TEXT_BYTES + 1)
        else:
            with open(path, "rb") as f:
                data = f.read(MAX_TEXT_BYTES + 1)
    except OSError as err:
        raise ToolError(
            f"--text-file takes a file path or -, not the text itself (cannot read {path}: {err})",
            code=INVALID,
        ) from err
    if len(data) > MAX_TEXT_BYTES:
        raise ToolError(
            f"{path} is larger than {MAX_TEXT_BYTES // 1024} KiB; a note should be much shorter",
            code=INVALID,
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise ToolError(f"{path} is not UTF-8: {err}", code=INVALID) from err


def extract_main() -> None:
    p = _Parser(
        prog="vault-extract",
        description="Extract an article, YouTube video, PDF or text file. Full text is saved to raw_path.",
    )
    p.add_argument("source", help="URL, or a file from the Telegram document cache")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import extract  # heavy (trafilatura, pymupdf, ...); only this command needs it

        return extract.extract(config(), a.source)

    run_cli(run)


def read_main() -> None:
    p = _Parser(prog="vault-read", description="Read a note; returns text and hash.")
    p.add_argument("path", help=PATH_HELP)
    a = p.parse_args()
    run_cli(lambda: vault.read(config(), a.path))


def search_main() -> None:
    p = _Parser(prog="vault-search", description="Find notes containing all terms.")
    p.add_argument("terms", nargs="+", help="words that must all appear in the note's path or text")
    p.add_argument("--limit", type=_positive, default=30, help="most results to return (default 30)")
    a = p.parse_args()
    run_cli(lambda: vault.search(config(), " ".join(a.terms), a.limit))


def write_main() -> None:
    p = _Parser(prog="vault-write", description="The only way to change the vault.")
    sub = p.add_subparsers(dest="op", required=True, metavar="{create,append,replace,add-line,thought}")
    c = sub.add_parser("create", help="new note (fails if it exists)", description="Create a new note.")
    c.add_argument("path", help=PATH_HELP)
    c.add_argument("--text-file", required=True, help="file with the full note, or - for stdin")
    ap = sub.add_parser(
        "append", help="add a bullet under '## Learned'", description="Add a bullet under '## Learned'."
    )
    ap.add_argument("path", help=PATH_HELP)
    ap.add_argument("--bullet", required=True, help="the bullet's text, one line (a leading '- ' is optional)")
    ap.add_argument("--expect", required=True, help=EXPECT_HELP)
    r = sub.add_parser(
        "replace",
        help="rewrite an agent-maintained note",
        description="Rewrite a note whose frontmatter says maintained_by: agent.",
    )
    r.add_argument("path", help=PATH_HELP)
    r.add_argument("--text-file", required=True, help="file with the full new note, or - for stdin")
    r.add_argument("--expect", required=True, help=EXPECT_HELP)
    al = sub.add_parser(
        "add-line",
        help="add one line at the end of an agent-maintained note (e.g. _meta/index.md, _meta/log.md)",
        description="Add one line at the end of a note whose frontmatter says maintained_by: agent. "
        "No --expect needed: it only appends. For the owner's notes use append.",
    )
    al.add_argument("path", help=PATH_HELP)
    al.add_argument(
        "--line", required=True, help="the line's text, flattened to one line; write --line=VALUE if it starts with '-'"
    )
    t = sub.add_parser(
        "thought",
        help="add to today's daily note under '## Quick Captures'",
        description="Add a thought to today's daily note under '## Quick Captures'.",
    )
    t.add_argument("--text-file", required=True, help="file with the thought, or - for stdin")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        cfg = config()
        if a.op == "create":
            return vault.create(cfg, a.path, _text(a.text_file))
        if a.op == "append":
            return vault.append_learned(cfg, a.path, a.bullet, a.expect)
        if a.op == "replace":
            return vault.replace(cfg, a.path, _text(a.text_file), a.expect)
        if a.op == "add-line":
            return vault.add_line(cfg, a.path, a.line)
        return daily.add_thought(cfg, _text(a.text_file))

    run_cli(run)


def attach_main() -> None:
    p = _Parser(
        prog="vault-attach",
        description="Save a source's image (meta.image from vault-extract) into Sources/attachments/. "
        "Prints the ![[...]] embed to put in the source note.",
    )
    p.add_argument("url", help="the image URL from vault-extract's meta.image")
    p.add_argument("--id", required=True, help="the id that vault-extract printed for this source")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import attach

        return attach.attach(config(), a.url, a.id)

    run_cli(run)


def commit_main() -> None:
    p = _Parser(prog="vault-commit", description="Commit this capture's writes.")
    p.add_argument("message", help="one line describing the capture, e.g. 'Capture: <title>'")
    a = p.parse_args()
    run_cli(lambda: history.commit(config(), a.message))


def undo_main() -> None:
    p = _Parser(prog="vault-undo", description="Revert one agent commit.")
    p.add_argument("commit", help="short hash from vault-commit's `commit` field")
    a = p.parse_args()
    run_cli(lambda: history.undo(config(), a.commit))


def init_main() -> None:
    _Parser(prog="vault-init", description="Create the vault's git history and seed _meta/.").parse_args()

    def run() -> dict[str, Any]:
        # Order: init first, so the root "Snapshot" commit is exactly the vault
        # as found (seed_meta's write would init too, but then init would report
        # created: False). The seeded notes do not exist at snapshot time, so
        # write's snapshot_path commits nothing for them (no Devices commit);
        # they are journaled and committed here as one agent commit, so they are
        # tracked right away. Its trailer is `Sb-Agent: seed`, which vault-undo
        # refuses (undoing it would delete _meta/). A rerun seeds nothing and
        # commits nothing. One lock spans all three steps.
        cfg = config()
        with history.locked(cfg):
            out = history.init(cfg)
            seeded = vault.seed_meta(cfg)
            commit = history.commit(cfg, "Seed _meta", mark=history.SEED)["commit"] if seeded else None
        return {**out, "seeded": seeded, "commit": commit}

    run_cli(run)


def transcribe_main() -> None:
    p = _Parser(prog="sb-transcribe", description="Transcribe a voice note with the local service (Hermes' STT command).")
    p.add_argument("audio", help="audio file (any format ffmpeg reads)")
    p.add_argument("--out", required=True, help="where to write the plain-text transcript")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import stt_client

        audio = Path(a.audio)
        if not audio.is_file():
            raise ToolError(f"no such file: {a.audio}", code=INVALID)
        try:
            reply = stt_client.transcribe(config(), audio, None)
        except stt_client.Refused as err:
            # A final verdict goes to the agent as the "transcript", exit 0: on a failing exit
            # Hermes re-transcribes with its own CPU Whisper, unchecked, and drops our reason.
            # A down or broken service still fails (that fallback is fine then).
            Path(a.out).write_text(f"[Voice note not transcribed: {err}]\n", encoding="utf-8")
            return {"engine": None, "device": None, "language": None, "chars": 0, "refused": str(err)}
        text = " ".join(c.text for c in stt_client.cues(reply)).strip()
        if not text:  # an empty --out makes Hermes read our stdout (this JSON) as the transcript
            raise ToolError("empty transcript")
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        return {"engine": reply.get("engine"), "device": reply.get("device"),
                "language": reply.get("language"), "chars": len(text)}

    run_cli(run)


def stt_serve_main() -> None:
    from . import stt_server  # stdin/stdout are the connection; no argparse, no JSON wrapper

    stt_server.main()


def propose_hook_main() -> None:
    """Prints the hook's reply ({} or a block directive), exit 0. Any failure blocks the
    call (a block directive and exit HOOK_BLOCK): an unrecorded skill change must not run."""
    _Parser(prog="sb-propose-hook", description="Hermes pre_tool_call hook: every skill_manage call becomes a proposal.").parse_args()
    try:
        from . import proposals

        try:
            event = json.loads(sys.stdin.read())
        except ValueError:
            raise ToolError("hook payload is not JSON", code=INVALID) from None
        if not isinstance(event, dict):
            raise ToolError("hook payload is not an object", code=INVALID)
        reply = proposals.hook(config(), event, datetime.now(timezone.utc))
    except ToolError as err:
        reason = str(err)
    except Exception as err:
        traceback.print_exc(file=sys.stderr)
        reason = f"internal error: {type(err).__name__}: {err}"
    else:
        emit(reply)
        return
    emit({
        "action": "block",
        "message": f"Proposal hook failed ({reason}); the change was not applied or recorded. "
        "Do not retry; tell the owner.",
    })
    sys.exit(HOOK_BLOCK)


def proposals_main() -> None:
    p = _Parser(prog="sb-proposals", description="Review Hermes' skill proposals.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="pending proposals (default)")
    done = sub.add_parser("done", help="applied (by a commit to the skills)")
    done.add_argument("id", type=_positive)
    done.add_argument("reason", nargs="?")
    rej = sub.add_parser("reject", help="not applied")
    rej.add_argument("id", type=_positive)
    rej.add_argument("reason")
    sub.add_parser("reminder", help="one plain line for the weekly cron, or nothing")
    a = p.parse_args()

    from . import proposals

    if a.cmd == "reminder":  # plain text for the cron: errors go to stderr, not JSON
        try:
            cfg = config()
            proposals.require_owner(cfg)
            line = proposals.reminder(cfg)
        except ToolError as err:
            print(f"sb-proposals: {err}", file=sys.stderr)
            sys.exit(err.code)
        if line:
            print(line)
        return

    def run() -> dict[str, Any]:
        cfg, now = config(), datetime.now(timezone.utc)
        proposals.require_owner(cfg)
        if a.cmd == "done":
            return proposals.decide(cfg, a.id, "done", a.reason, now)
        if a.cmd == "reject":
            return proposals.decide(cfg, a.id, "rejected", a.reason, now)
        return {"pending": proposals.pending(cfg)}

    run_cli(run)
