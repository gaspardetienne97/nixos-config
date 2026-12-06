"""Console entry points. Every command prints one JSON object (common.py).

Usage errors are JSON too (exit 2); only --help prints plain text. config()
is read inside run_cli, so a bad SB_* variable is a JSON error, not a traceback.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, NoReturn

from . import daily, history, vault
from .common import INVALID, ToolError, config, emit, run_cli

# Notes are small; a bigger --text-file is almost surely a raw transcript or
# extraction passed by mistake.
MAX_TEXT_BYTES = 1024 * 1024


class _Parser(argparse.ArgumentParser):
    """An ArgumentParser whose usage errors are one JSON object on stdout (exit 2).

    Subparsers inherit the class (add_subparsers defaults parser_class to it).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if sys.version_info >= (3, 14):
            kwargs.setdefault("color", False)  # no ANSI escapes in the JSON usage
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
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
    try:
        if path == "-":
            data = sys.stdin.buffer.read(MAX_TEXT_BYTES + 1)
        else:
            with open(path, "rb") as f:
                data = f.read(MAX_TEXT_BYTES + 1)
    except OSError as err:
        raise ToolError(f"cannot read {path}: {err}", code=INVALID) from err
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
    p.add_argument("source", help="URL or local file path")
    a = p.parse_args()

    def run() -> dict[str, Any]:
        from . import extract  # heavy (trafilatura, pymupdf, ...); only this command needs it

        return extract.extract(config(), a.source)

    run_cli(run)


def read_main() -> None:
    p = _Parser(prog="vault-read", description="Read a note; returns text and hash.")
    p.add_argument("path", help="vault-relative path, e.g. '30-Resources/AI coding.md'")
    a = p.parse_args()
    run_cli(lambda: vault.read(config(), a.path))


def search_main() -> None:
    p = _Parser(prog="vault-search", description="Find notes containing all terms.")
    p.add_argument("terms", nargs="+")
    p.add_argument("--limit", type=_positive, default=30)
    a = p.parse_args()
    run_cli(lambda: vault.search(config(), " ".join(a.terms), a.limit))


def write_main() -> None:
    p = _Parser(prog="vault-write", description="The only way to change the vault.")
    sub = p.add_subparsers(dest="op", required=True)
    c = sub.add_parser("create", help="new note (fails if it exists)")
    c.add_argument("path")
    c.add_argument("--text-file", required=True, help="file with the full note, or - for stdin")
    ap = sub.add_parser("append", help="add a bullet under '## Learned'")
    ap.add_argument("path")
    ap.add_argument("--bullet", required=True)
    ap.add_argument("--expect", required=True, help="hash from vault-read")
    r = sub.add_parser("replace", help="rewrite an agent-maintained note")
    r.add_argument("path")
    r.add_argument("--text-file", required=True, help="file with the full note, or - for stdin")
    r.add_argument("--expect", required=True, help="hash from vault-read")
    t = sub.add_parser("thought", help="add to today's daily note under '## Quick Captures'")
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
        return daily.add_thought(cfg, _text(a.text_file))

    run_cli(run)


def commit_main() -> None:
    p = _Parser(prog="vault-commit", description="Commit this capture's writes.")
    p.add_argument("message")
    a = p.parse_args()
    run_cli(lambda: history.commit(config(), a.message))


def undo_main() -> None:
    p = _Parser(prog="vault-undo", description="Revert one agent commit.")
    p.add_argument("commit")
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
        # tracked right away and undoable like any capture. A rerun seeds
        # nothing and commits nothing. One lock spans all three steps.
        cfg = config()
        with history.locked(cfg):
            out = history.init(cfg)
            seeded = vault.seed_meta(cfg)
            commit = history.commit(cfg, "Seed _meta")["commit"] if seeded else None
        return {**out, "seeded": seeded, "commit": commit}

    run_cli(run)
