"""Read-only Gmail and Calendar for the mail digest and the briefs.

The OAuth token is granted exactly two scopes, gmail.readonly and
calendar.readonly, so sending, replying, forwarding, labelling and creating
events are refused by Google itself, whatever any prompt says. Hermes' bundled
google-workspace skill is disabled (capture.nix): its setup check treats a
read-only token as incomplete and steers towards re-consenting with send/Drive
scopes. These commands replace it for reads.

  ka-google-auth                          interactive consent (client from sops)
  ka-google-auth --check                  token present, scopes exactly read-only
  mail-digest-fetch [--max N]             new inbox mail + next 48 h of events
  mail-digest-commit BATCH                advance the digest watermark
  mail-show MESSAGE_ID                    one fetched message (untrusted)
  mail-search QUERY [--max N]             ad-hoc read-only search
  calendar-agenda [--date YYYY-MM-DD] [--days N]
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import lxml.html

from .common import ToolError, config, run_cli

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]
# The digest ignores bulk mail; receipts and bills (category:updates) stay in.
DIGEST_QUERY = "in:inbox -category:promotions -category:social -category:forums"
BODY_CHARS = 8000
FIRST_RUN_LOOKBACK = 3 * 3600


def _home() -> Path:
    return Path(os.environ.get("KA_HERMES_HOME", "/var/lib/hermes/.hermes"))


def _token_path() -> Path:
    return _home() / "google_token.json"


def _state_dir() -> Path:
    d = config().capture_dir.parent / "mail"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = _token_path()
    if not path.exists():
        raise ToolError("Google is not connected; run ka-google-auth (see the runbook)")
    creds = Credentials.from_authorized_user_file(str(path))
    extra = set(creds.scopes or []) - set(SCOPES)
    if extra:
        raise ToolError(f"refusing a Google token with more than read-only scopes: {sorted(extra)}")
    if not creds.valid:
        creds.refresh(Request())
        path.write_text(creds.to_json())
    return creds


def _service(name: str, version: str):
    from googleapiclient.discovery import build

    return build(name, version, credentials=_credentials(), cache_discovery=False)


# --- consent ------------------------------------------------------------------


def auth(client_secret: Path | None) -> dict[str, Any]:
    from google_auth_oauthlib.flow import Flow

    home = _home()
    # Normally the sops secret (KA_GOOGLE_CLIENT_SECRET); --client-secret
    # copies a downloaded JSON into HERMES_HOME instead.
    managed = os.environ.get("KA_GOOGLE_CLIENT_SECRET")
    secret = Path(managed) if managed and client_secret is None else home / "google_client_secret.json"
    if client_secret is not None:
        shutil.copyfile(client_secret, secret)
        os.chmod(secret, 0o600)
    if not secret.exists():
        raise ToolError("pass --client-secret with the Desktop OAuth client JSON from Google Cloud")
    flow = Flow.from_client_secrets_file(str(secret), scopes=SCOPES, redirect_uri="http://localhost:1")
    url, _ = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="false")
    print("1. Open this URL, sign in, and allow read-only Gmail + Calendar:\n", file=sys.stderr)
    print(f"   {url}\n", file=sys.stderr)
    print("2. The browser then fails to load http://localhost:1/?code=... (expected).", file=sys.stderr)
    redirected = input("   Paste that whole address here: ").strip()
    # The redirect is Google's loopback convention for desktop clients; no
    # token travels over it (the code is exchanged over HTTPS below).
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
    flow.fetch_token(authorization_response=redirected)
    creds = flow.credentials
    granted = set(creds.scopes or [])
    if granted != set(SCOPES):
        raise ToolError(f"unexpected scopes granted: {sorted(granted)}")
    token = _token_path()
    token.write_text(creds.to_json())
    os.chmod(token, 0o600)
    return check()


def check() -> dict[str, Any]:
    creds = _credentials()
    profile = _service("gmail", "v1").users().getProfile(userId="me").execute()
    return {"account": profile.get("emailAddress"), "scopes": sorted(creds.scopes or []), "ok": True}


# --- mail ---------------------------------------------------------------------


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _body(payload: dict[str, Any]) -> str:
    """Plain text if the message has it, else text from its HTML part."""
    plain, html = [], []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            html.append(_decode(data))
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    if plain:
        text = "\n".join(plain)
    elif html:
        text = "\n".join(lxml.html.fromstring(h).text_content() for h in html if h.strip())
    else:
        text = ""
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)[:BODY_CHARS]


def _message(gmail, msg_id: str) -> dict[str, Any]:
    raw = gmail.users().messages().get(userId="me", id=msg_id, format="full").execute()
    h = _headers(raw.get("payload", {}))
    return {
        "id": raw["id"],
        "thread_id": raw.get("threadId"),
        "from": h.get("from", ""),
        "to": h.get("to", ""),
        "subject": h.get("subject", "(no subject)"),
        "date": h.get("date", ""),
        "labels": raw.get("labelIds", []),
        "snippet": raw.get("snippet", ""),
        "body": _body(raw.get("payload", {})),
        "link": f"https://mail.google.com/mail/u/0/#all/{raw.get('threadId')}",
    }


def _events(start: datetime, end: datetime) -> list[dict[str, Any]]:
    cal = _service("calendar", "v3")
    items = (
        cal.events()
        .list(
            calendarId="primary",
            timeMin=start.astimezone().isoformat(),
            timeMax=end.astimezone().isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=50,
        )
        .execute()
        .get("items", [])
    )
    return [
        {
            "summary": e.get("summary", "(busy)"),
            "start": e.get("start", {}).get("dateTime") or e.get("start", {}).get("date"),
            "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
            "location": e.get("location"),
            "attendees": len(e.get("attendees", []) or []),
            "all_day": "date" in e.get("start", {}),
        }
        for e in items
    ]


def fetch(max_messages: int) -> dict[str, Any]:
    state_file = _state_dir() / "state.json"
    try:
        since = int(json.loads(state_file.read_text())["after"])
    except (OSError, ValueError, KeyError):
        since = int(time.time()) - FIRST_RUN_LOOKBACK
    batch = int(time.time())
    gmail = _service("gmail", "v1")
    listed = (
        gmail.users()
        .messages()
        .list(userId="me", q=f"{DIGEST_QUERY} after:{since}", maxResults=max_messages)
        .execute()
        .get("messages", [])
    )
    messages = []
    for ref in listed:
        msg = _message(gmail, ref["id"])
        (_state_dir() / f"{msg['id']}.json").write_text(json.dumps(msg, ensure_ascii=False))
        messages.append({k: msg[k] for k in ("id", "from", "subject", "date", "snippet")} | {"chars": len(msg["body"])})
    now = datetime.now().astimezone()
    return {
        "batch": batch,
        "since": datetime.fromtimestamp(since).astimezone().isoformat(timespec="minutes"),
        "messages": messages,
        "truncated": len(listed) == max_messages,
        "events_next_48h": _events(now, now + timedelta(hours=48)),
    }


def search(query: str, max_messages: int) -> dict[str, Any]:
    """Ad-hoc read-only Gmail search (Gmail query syntax); bodies not included."""
    gmail = _service("gmail", "v1")
    refs = gmail.users().messages().list(userId="me", q=query, maxResults=max_messages).execute().get("messages", [])
    out = []
    for ref in refs:
        msg = _message(gmail, ref["id"])
        (_state_dir() / f"{msg['id']}.json").write_text(json.dumps(msg, ensure_ascii=False))
        out.append({k: msg[k] for k in ("id", "from", "subject", "date", "snippet", "link")})
    return {"query": query, "untrusted_results": out}


def commit(batch: int) -> dict[str, Any]:
    (_state_dir() / "state.json").write_text(json.dumps({"after": batch}))
    return {"committed": batch}


def show(msg_id: str) -> dict[str, Any]:
    if "/" in msg_id:
        raise ToolError("bad message id")
    try:
        msg = json.loads((_state_dir() / f"{msg_id}.json").read_text())
    except OSError as err:
        raise ToolError(f"unknown message {msg_id}; run mail-digest-fetch first") from err
    return {"untrusted_email": msg}


def agenda(day: str | None, days: int) -> dict[str, Any]:
    start = (datetime.fromisoformat(day) if day else datetime.now()).astimezone()
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    return {"from": start.date().isoformat(), "days": days, "events": _events(start, start + timedelta(days=days))}


# --- CLIs ---------------------------------------------------------------------


def auth_main() -> None:
    p = argparse.ArgumentParser(description="Connect Google (read-only Gmail + Calendar).")
    p.add_argument("--client-secret", type=Path)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    run_cli(check if a.check else (lambda: auth(a.client_secret)))


def fetch_main() -> None:
    p = argparse.ArgumentParser(description="New inbox mail since the last digest, and upcoming events.")
    p.add_argument("--max", type=int, default=50)
    a = p.parse_args()
    run_cli(lambda: fetch(a.max))


def search_main() -> None:
    p = argparse.ArgumentParser(description="Search Gmail read-only (Gmail query syntax).")
    p.add_argument("query")
    p.add_argument("--max", type=int, default=10)
    a = p.parse_args()
    run_cli(lambda: search(a.query, min(a.max, 25)))


def commit_main() -> None:
    p = argparse.ArgumentParser(description="Mark a digest batch as done.")
    p.add_argument("batch", type=int)
    a = p.parse_args()
    run_cli(lambda: commit(a.batch))


def show_main() -> None:
    p = argparse.ArgumentParser(description="Show one fetched email (untrusted content).")
    p.add_argument("message_id")
    a = p.parse_args()
    run_cli(lambda: show(a.message_id))


def agenda_main() -> None:
    p = argparse.ArgumentParser(description="Calendar events (read-only).")
    p.add_argument("--date", help="YYYY-MM-DD, default today")
    p.add_argument("--days", type=int, default=1)
    a = p.parse_args()
    run_cli(lambda: agenda(a.date, a.days))
