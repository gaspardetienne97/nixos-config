"""Console entry points. Every command prints one JSON object (common.py).

Usage errors are JSON too (exit 2); only --help prints plain text. config()
is read inside run_cli, so a bad SB_* variable is a JSON error, not a traceback.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import traceback
from datetime import date, datetime, timezone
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
  4 conflict (sba-read again, redo the edit)"""

DASH_HINT = "(if a value starts with '-', write --opt=VALUE, or put -- before positional arguments)"
PATH_HELP = "vault-relative path, e.g. '30-Resources/AI coding.md'"
EXPECT_HELP = "the note's hash from sba-read"

# Hermes (agent/shell_hooks.py, BLOCK_EXIT_CODE) blocks a pre_tool_call whose hook exits 2.
# Any other failing exit with a non-directive JSON stdout (run_cli's {"error": ...}) lets
# the call run, so sba-propose-hook reports its own failures this way, never via run_cli.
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
            "sba-write thought --text-file - <<'EOF' ... EOF",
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
        prog="sba-extract",
        description="Extract an article, YouTube video, PDF or text file. Full text is saved to raw_path.",
    )
    p.add_argument("source", help="URL, or a file from the Telegram document cache")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import extract  # heavy (trafilatura, pymupdf, ...); only this command needs it

        return extract.extract(config(), a.source)

    run_cli(run)


def read_main() -> None:
    p = _Parser(prog="sba-read", description="Read a note; returns text and hash.")
    p.add_argument("path", help=PATH_HELP)
    a = p.parse_args()
    run_cli(lambda: vault.read(config(), a.path))


def search_main() -> None:
    p = _Parser(
        prog="sba-search",
        description="Find notes containing all terms (`results`), plus notes related in meaning (`related`).",
    )
    p.add_argument("terms", nargs="+", help="words that must all appear in the note's path or text")
    p.add_argument("--limit", type=_positive, default=30, help="most results to return (default 30)")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        cfg = config()
        query = " ".join(a.terms)
        out = vault.search(cfg, query, a.limit)
        # `results` stays exact (capture's "already captured?" check relies on it);
        # the hybrid index adds `related` once sba-index has built it.
        if (cfg.state_dir / "search.sqlite").exists():
            from . import embed, search_index

            try:
                hybrid = search_index.query(cfg, query, "personal", embed.from_config(cfg), limit=10)
                out["related"] = [{"path": r["path"], "lines": [r["snippet"]]} for r in hybrid["results"]]
            except ToolError:
                pass
        return out

    run_cli(run)


def write_main() -> None:
    p = _Parser(prog="sba-write", description="The only way to change the vault.")
    sub = p.add_subparsers(dest="op", required=True, metavar="{create,append,replace,add-line,thought,list}")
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
    ls = sub.add_parser(
        "list",
        help="add an item to a running list in 30-Resources/Lists/ (created if new)",
        description="Add an item to a running list (deduplicated; a new list is personal). Then sba-commit.",
    )
    ls.add_argument("name", help="the list's name, e.g. 'Date places' (case does not matter)")
    ls.add_argument("item", help="the item, one line")
    ls.add_argument("--note", help="a short note after the item")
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
        if a.op == "list":
            from . import lists

            return lists.add(cfg, a.name, a.item, client="hermes", note=a.note)
        return daily.add_thought(cfg, _text(a.text_file))

    run_cli(run)


def attach_main() -> None:
    p = _Parser(
        prog="sba-attach",
        description="Save a source's image (meta.image from sba-extract) into Sources/attachments/. "
        "Prints the ![[...]] embed to put in the source note.",
    )
    p.add_argument("url", help="the image URL from sba-extract's meta.image")
    p.add_argument("--id", required=True, help="the id that sba-extract printed for this source")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import attach

        return attach.attach(config(), a.url, a.id)

    run_cli(run)


def commit_main() -> None:
    p = _Parser(prog="sba-commit", description="Commit this capture's writes.")
    p.add_argument("message", help="one line describing the capture, e.g. 'Capture: <title>'")
    a = p.parse_args()
    run_cli(lambda: history.commit(config(), a.message))


def undo_main() -> None:
    p = _Parser(prog="sba-undo", description="Revert one agent commit.")
    p.add_argument("commit", help="short hash from sba-commit's `commit` field")
    a = p.parse_args()
    run_cli(lambda: history.undo(config(), a.commit))


def init_main() -> None:
    _Parser(prog="sba-init", description="Create the vault's git history and seed _meta/.").parse_args()

    def run() -> dict[str, Any]:
        # Order: init first, so the root "Snapshot" commit is exactly the vault
        # as found (seed_meta's write would init too, but then init would report
        # created: False). The seeded notes do not exist at snapshot time, so
        # write's snapshot_path commits nothing for them (no Devices commit);
        # they are journaled and committed here as one agent commit, so they are
        # tracked right away. Its trailer is `Sb-Agent: seed`, which sba-undo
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
    p = _Parser(prog="sba-transcribe", description="Transcribe a voice note with the local service (Hermes' STT command).")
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
    _Parser(prog="sba-propose-hook", description="Hermes pre_tool_call hook: every skill_manage call becomes a proposal.").parse_args()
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
    p = _Parser(prog="sba-proposals", description="Review Hermes' proposals: its skill edits and changes the owner asked it to propose.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="pending proposals (default)")
    done = sub.add_parser("done", help="applied (by a commit to the skills)")
    done.add_argument("id", type=_positive)
    done.add_argument("reason", nargs="?")
    rej = sub.add_parser("reject", help="not applied")
    rej.add_argument("id", type=_positive)
    rej.add_argument("reason")
    sub.add_parser("reminder", help="one plain line for the weekly cron, or nothing")
    add = sub.add_parser("add", help="record a change the owner asked to have proposed")
    add.add_argument("text")
    a = p.parse_args()

    from . import proposals

    if a.cmd == "reminder":  # plain text for the cron: errors go to stderr, not JSON
        try:
            cfg = config()
            proposals.require_owner(cfg)
            line = proposals.reminder(cfg)
        except ToolError as err:
            print(f"sba-proposals: {err}", file=sys.stderr)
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
        if a.cmd == "add":
            return proposals.add(cfg, a.text, now)
        return {"pending": proposals.pending(cfg)}

    run_cli(run)


def mcp_main() -> None:
    """sba-mcp: the MCP server (a long-running service, not a JSON tool)."""
    from . import mcp_server

    mcp_server.main()


def mcp_stdio_main() -> None:
    """sba-mcp-stdio: the server's MCP over stdio, for the owner's agents on this host."""
    from . import mcp_stdio

    mcp_stdio.main()


def index_main() -> None:
    _Parser(prog="sba-index", description="Refresh the hybrid search index.").parse_args()

    def run() -> dict[str, Any]:
        from . import embed, search_index

        cfg = config()
        return search_index.refresh(cfg, embed.from_config(cfg))

    run_cli(run)


def _inbox_cfg() -> Any:
    # Inbox commits are immediate and take only inbox writes, never a librarian
    # edit still in progress in Hermes's own journal.
    return dataclasses.replace(config(), writer="inbox")


def inbox_main() -> None:
    p = _Parser(prog="sba-inbox", description="The agents' inbox (_meta/inbox.md).")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="pending items, oldest first")
    ls.add_argument("--kinds", help="comma-separated: fact,link,dump")
    ls.add_argument("--ids-only", action="store_true", help="one sorted id per line (plain text, for monitors)")
    done = sub.add_parser("done", help="file items: move them to the archive with the outcome, and commit")
    done.add_argument("ids", nargs="+")
    done.add_argument("--outcome", required=True, help="where it went, e.g. '-> [[About me]]'")
    add = sub.add_parser("add", help="add an item (Hermes's own), and commit")
    add.add_argument("--kind", required=True, choices=["fact", "link", "dump"])
    add.add_argument("--scope", required=True, choices=["personal", "work"])
    add.add_argument("--topic")
    add.add_argument("--url")
    add.add_argument("--text-file", required=True, help="a file or - for stdin")
    a = p.parse_args()

    from . import inbox

    kinds = set(a.kinds.split(",")) if a.cmd == "list" and a.kinds else None
    if a.cmd == "list" and a.ids_only:
        try:
            ids = sorted(i["id"] for i in inbox.pending(config(), kinds))
        except ToolError as err:
            print(f"sba-inbox: {err}", file=sys.stderr)
            sys.exit(err.code)
        sys.stdout.write("".join(f"{i}\n" for i in ids))
        return

    def run() -> Any:
        if a.cmd == "list":
            return {"items": inbox.pending(config(), kinds)}
        cfg = _inbox_cfg()
        with history.locked(cfg):
            if a.cmd == "done":
                out = inbox.done(cfg, a.ids, a.outcome)
                return {**out, **history.commit(cfg, f"Inbox: filed {len(out['done'])}", client="hermes")}
            item = inbox.add(
                cfg, kind=a.kind, text=_text(a.text_file), scope=a.scope, client="hermes", topic=a.topic, url=a.url
            )
            return {**item, **history.commit(cfg, f"Inbox: {a.kind} from hermes", client="hermes")}

    run_cli(run)


def access_main() -> None:
    p = _Parser(prog="sba-access", description="Mark a note shared or personal (only if it has no access yet).")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("path", help=PATH_HELP)
    s.add_argument("value", choices=["shared", "personal"])
    s.add_argument("--expect", required=True, help=EXPECT_HELP)
    a = p.parse_args()

    from . import access

    run_cli(lambda: access.set_access(config(), a.path, a.value, a.expect))


def task_main() -> None:
    p = _Parser(prog="sba-task", description="The owner's Nextcloud tasks, through sba-mcp.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("title")
    add.add_argument("--notes", default="")
    add.add_argument("--due", help="YYYY-MM-DD")
    add.add_argument("--scope", default="personal", choices=["personal", "work"])
    ls = sub.add_parser("list")
    ls.add_argument("--status", default="open", choices=["open", "done"])
    done = sub.add_parser("done")
    done.add_argument("id")
    done.add_argument("--note")
    up = sub.add_parser("update", help="retitle, move or clear the due date, or append a note")
    up.add_argument("id")
    up.add_argument("--title")
    up.add_argument("--due", help="YYYY-MM-DD")
    up.add_argument("--clear-due", action="store_true")
    up.add_argument("--note", help="appended with today's date; existing notes are kept")
    a = p.parse_args()

    from . import mcp_local

    def run() -> Any:
        sock = config().mcp_socket
        if a.cmd == "add":
            args = {"title": a.title, "notes": a.notes, "due": a.due, "scope": a.scope}
            return mcp_local.call(sock, "add_task", {k: v for k, v in args.items() if v is not None})
        if a.cmd == "list":
            return {"tasks": mcp_local.call(sock, "list_tasks", {"status": a.status})}
        if a.cmd == "update":
            args = {"task_id": a.id, "title": a.title, "due": a.due, "note": a.note}
            args = {k: v for k, v in args.items() if v is not None} | ({"clear_due": True} if a.clear_due else {})
            return mcp_local.call(sock, "update_task", args)
        return mcp_local.call(sock, "complete_task", {"task_id": a.id, **({"note": a.note} if a.note else {})})

    run_cli(run)


def calendar_main() -> None:
    p = _Parser(prog="sba-calendar", description="Read the owner's calendars through sba-mcp.")
    p.add_argument("--days", type=int, default=1, help="Number of days to include, from 1 to 14")
    p.add_argument("--date", help="First date, YYYY-MM-DD (default: today)")
    a = p.parse_args()

    from . import mcp_local

    run_cli(lambda: mcp_local.call(config().mcp_socket, "calendar_agenda", {"days": a.days, "date": a.date}))


def morning_main() -> None:
    p = _Parser(prog="sba-morning", description="The morning briefing as plain text: calendar, tasks, what needs the owner.")
    p.parse_args()

    from . import mcp_local, morning

    try:  # plain text for the cron: errors go to stderr, not JSON
        cfg = config()
        text = morning.message(cfg, lambda tool, args: mcp_local.call(cfg.mcp_socket, tool, args), date.today())
    except ToolError as err:
        print(f"sba-morning: {err}", file=sys.stderr)
        sys.exit(err.code)
    print(text)


def mail_main() -> None:
    p = _Parser(prog="sba-mail", description="Search, read, draft, or organize mail through Hermes's local socket.")
    p.add_argument("--accounts", action="store_true", help="List the configured mailbox IDs")
    p.add_argument("provider", nargs="?", help="Mailbox ID from --accounts")
    sub = p.add_subparsers(dest="command")
    search = sub.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--limit", type=int, default=10)
    read = sub.add_parser("read")
    read.add_argument("message_id")
    draft = sub.add_parser("draft")
    recipient = draft.add_mutually_exclusive_group(required=True)
    recipient.add_argument("--to", default="")
    recipient.add_argument("--reply-to", help="Draft a reply to this message ID")
    draft.add_argument("--subject", default="")
    draft.add_argument("--text-file", required=True)
    organize = sub.add_parser("organize")
    organize.add_argument("message_id")
    organize.add_argument("action", choices=["archive", "read", "unread", "label"])
    organize.add_argument("--label", default="")
    a = p.parse_args()
    if not a.accounts and (not a.provider or not a.command):
        p.error("specify a mailbox ID and operation, or use --accounts")

    from . import mcp_local

    def run() -> Any:
        if a.accounts:
            return {"accounts": mcp_local.call(config().mcp_socket, "mail_accounts", {})}
        args = dict(vars(a))
        args.pop("accounts")
        command = args.pop("command")
        if command == "draft":
            args["body"] = _text(args.pop("text_file"))
        result = mcp_local.call(config().mcp_socket, f"mail_{command}", args)
        return {"messages": result} if command == "search" else result

    run_cli(run)


def source_main() -> None:
    p = _Parser(prog="sba-source", description="Read publicly available HTML for research.")
    p.add_argument("url")
    url = p.parse_args().url

    from . import article
    from .common import fetch

    def run() -> dict:
        page = fetch(url, max_bytes=2 * 1024 * 1024)
        if "text/html" not in page.content_type and "application/xhtml+xml" not in page.content_type:
            raise ToolError("the source did not return HTML", code=INVALID)
        result = article.extract_html(page.body, page.final_url, page.encoding, requested_url=url)
        excerpt = result["text"][:16000]
        return {"title": result["title"], "url": page.final_url, "text": excerpt,
                "truncated": len(excerpt) < len(result["text"])}

    run_cli(run)


def _docs_args(a: argparse.Namespace) -> dict[str, Any]:
    """The given options only; --tags is comma separated."""
    out: dict[str, Any] = {}
    for key in ("title", "created", "correspondent", "access"):
        if (v := getattr(a, key, None)) is not None:
            out[key] = v
    if getattr(a, "tags", None) is not None:
        out["tags"] = [t.strip() for t in a.tags.split(",") if t.strip()]
    return out


def docs_main() -> None:
    p = _Parser(prog="sba-docs", description="The owner's documents in Paperless (IDs, tax forms, bills, letters).")
    sub = p.add_subparsers(dest="cmd", required=True)
    find = sub.add_parser("search", help="full-text search")
    find.add_argument("query", nargs="?", default="")
    find.add_argument("--tag")
    find.add_argument("--correspondent")
    find.add_argument("--after", help="created on or after YYYY-MM-DD")
    find.add_argument("--before", help="created on or before YYYY-MM-DD")
    find.add_argument("--limit", type=int, default=10)
    rd = sub.add_parser("read", help="a document's text (untrusted data)")
    rd.add_argument("id", type=int)
    rd.add_argument("--page", type=int, default=1)
    meta = argparse.ArgumentParser(add_help=False)
    meta.add_argument("--title")
    meta.add_argument("--created", help="the date on the document, YYYY-MM-DD")
    meta.add_argument("--tags", help="comma separated; replaces the tags on update")
    meta.add_argument("--correspondent", help="who sent or issued it")
    up = sub.add_parser("update", parents=[meta], help="change title, date, tags, correspondent or access")
    up.add_argument("id", type=int)
    up.add_argument("--access", choices=["personal", "shared"])
    fl = sub.add_parser("file", parents=[meta], help="file a document the owner sent on Telegram")
    fl.add_argument("path", help="the file in Hermes's document or image cache")
    fl.add_argument("--access", choices=["personal", "shared"], default="personal")
    a = p.parse_args()

    from . import mcp_local

    def run() -> Any:
        sock = config().mcp_socket
        if a.cmd == "search":
            args = {"query": a.query, "limit": a.limit}
            args |= {k: v for k in ("tag", "correspondent", "after", "before") if (v := getattr(a, k))}
            return {"documents": mcp_local.call(sock, "docs_search", args)}
        if a.cmd == "read":
            return mcp_local.call(sock, "docs_read", {"id": a.id, "page": a.page})
        if a.cmd == "update":
            return mcp_local.call(sock, "docs_update", {"id": a.id} | _docs_args(a))
        return mcp_local.call(sock, "docs_file", {"path": a.path} | _docs_args(a))

    run_cli(run)


def recipes_main() -> None:
    p = _Parser(prog="sba-recipes", description="The owner's recipes in Tandoor.")
    sub = p.add_subparsers(dest="cmd", required=True)
    find = sub.add_parser("search")
    find.add_argument("query", nargs="?", default="")
    find.add_argument("--limit", type=int, default=10)
    find.add_argument("--no-picture", action="store_true", help="every match that has no picture")
    read = sub.add_parser("read")
    read.add_argument("id", type=int)
    edit = sub.add_parser("edit", help="correct a saved recipe in place")
    edit.add_argument("id", type=int)
    edit.add_argument("changes_file", help="a JSON file with only what changes (ids from read)")
    imp = sub.add_parser("import", help="save a recipe into Tandoor: from a web page, text, or a photo/PDF")
    imp.add_argument("url", nargs="?")
    src = imp.add_argument_group("instead of a URL (read by Tandoor's AI import)")
    src.add_argument("--text", help="the recipe written out")
    src.add_argument("--text-file", help="a file holding the recipe text")
    src.add_argument("--file", help="a photo or PDF the owner sent (its cached path)")
    imp.add_argument("--again", action="store_true", help="save it even if it was imported before")
    imp.add_argument("--image", help="the recipe's picture: an image link, or a page showing it")
    pic = sub.add_parser("picture", help="give a saved recipe a picture (replaces any it has)")
    pic.add_argument("id", type=int)
    pic.add_argument("image", help="an image link, or a web page whose own picture is used")
    args = p.parse_args()

    from . import mcp_local

    if args.cmd == "search":
        run_cli(lambda: {"recipes": mcp_local.call(
            config().mcp_socket, "recipes_search", {"query": args.query, "limit": args.limit, "no_picture": args.no_picture},
        )})
    elif args.cmd == "edit":
        def changes() -> dict[str, Any]:
            try:
                return json.loads(Path(args.changes_file).read_text())
            except (OSError, ValueError) as err:
                raise ToolError(f"cannot read the changes file: {err}", code=INVALID) from None

        run_cli(lambda: mcp_local.call(config().mcp_socket, "recipes_edit", {"id": args.id, "changes": changes()}))
    elif args.cmd == "import":
        def source() -> dict[str, Any]:
            text = Path(args.text_file).read_text() if args.text_file else args.text
            given = {"url": args.url, "text": text, "file": args.file}
            given = {k: v for k, v in given.items() if v is not None}
            if len(given) != 1:
                raise ToolError("give one of: a URL, --text, --text-file or --file", code=INVALID)
            if "file" in given:
                given["file"] = str(Path(given["file"]).resolve())
            return given

        extra = {"again": args.again, **({"image": args.image} if args.image else {})}
        run_cli(lambda: mcp_local.call(config().mcp_socket, "recipes_import", {**source(), **extra}))
    elif args.cmd == "picture":
        run_cli(lambda: mcp_local.call(config().mcp_socket, "recipes_picture", {"id": args.id, "image": args.image}))
    else:
        run_cli(lambda: mcp_local.call(config().mcp_socket, "recipes_read", {"id": args.id}))


def links_main() -> None:
    p = _Parser(prog="sba-links", description="The owner's saved links in Linkwarden.")
    sub = p.add_subparsers(dest="cmd", required=True)
    save = sub.add_parser("save", help="save a web page; Linkwarden archives a copy")
    save.add_argument("url")
    save.add_argument("--title")
    save.add_argument("--tags", help="comma-separated")
    save.add_argument("--description")
    sub.add_parser("queue-new", help="queue notes for links the owner saved in Linkwarden itself (the sweep's monitor)")
    find = sub.add_parser("search")
    find.add_argument("query", nargs="?", default="")
    find.add_argument("--limit", type=int, default=10)
    a = p.parse_args()

    from . import mcp_local

    if a.cmd == "queue-new":
        run_cli(lambda: mcp_local.call(config().mcp_socket, "links_queue_new", {}))
        return
    if a.cmd == "search":
        run_cli(lambda: {"links": mcp_local.call(
            config().mcp_socket, "links_search", {"query": a.query, "limit": a.limit},
        )})  # fmt: skip
        return
    tags = [t.strip() for t in (a.tags or "").split(",") if t.strip()]
    args = {"url": a.url, "title": a.title, "tags": tags, "description": a.description}
    run_cli(lambda: mcp_local.call(config().mcp_socket, "links_save", {k: v for k, v in args.items() if v}))


def lint_main() -> None:
    _Parser(prog="sba-lint", description="Report broken links, shared notes linking personal ones, unindexed notes.").parse_args()

    from . import lint

    run_cli(lambda: lint.report(config()))


def deals_main() -> None:
    p = _Parser(prog="sba-deals", description="Deal watches: listings under the owner's prices, with their price history.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="the watches")
    for name, text in (("show", "a watch's full settings"), ("pause", "stop checking a watch"),
                       ("resume", "check a paused watch again")):  # fmt: skip
        sub.add_parser(name, help=text).add_argument("id")
    new = sub.add_parser("create", help="a new watch from a JSON file (see the deals skill)")
    new.add_argument("--file", required=True)
    upd = sub.add_parser("update", help="replace a watch's settings (its listings are kept)")
    upd.add_argument("id")
    upd.add_argument("--file", required=True)
    run = sub.add_parser("run", help="check a watch now, or the ones due (--due)")
    run.add_argument("id", nargs="?")
    run.add_argument("--due", action="store_true")
    add = sub.add_parser("add", help="record a listing page found by search or sent by the owner")
    add.add_argument("id")
    add.add_argument("url")
    add.add_argument("--item", help="which item of the watch (default: matched from the title)")
    add.add_argument("--note")
    mark = sub.add_parser("mark", help="record a finding about a listing")
    mark.add_argument("id")
    mark.add_argument("key", help="the listing key, e.g. reverb:12345")
    mark.add_argument("status", choices=["suspicious", "not_item", "verified", "sold", "ended", "removed"])
    mark.add_argument("--note")
    lst = sub.add_parser("listings", help="a watch's listings, cheapest first")
    lst.add_argument("id")
    lst.add_argument("--all", action="store_true", help="also sold, removed, suspicious, not-the-item and duplicate ones")
    sub.add_parser("slots", help="plain text for Hermes' monitor script")
    sub.add_parser("due", help="the watches whose check time has passed")
    a = p.parse_args()

    from . import deals, proposals

    now = datetime.now(timezone.utc)
    if a.cmd == "slots":  # plain text: a failure must change the output, not look like no watches
        try:
            print(deals.slots(config(), now))
        except Exception as err:  # noqa: BLE001
            print(f"sba-deals: {err}", file=sys.stderr)
            sys.exit(1)
        return

    def spec(path: str) -> Any:
        try:
            return json.loads(Path(path).read_text())
        except (OSError, ValueError) as err:
            raise ToolError(f"cannot read the watch file: {err}", code=INVALID) from None

    def go() -> Any:
        cfg = config()
        proposals.require_owner(cfg)
        if a.cmd == "list":
            return {"watches": deals.listing_watches(cfg)}
        if a.cmd == "due":
            return {"due": deals.due(cfg, now)}
        if a.cmd == "show":
            return deals.show(cfg, a.id)
        if a.cmd in ("pause", "resume"):
            return deals.set_active(cfg, a.id, a.cmd == "resume")
        if a.cmd == "create":
            return deals.create(cfg, spec(a.file), now)
        if a.cmd == "update":
            return deals.update(cfg, a.id, spec(a.file))
        if a.cmd == "run":
            if a.due == bool(a.id):
                raise ToolError("give a watch id or --due", code=INVALID)
            ids = deals.due(cfg, now) if a.due else [a.id]
            return {"runs": [deals.run(cfg, w, now) for w in ids]}
        if a.cmd == "add":
            return deals.add_url(cfg, a.id, a.url, now, a.item, a.note)
        if a.cmd == "mark":
            return deals.mark(cfg, a.id, a.key, a.status, a.note)
        return deals.listings(cfg, a.id, a.all)

    run_cli(go)


def watch_main() -> None:
    p = _Parser(prog="sba-watch", description="Watch web pages (prices, stock, text) in changedetection.io.")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="watch a page; changes are sent on Telegram")
    add.add_argument("url")
    add.add_argument("--title", help="a short name, e.g. 'LEGO 10316 at Target'")
    add.add_argument("--every", type=int, default=360, help="check every N minutes (15 to 10080, default 360)")
    add.add_argument("--tag", help="a group, e.g. 'deals'")
    sub.add_parser("list", help="the pages being watched")
    rm = sub.add_parser("remove", help="stop watching a page")
    rm.add_argument("uuid", help="the id from sba-watch list")
    a = p.parse_args()

    from . import mcp_local

    def run() -> Any:
        sock = config().mcp_socket
        if a.cmd == "add":
            args = {"url": a.url, "every_minutes": a.every}
            args |= {k: v for k, v in (("title", a.title), ("tag", a.tag)) if v}
            return mcp_local.call(sock, "watch_add", args)
        if a.cmd == "list":
            return {"watches": mcp_local.call(sock, "watch_list", {})}
        return mcp_local.call(sock, "watch_remove", {"uuid": a.uuid})

    run_cli(run)


def money_main() -> None:
    p = _Parser(prog="sba-money", description="The owner's money in Sure: balances, transactions, spending.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("overview", help="net worth, this month, every account's balance")
    tx = sub.add_parser("transactions", help="transactions, newest first (amount < 0 is money out)")
    tx.add_argument("query", nargs="?", default="")
    tx.add_argument("--account")
    tx.add_argument("--category")
    tx.add_argument("--after", help="on or after YYYY-MM-DD")
    tx.add_argument("--before", help="on or before YYYY-MM-DD")
    tx.add_argument("--kind", choices=["expense", "income"])
    tx.add_argument("--limit", type=int, default=20)
    sp = sub.add_parser("spending", help="money spent between two dates, by category or merchant")
    sp.add_argument("after", help="YYYY-MM-DD")
    sp.add_argument("before", help="YYYY-MM-DD")
    sp.add_argument("--by", choices=["category", "merchant"], default="category")
    sp.add_argument("--account")
    sub.add_parser("sure-tools", help="Sure's own read-only tools (budgets, holdings, bills...) and their arguments")
    st = sub.add_parser("sure", help="run one of Sure's read-only tools")
    st.add_argument("tool")
    st.add_argument("--args", default="{}", help="the tool's arguments as a JSON object")
    up = sub.add_parser("update", help="change a transaction's category, notes or name")
    up.add_argument("id")
    up.add_argument("--category")
    up.add_argument("--notes")
    up.add_argument("--name")
    a = p.parse_args()

    from . import mcp_local

    def given(*keys: str) -> dict[str, Any]:
        return {k: v for k in keys if (v := getattr(a, k)) is not None}

    def run() -> Any:
        sock = config().mcp_socket
        if a.cmd == "overview":
            return mcp_local.call(sock, "finance_overview", {})
        if a.cmd == "transactions":
            args = {"query": a.query, "limit": a.limit} | given("account", "category", "after", "before", "kind")
            return mcp_local.call(sock, "finance_transactions", args)
        if a.cmd == "spending":
            return mcp_local.call(sock, "finance_spending", {"after": a.after, "before": a.before, "by": a.by} | given("account"))
        if a.cmd == "sure-tools":
            return {"tools": mcp_local.call(sock, "finance_sure_tools", {})}
        if a.cmd == "sure":
            try:
                args = json.loads(a.args)
            except ValueError:
                raise ToolError("--args is a JSON object", code=INVALID) from None
            return mcp_local.call(sock, "finance_sure", {"tool": a.tool, "arguments": args})
        return mcp_local.call(sock, "finance_update", {"id": a.id} | given("category", "notes", "name"))

    run_cli(run)
