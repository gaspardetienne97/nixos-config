"""Gmail and Outlook mailbox operations for Hermes's local MCP socket."""

from __future__ import annotations

import base64
import hashlib
import imaplib
import json
import os
import re
import ssl
import tempfile
import threading
import time
from datetime import date, datetime
from contextlib import contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import icalendar
import lxml.html
import requests

from .common import INVALID, ToolError

GOOGLE_MAIL = "https://www.googleapis.com/auth/gmail.modify"
GOOGLE_CALENDAR = "https://www.googleapis.com/auth/calendar.events.readonly"
OUTLOOK_SCOPES = "offline_access https://graph.microsoft.com/Mail.ReadWrite"
BODY_LIMIT = 12000


def _message_path(message_id: str) -> str:
    if not message_id or len(message_id) > 512 or message_id in (".", ".."):
        raise ToolError("invalid message ID", code=INVALID)
    return "/messages/" + quote(message_id, safe="")


class OfficeAccount:
    def __init__(self, provider: str, credential: Path, state: Path | None = None, *, account_id: str | None = None):
        self.provider = provider
        self.credential = credential
        self._refresh_file = state / f"{account_id or provider}.json" if state is not None else None
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0
        self._refresh_token = ""

    def _authorize(self) -> str:
        with self._lock:
            if time.monotonic() < self._expires:
                return self._token
            try:
                config = json.loads(self.credential.read_text())
                seed = hashlib.sha256(config["refresh_token"].encode()).hexdigest()
                data = {
                    "client_id": config["client_id"],
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token or self._saved_refresh(seed) or config["refresh_token"],
                }
                if self.provider == "google":
                    url = "https://oauth2.googleapis.com/token"
                    data["client_secret"] = config["client_secret"]
                else:
                    tenant = quote(config.get("tenant", "common"), safe="")
                    url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
                    calendar_scope = config.get("calendar_scope", "Calendars.ReadBasic")
                    if calendar_scope not in ("Calendars.ReadBasic", "Calendars.Read"):
                        raise ValueError("invalid Outlook calendar scope")
                    data["scope"] = f"{OUTLOOK_SCOPES} https://graph.microsoft.com/{calendar_scope}"
                response = requests.post(url, data=data, timeout=10, allow_redirects=False)
                if response.status_code != 200:
                    raise ValueError("token refresh failed")
                result = response.json()
                self._token = result["access_token"]
                self._refresh_token = result.get("refresh_token", data["refresh_token"])
                if self._refresh_token != data["refresh_token"]:
                    self._save_refresh(seed)
                self._expires = time.monotonic() + max(0, int(result["expires_in"]) - 60)
            except (OSError, ValueError, KeyError, TypeError):
                raise ToolError(f"{self.provider} authorization failed; reconnect the account") from None
            return self._token

    def _saved_refresh(self, seed: str) -> str:
        if self._refresh_file is None or not self._refresh_file.exists():
            return ""
        saved = json.loads(self._refresh_file.read_text())
        return saved["refresh_token"] if saved.get("seed") == seed else ""

    def _save_refresh(self, seed: str) -> None:
        if self._refresh_file is None:
            return
        fd, name = tempfile.mkstemp(dir=self._refresh_file.parent, prefix=".refresh-")
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w") as file:
                json.dump({"seed": seed, "refresh_token": self._refresh_token}, file)
            temporary.replace(self._refresh_file)
        finally:
            temporary.unlink(missing_ok=True)

    def request(self, method: str, path: str, *, headers=None, **kwargs):
        base = "https://gmail.googleapis.com/gmail/v1/users/me" if self.provider == "google" else "https://graph.microsoft.com/v1.0/me"
        if self.provider == "google" and path.startswith("/calendar/v3/"):
            base = "https://www.googleapis.com"
        try:
            response = requests.request(
                method, base + path, timeout=10, allow_redirects=False,
                headers={**(headers or {}), "Authorization": "Bearer " + self._authorize()}, **kwargs,
            )
            if not 200 <= response.status_code < 300:
                raise ToolError(f"{self.provider} returned HTTP {response.status_code}")
            return response.json() if response.content else {}
        except (OSError, ValueError):
            raise ToolError(f"{self.provider} request failed") from None

    def search(self, query: str, limit: int) -> list[dict]:
        if not 1 <= limit <= 20:
            raise ToolError("limit must be between 1 and 20", code=INVALID)
        if self.provider == "google":
            rows = self.request("GET", "/messages", params={"q": query or "in:inbox", "maxResults": limit})
            return [self.read(row["id"], metadata=True) for row in rows.get("messages", [])]
        params = {"$top": limit, "$select": "id,subject,from,receivedDateTime,isRead,bodyPreview,webLink,categories"}
        if query:
            params["$search"] = '"' + query.replace('"', "") + '"'
        path = "/messages" if query else "/mailFolders/inbox/messages"
        return self.request("GET", path, params=params).get("value", [])

    def read(self, message_id: str, *, metadata: bool = False) -> dict:
        path = _message_path(message_id)
        if self.provider == "outlook":
            params = {"$select": "id,subject,from,toRecipients,receivedDateTime,isRead,body,webLink,categories"}
            message = self.request("GET", path, headers={"Prefer": 'outlook.body-content-type="text"'}, params=params)
            body = message.pop("body", {})
            return {**message, "body": body.get("content", "")[:BODY_LIMIT]}
        message = self.request("GET", path, params={"format": "metadata" if metadata else "full"})
        payload = message.get("payload", {})
        fields = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
        view = {k: fields.get(k, "") for k in ("subject", "from", "to", "date")}
        view.update(id=message["id"], labels=message.get("labelIds", []), snippet=message.get("snippet", ""))
        if not metadata:
            view["body"] = _gmail_body(payload) or view["snippet"]
        return view

    def draft(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
        if len(body) > BODY_LIMIT or len(subject) > 250:
            raise ToolError("draft subject must be at most 250 characters and body at most 12000", code=INVALID)
        if reply_to and (to or subject):
            raise ToolError("reply drafts use the original message's recipient and subject", code=INVALID)
        if reply_to and self.provider == "outlook":
            result = self.request("POST", _message_path(reply_to) + "/createReply", json={"comment": body})
            return {"draft_id": result["id"]}

        message = EmailMessage()
        thread_id = None
        if reply_to:
            fields = ("Subject", "From", "Reply-To", "Message-ID", "References")
            original = self.request("GET", _message_path(reply_to), params={"format": "metadata", "metadataHeaders": fields})
            original_headers = {h["name"].lower(): h["value"] for h in original.get("payload", {}).get("headers", [])}
            original_id = original_headers.get("message-id", "")
            thread_id = original.get("threadId")
            if not original_id or not thread_id:
                raise ToolError("the original Gmail message is missing reply headers", code=INVALID)
            to = original_headers.get("reply-to") or original_headers.get("from", "")
            subject = original_headers.get("subject", "")
        try:
            message["To"] = " ".join(to.splitlines())
            message["Subject"] = " ".join(subject.splitlines())
            recipients = message["To"].addresses
            if not recipients or any(not addr.domain or not addr.username for addr in recipients):
                raise ValueError("invalid recipient")
            if thread_id:
                message["In-Reply-To"] = " ".join(original_id.split())
                message["References"] = " ".join((original_headers.get("references", "") + " " + original_id).split())
        except ValueError:
            raise ToolError("invalid draft recipient or subject", code=INVALID) from None
        if self.provider == "google":
            message.set_content(body)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
            draft = {"raw": raw}
            if thread_id:
                draft["threadId"] = thread_id
            result = self.request("POST", "/drafts", json={"message": draft})
        else:
            result = self.request("POST", "/messages", json={
                "subject": subject, "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": addr.addr_spec}} for addr in recipients],
            })
        return {"draft_id": result["id"]}

    def organize(self, message_id: str, action: str, label: str = "") -> dict:
        path = _message_path(message_id)
        if action not in ("archive", "read", "unread", "label"):
            raise ToolError("unknown organization action", code=INVALID)
        if action == "label" and not 0 < len(label.strip()) <= 128:
            raise ToolError("provide a label or category name", code=INVALID)
        if self.provider == "google":
            add, remove = [], []
            if action == "archive":
                remove.append("INBOX")
            elif action == "read":
                remove.append("UNREAD")
            elif action == "unread":
                add.append("UNREAD")
            else:
                labels = self.request("GET", "/labels").get("labels", [])
                label_id = next((row["id"] for row in labels if row.get("type") == "user" and row["name"] == label), None)
                if label_id is None:
                    raise ToolError("Gmail label does not exist", code=INVALID)
                add.append(label_id)
            self.request("POST", path + "/modify", json={"addLabelIds": add, "removeLabelIds": remove})
        elif action == "archive":
            message_id = self.request("POST", path + "/move", json={"destinationId": "archive"})["id"]
        elif action in ("read", "unread"):
            self.request("PATCH", path, json={"isRead": action == "read"})
        else:
            categories = self.request("GET", path, params={"$select": "categories"}).get("categories", [])
            if label not in categories:
                self.request("PATCH", path, json={"categories": [*categories, label]})
        return {"id": message_id, "action": action}

    def calendar_events(self, start: datetime, end: datetime) -> list[icalendar.Event]:
        if self.provider == "google":
            result = self.request("GET", "/calendar/v3/calendars/primary/events", params={
                "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true", "maxResults": 250,
            })
            if result.get("nextPageToken"):
                raise ToolError("Google calendar has too many events for this range")
            return [
                _event(e.get("summary"), _google_date(e["start"]), _google_date(e["end"]))
                for e in result.get("items", []) if e.get("status") != "cancelled"
            ]
        result = self.request(
            "GET", "/calendar/calendarView", headers={"Prefer": f'outlook.timezone="{start.tzinfo.key}"'},
            params={"startDateTime": start.isoformat(), "endDateTime": end.isoformat(), "$top": 250,
                    "$select": "subject,start,end,isAllDay,isCancelled"},
        )
        if result.get("@odata.nextLink"):
            raise ToolError("Outlook calendar has too many events for this range")
        return [
            _event(e.get("subject"), _outlook_date(e["start"], e["isAllDay"], start.tzinfo),
                   _outlook_date(e["end"], e["isAllDay"], start.tzinfo))
            for e in result.get("value", []) if not e.get("isCancelled")
        ]


def _event(title: str | None, start: date, end: date) -> icalendar.Event:
    event = icalendar.Event()
    event.add("summary", title or "(busy)")
    event.add("dtstart", start)
    event.add("dtend", end)
    return event


def _google_date(value: dict) -> date:
    return datetime.fromisoformat(value["dateTime"]) if "dateTime" in value else date.fromisoformat(value["date"])


def _outlook_date(value: dict, all_day: bool, local_zone: ZoneInfo) -> date:
    instant = datetime.fromisoformat(value["dateTime"])
    if instant.tzinfo is None:
        try:
            zone = ZoneInfo(value.get("timeZone") or local_zone.key)
        except ZoneInfoNotFoundError:
            zone = local_zone
        instant = instant.replace(tzinfo=zone)
    return instant.date() if all_day else instant


def _gmail_body(payload: dict) -> str:
    plain, html = [], []
    parts = [payload]
    while parts:
        part = parts.pop()
        parts.extend(reversed(part.get("parts") or []))
        mime = part.get("mimeType", "")
        raw = part.get("body", {}).get("data")
        if raw and mime in ("text/plain", "text/html") and not part.get("filename"):
            value = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", errors="replace")
            (plain if mime == "text/plain" else html).append(value)
    if plain:
        return "\n".join(plain)[:BODY_LIMIT]
    texts = []
    for value in html:
        if value.strip():
            doc = lxml.html.fromstring(value)
            for element in doc.xpath("//script|//style"):
                element.drop_tree()
            texts.append(doc.text_content())
    return "\n".join(texts)[:BODY_LIMIT]


class YahooAccount:
    """IMAP access to one Yahoo inbox, with drafts and server-side filing."""

    def __init__(self, credential: Path):
        self.credential = credential

    @contextmanager
    def _inbox(self, *, readonly: bool = True):
        try:
            config = json.loads(self.credential.read_text())
            with imaplib.IMAP4_SSL("imap.mail.yahoo.com", 993, ssl_context=ssl.create_default_context(), timeout=10) as client:
                client.login(config["address"], config["password"])
                self._checked(client.select("INBOX", readonly=readonly))
                _, values = client.response("UIDVALIDITY")
                yield client, values[0].decode("ascii")
        except (OSError, imaplib.IMAP4.error, ValueError, KeyError, TypeError):
            raise ToolError("Yahoo IMAP request failed") from None

    @staticmethod
    def _checked(result):
        status, data = result
        if status != "OK":
            raise ToolError("Yahoo rejected the mailbox operation")
        return data

    @staticmethod
    def _uid(message_id: str, validity: str) -> str:
        match = re.fullmatch(r"([0-9]+):([0-9]+)", message_id)
        if match is None or match[1] != validity:
            raise ToolError("Yahoo message ID is invalid or stale; search the inbox again", code=INVALID)
        return match[2]

    def _fetch(self, client, validity: str, uid: str, *, body: bool) -> dict:
        fields = "BODY.PEEK[]<0.131072>" if body else "BODY.PEEK[HEADER.FIELDS (SUBJECT FROM TO DATE)]"
        rows = self._checked(client.uid("FETCH", uid, f"({fields})"))
        raw = next((row[1] for row in rows if isinstance(row, tuple)), None)
        if raw is None:
            raise ToolError("Yahoo message is no longer in the inbox", code=INVALID)
        message = BytesParser(policy=policy.default).parsebytes(raw)
        view = {key: str(message.get(key, "")) for key in ("subject", "from", "to", "date")}
        view["id"] = f"{validity}:{uid}"
        if body:
            part = message.get_body(preferencelist=("plain", "html"))
            content = part.get_content() if part else ""
            if part and part.get_content_type() == "text/html" and content.strip():
                doc = lxml.html.fromstring(content)
                for node in doc.xpath("//script|//style"):
                    node.drop_tree()
                content = doc.text_content()
            view["body"] = content[:BODY_LIMIT]
        return view

    def search(self, query: str, limit: int) -> list[dict]:
        if not 1 <= limit <= 20 or len(query) > 250 or any(c in query for c in "\r\n\x00"):
            raise ToolError("use a search up to 250 characters and a limit between 1 and 20", code=INVALID)
        quoted = b'"' + query.encode().replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'"'
        with self._inbox() as (client, validity):
            search = ("CHARSET", "UTF-8", "TEXT", quoted) if query else ("ALL",)
            rows = self._checked(client.uid("SEARCH", *search))
            ids = (rows[0] or b"").decode("ascii").split()
            return [self._fetch(client, validity, uid, body=False) for uid in reversed(ids[-limit:])]

    def read(self, message_id: str) -> dict:
        with self._inbox() as (client, validity):
            return self._fetch(client, validity, self._uid(message_id, validity), body=True)

    def _folder(self, client, flag: str | None, name: str) -> bytes:
        for row in self._checked(client.list()):
            if not isinstance(row, bytes):
                continue
            match = re.fullmatch(rb'\(([^)]*)\) (?:NIL|"[^"]*") (.+)', row)
            if match is None:
                continue
            flags = match[1].lower().split()
            mailbox = match[2]
            if set(flags) & {b"\\noselect", b"\\trash", b"\\junk", b"\\sent"}:
                continue
            if flag and flag.lower().encode() in flags:
                return mailbox
            if mailbox.strip(b'"').lower() == name.lower().encode():
                return mailbox
        raise ToolError(f"Yahoo folder not found: {name}", code=INVALID)

    def draft(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
        if len(body) > BODY_LIMIT or len(subject) > 250 or (reply_to and (to or subject)):
            raise ToolError("invalid Yahoo draft arguments", code=INVALID)
        message = EmailMessage(policy=policy.SMTP)
        with self._inbox() as (client, validity):
            if reply_to:
                uid = self._uid(reply_to, validity)
                rows = self._checked(client.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT MESSAGE-ID REFERENCES)])"))
                raw = next((row[1] for row in rows if isinstance(row, tuple)), None)
                if raw is None:
                    raise ToolError("Yahoo reply message is no longer in the inbox", code=INVALID)
                original = BytesParser(policy=policy.default).parsebytes(raw)
                to, subject = str(original.get("Reply-To") or original.get("From") or ""), str(original.get("Subject") or "")
                if subject and not subject.lower().startswith("re:"):
                    subject = "Re: " + subject
                if original_id := original.get("Message-ID"):
                    message["In-Reply-To"] = str(original_id)
                    message["References"] = " ".join(filter(None, (str(original.get("References", "")), str(original_id))))
            message["To"] = " ".join(to.splitlines())
            message["Subject"] = " ".join(subject.splitlines())
            if not message["To"].addresses or any(not addr.domain for addr in message["To"].addresses):
                raise ToolError("invalid Yahoo draft recipient", code=INVALID)
            message.set_content(body)
            folder = self._folder(client, "\\Drafts", "Drafts")
            self._checked(client.append(folder, r"(\Draft)", None, message.as_bytes()))
            _, app_uid = client.response("APPENDUID")
            return {"status": "drafted", "draft_id": app_uid[0].decode("ascii") if app_uid[0] else None}

    def organize(self, message_id: str, action: str, label: str = "") -> dict:
        with self._inbox(readonly=False) as (client, validity):
            uid = self._uid(message_id, validity)
            if action in ("read", "unread"):
                change = "+FLAGS.SILENT" if action == "read" else "-FLAGS.SILENT"
                self._checked(client.uid("STORE", uid, change, r"(\Seen)"))
            else:
                if action not in ("archive", "label") or (action == "label" and not label.strip()):
                    raise ToolError("choose archive or an existing Yahoo folder", code=INVALID)
                if "MOVE" not in client.capabilities:
                    raise ToolError("Yahoo did not advertise IMAP MOVE")
                folder = self._folder(client, "\\Archive", "Archive") if action == "archive" else self._folder(client, None, label)
                if folder.strip(b'"').upper() in {b"INBOX", b"TRASH", b"DELETED ITEMS", b"SPAM", b"JUNK", b"SENT", b"DRAFTS"}:
                    raise ToolError("choose an archive or custom Yahoo folder", code=INVALID)
                self._checked(client.uid("MOVE", uid, folder))
        return {"id": message_id, "action": action}
