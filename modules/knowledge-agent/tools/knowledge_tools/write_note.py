"""write-note RECORD.json|- -> {id, path, file, title}.

Validates a complete capture record against the note contract and writes it
to 00-Inbox. Invalid input exits 2 with {"error", "problems": [...]}.
"""

from __future__ import annotations

import argparse
import json
import sys

from .common import ToolError, config, run_cli
from .note import write_note


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", help="path to the record JSON, or - for stdin")
    args = parser.parse_args()

    def run():
        try:
            raw = sys.stdin.read() if args.record == "-" else open(args.record).read()
            record = json.loads(raw)
        except (OSError, ValueError) as err:
            raise ToolError(f"cannot read record: {err}", code=2) from err
        try:
            return write_note(record, config().inbox)
        except ValueError as err:
            raise ToolError("record does not match the note contract", code=2, problems=err.args[0]) from err

    run_cli(run)
