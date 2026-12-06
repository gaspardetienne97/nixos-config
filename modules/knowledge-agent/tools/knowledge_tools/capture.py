"""The two steps of a capture, as used by the Hermes `capture` skill.

capture-prepare SOURCE | --note-file PATH | --email MESSAGE_ID
    --email turns a message fetched by mail-digest-fetch into a type-email
    capture (actionable mail only; see the mail-digest skill).
    For a link: ask OB1 whether its canonical URL was captured before; if so,
    stop and report the existing note. Otherwise detect the type, extract,
    and store everything under $KA_CAPTURE_DIR/<capture_id>/. Prints what the
    agent needs to write the summary.

capture-finish CAPTURE_ID
    Validate the agent's summary.json (exit 2 with problems -> repair once),
    classify and tag it on local Ollama, write the note, then (best effort)
    register the source and a thought in OB1 and propose the first task in
    agent-inbox, linking it from the note's task_uid/task_url.

Every stage is timed into OB1 `runs`. OB1 being down never loses a note: the
note is written first and OB1 failures come back as `warnings`.
"""

from __future__ import annotations

import argparse
import json
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from . import frontmatter, ob1client
from .classify import classify
from .common import ToolError, config, content_type, run_cli
from .extract_article import extract_article
from .extract_pdf import extract_pdf
from .extract_video import extract_video
from .note import SUMMARY_SCHEMA, problems, write_note
from .ob1client import OB1Error

VIDEO_HOSTS = (
    "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
    "twitch.tv", "ted.com", "tiktok.com",
)  # fmt: skip


def is_url(source: str) -> bool:
    return source.startswith(("http://", "https://"))


def detect_type(source: str) -> str:
    """article | video | pdf for a URL or local path (notes are explicit)."""
    if not is_url(source):
        if Path(source).suffix.lower() == ".pdf":
            return "pdf"
        raise ToolError(f"unsupported local file: {source} (only PDFs)")
    parsed = urlparse(source)
    host = (parsed.hostname or "").removeprefix("www.").removeprefix("m.")
    if any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return "video"
    if parsed.path.lower().endswith(".pdf") or "pdf" in content_type(source):
        return "pdf"
    return "article"


def _extract(source: str, kind: str) -> dict[str, Any]:
    if kind == "video":
        return extract_video(source)
    if kind == "pdf":
        return extract_pdf(source)
    try:
        return extract_article(source)
    except ToolError as err:
        if err.extra.get("kind") == "pdf":
            return extract_pdf(source)
        raise


def _note(path: Path) -> dict[str, Any]:
    text = path.read_text(errors="replace").strip()
    if not text:
        raise ToolError("note is empty")
    first = text.splitlines()[0]
    return {
        "title": first[:120],
        "text": text,
        "meta": {"type": "note", "source_url": "", "extractor": "none", "chars": len(text)},
    }


def obsidian_url(vault_name: str, relative_path: str) -> str:
    return f"obsidian://open?vault={quote(vault_name, safe='')}&file={quote(relative_path.removesuffix('.md'), safe='')}"


def _email(message_id: str) -> tuple[dict[str, Any], str]:
    """A message fetched by mail-digest-fetch, as an extraction (untrusted text)."""
    if "/" in message_id:
        raise ToolError("bad message id", code=2)
    try:
        msg = json.loads((config().capture_dir.parent / "mail" / f"{message_id}.json").read_text())
    except OSError as err:
        raise ToolError(f"unknown message {message_id}; run mail-digest-fetch first") from err
    text = f"From: {msg['from']}\nTo: {msg['to']}\nDate: {msg['date']}\nSubject: {msg['subject']}\n\n{msg['body']}"
    return {
        "title": msg["subject"][:120],
        "text": text,
        "meta": {"type": "email", "source_url": msg["link"], "extractor": "gmail", "chars": len(text)},
    }, msg["link"]


def prepare(source: str | None, note_file: Path | None, email_id: str | None = None) -> dict[str, Any]:
    cfg = config()
    capture_id = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
    warnings: list[str] = []

    if source and is_url(source):
        try:
            seen = ob1client.lookup(source, record=True)
            if seen["known"]:
                src = seen["source"]
                return {
                    "duplicate": True,
                    "canonical_url": seen["canonical_url"],
                    "title": src.get("title"),
                    "note_path": src.get("note_path"),
                    "first_seen": src.get("first_seen"),
                    "capture_count": src.get("capture_count"),
                }
        except OB1Error as err:
            warnings.append(f"duplicate check skipped: {err}")

    with ob1client.stage(capture_id, "extract"):
        if email_id is not None:
            extraction, source = _email(email_id)
        elif note_file is not None:
            extraction = _note(note_file)
        elif source:
            extraction = _extract(source, detect_type(source))
        else:
            raise ToolError("give a URL/path or --note-file", code=2)

    kind = extraction["meta"]["type"]
    cdir = cfg.capture_dir / capture_id
    cdir.mkdir(parents=True)
    (cdir / "extraction.json").write_text(json.dumps(extraction, ensure_ascii=False, indent=1))
    (cdir / "capture.json").write_text(json.dumps({"source": source if source and is_url(source) else None}))
    (cdir / "text.md").write_text(extraction["text"])
    return {
        "capture_id": capture_id,
        "type": kind,
        "title": extraction["title"],
        "source_url": extraction["meta"].get("source_url", ""),
        "text_file": str(cdir / "text.md"),
        "chars": len(extraction["text"]),
        "summary_file": str(cdir / "summary.json"),
        **({"warnings": warnings} if warnings else {}),
    }


def _task_description(task: dict[str, str], others: list[dict[str, str]], note_link: str, source_url: str) -> str:
    parts = [f"Why: {task['reason']}", f"Note: {note_link}"]
    if source_url:
        parts.append(f"Source: {source_url}")
    if others:
        parts.append("Other ideas:\n" + "\n".join(f"- {t['title']}" for t in others))
    return "\n\n".join(parts)


def finish(capture_id: str) -> dict[str, Any]:
    cfg = config()
    cdir = cfg.capture_dir / capture_id
    if "/" in capture_id or not cdir.is_dir():
        raise ToolError(f"unknown capture: {capture_id}")
    try:
        summary = json.loads((cdir / "summary.json").read_text())
    except OSError as err:
        raise ToolError(f"write {cdir / 'summary.json'} first", code=2) from err
    except ValueError as err:
        raise ToolError("summary.json is not valid JSON", code=2, problems=[str(err)]) from err
    found = problems(summary, SUMMARY_SCHEMA)
    if found:
        raise ToolError("summary.json does not match the schema", code=2, problems=found)

    extraction = json.loads((cdir / "extraction.json").read_text())
    try:
        raw_source = json.loads((cdir / "capture.json").read_text()).get("source")
    except (OSError, ValueError):
        raw_source = None
    kind = extraction["meta"]["type"]
    source_url = extraction["meta"].get("source_url", "")

    with ob1client.stage(capture_id, "classify", model=cfg.classify_model):
        classification = classify(kind, summary["title"], summary["summary"], summary["key_points"])
    (cdir / "classification.json").write_text(json.dumps(classification, indent=1))

    record = {
        **summary,
        "type": kind,
        "source_url": source_url,
        "category": classification["category"],
        "tags": classification["tags"],
    }
    try:
        with ob1client.stage(capture_id, "write"):
            result = write_note(record, cfg.inbox)
    except ValueError as err:
        raise ToolError("record does not match the note contract", code=2, problems=err.args[0]) from err
    note_path = Path(result["path"])
    relative = str(note_path.relative_to(cfg.vault_dir))
    (cdir / "note.json").write_text(json.dumps(result, indent=1))

    warnings: list[str] = []
    try:
        if raw_source:
            ob1client.register_source(raw_source, result["id"], relative, result["title"])
        points = "\n".join(f"- {p}" for p in summary["key_points"])
        with ob1client.stage(capture_id, "remember", model="nomic-embed-text"):
            ob1client.add_thought(
                f"{summary['summary']}\n\nKey points:\n{points}",
                "capture",
                result["title"],
                {
                    "note_id": result["id"],
                    "note_path": relative,
                    "type": kind,
                    "source_url": source_url,
                    "category": classification["category"],
                    "tags": classification["tags"],
                },
            )
    except OB1Error as err:
        warnings.append(f"not remembered in OB1: {err}")

    task: dict[str, Any] | None = None
    if summary["tasks"]:
        first, others = summary["tasks"][0], summary["tasks"][1:]
        try:
            with ob1client.stage(capture_id, "propose"):
                proposal = ob1client.propose(
                    first["title"],
                    _task_description(first, others, obsidian_url(cfg.vault_name, relative), source_url),
                    result["id"],
                    relative,
                )
            task = {"title": first["title"], "uid": proposal["uid"], "url": proposal["task_url"]}
            if not frontmatter.update(note_path, {"task_uid": proposal["uid"], "task_url": proposal["task_url"]}):
                warnings.append("task created but the note changed before it could be linked")
        except OB1Error as err:
            warnings.append(f"task not proposed: {err}")

    return {
        **result,
        "path": relative,
        "type": kind,
        "category": classification["category"],
        "tags": classification["tags"],
        "classifier": classification["classifier"],
        "task": task,
        **({"warnings": warnings} if warnings else {}),
    }


def prepare_main() -> None:
    parser = argparse.ArgumentParser(description="Extract a capture for summarizing.")
    parser.add_argument("source", nargs="?", help="URL, or path to a PDF")
    parser.add_argument("--note-file", type=Path, help="plain-text note or voice transcript")
    parser.add_argument("--email", dest="email_id", help="id of a message fetched by mail-digest-fetch")
    args = parser.parse_args()
    run_cli(lambda: prepare(args.source, args.note_file, args.email_id))


def finish_main() -> None:
    parser = argparse.ArgumentParser(description="Validate the summary and write the note.")
    parser.add_argument("capture_id")
    args = parser.parse_args()
    run_cli(lambda: finish(args.capture_id))
