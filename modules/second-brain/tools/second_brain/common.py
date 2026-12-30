"""Configuration and the JSON CLI contract.

Every CLI prints exactly one JSON object on stdout. On failure it prints
{"error": "...", ...} and exits non-zero:
  1 could not do it, 2 invalid input (fix and retry),
  3 rate limited (retry later), 4 conflict (re-read, redo the edit),
  130 interrupted.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from urllib3.util import parse_url

INVALID = 2
RATE_LIMITED = 3
CONFLICT = 4

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) second-brain/0.1"
HTTP_TIMEOUT = 30
MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_REDIRECTS = 5

_CACHE_PREFIX = re.compile(r"^doc_[0-9a-f]{12}_")


class ToolError(Exception):
    """Expected failure; reported as {"error": ...} with exit code `code`."""

    def __init__(self, message: str, code: int = 1, **extra: Any):
        super().__init__(message)
        self.code = code
        self.extra = extra


@dataclass(frozen=True)
class Config:
    vault_dir: Path
    state_dir: Path
    document_dir: Path  # Hermes' Telegram document cache: the only local files we read
    whisper_max_seconds: int  # transcription cap, whatever the engine
    stt_socket: Path
    stt_timeout: int  # seconds the client waits for a reply
    # Phase 2. Defaults last, so existing callers and fixtures still build it.
    writer: str = "hermes"  # journal name: each writing process commits only its own writes
    private_folders: tuple[str, ...] = ()  # never visible to work clients
    caldav_url: str = ""
    caldav_user: str = ""
    caldav_password_file: Path | None = None
    task_list: str = "agent-inbox"
    ollama_socket: Path | None = None
    embed_model: str = "nomic-embed-text"
    mcp_socket: Path | None = None
    calendar_id: str = ""
    calendar_timezone: str = "UTC"
    office_credentials: tuple[tuple[str, Path], ...] = ()
    office_state: Path | None = None
    watch_url: str = "http://127.0.0.1:5000"
    watch_db_file: Path | None = None  # changedetection's datastore (its API key), a credential
    alert_token_file: Path | None = None  # Telegram bot token, for watch notifications
    alert_chat_file: Path | None = None
    paperless_url: str = "http://127.0.0.1:28981"
    paperless_token_file: Path | None = None  # the `sba` user's API token, a credential
    paperless_link: str = ""  # https://docs.<domain>, for links the owner can open
    tandoor_url: str = ""
    tandoor_token_file: Path | None = None
    tandoor_link: str = ""
    linkwarden_url: str = ""
    linkwarden_token_file: Path | None = None  # the assistant's API token, a credential
    linkwarden_link: str = ""  # https://links.<domain>
    solver_url: str = ""  # FlareSolverr, for pages behind a bot check
    sure_url: str = "http://127.0.0.1:3010"
    sure_key_file: Path | None = None  # the owner's Sure API key for the assistant, a credential
    sure_link: str = ""  # https://finance.<domain>
    sure_mcp_token_file: Path | None = None  # Sure's /mcp server token, a credential
    image_dir: Path = Path("/var/lib/hermes/.hermes/cache/images")  # Telegram photos

    @property
    def git_dir(self) -> Path:
        return self.state_dir / "vault.git"

    @property
    def raw_dir(self) -> Path:
        return self.state_dir / "raw"

    @property
    def pending_file(self) -> Path:
        # Hermes keeps the old name, so an in-flight journal survives the upgrade.
        name = "pending-paths" if self.writer == "hermes" else f"pending-paths-{self.writer}"
        return self.state_dir / name

    @property
    def scan_request(self) -> Path:
        return self.state_dir / "nextcloud-scan-request"


def _int_env(name: str, default: str) -> int:
    raw = os.environ.get(name, default)
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:  # a 0 s cap or timeout would refuse everything or never wait
        raise ToolError(f"{name} must be a positive integer, got {raw!r}")
    return value


def config() -> Config:
    env = os.environ.get
    return Config(
        vault_dir=Path(env("SB_VAULT_DIR", "/vault/datastorage/obsidian")),
        state_dir=Path(env("SB_STATE_DIR", "/var/lib/hermes/second-brain")),
        document_dir=Path(env("SB_DOCUMENT_DIR", "/var/lib/hermes/.hermes/cache/documents")),
        whisper_max_seconds=_int_env("SB_WHISPER_MAX_SECONDS", "7200"),
        stt_socket=Path(env("SB_STT_SOCKET", "/run/second-brain/stt.sock")),
        stt_timeout=_int_env("SB_STT_TIMEOUT", "3600"),
        writer=_writer(env("SB_WRITER", "hermes")),
        private_folders=_folders(env("SB_PRIVATE_FOLDERS", "[]")),
        caldav_url=env("SB_CALDAV_URL", ""),
        caldav_user=env("SB_CALDAV_USER", ""),
        caldav_password_file=_path_env("SB_CALDAV_PASSWORD_FILE"),
        task_list=env("SB_TASK_LIST", "agent-inbox"),
        ollama_socket=_path_env("SB_OLLAMA_SOCKET"),
        embed_model=env("SB_EMBED_MODEL", "nomic-embed-text"),
        mcp_socket=_path_env("SB_MCP_SOCKET"),
        calendar_id=env("SB_CALENDAR_ID", ""),
        calendar_timezone=env("SB_CALENDAR_TIMEZONE", "UTC"),
        office_credentials=tuple(
            (name, path) for name in env("SB_OFFICE_ACCOUNTS", "google outlook yahoo").split()
            if (path := _path_env(f"SB_OFFICE_{name.upper().replace('-', '_')}_FILE")) is not None
        ),
        office_state=_path_env("SB_OFFICE_STATE"),
        watch_url=env("SB_WATCH_URL", "http://127.0.0.1:5000"),
        watch_db_file=_path_env("SB_WATCH_DB_FILE"),
        alert_token_file=_path_env("SB_ALERT_TOKEN_FILE"),
        alert_chat_file=_path_env("SB_ALERT_CHAT_FILE"),
        paperless_url=env("SB_PAPERLESS_URL", "http://127.0.0.1:28981"),
        paperless_token_file=_path_env("SB_PAPERLESS_TOKEN_FILE"),
        paperless_link=env("SB_PAPERLESS_LINK", ""),
        tandoor_url=env("SB_TANDOOR_URL", ""),
        tandoor_token_file=_path_env("SB_TANDOOR_TOKEN_FILE"),
        tandoor_link=env("SB_TANDOOR_LINK", ""),
        linkwarden_url=env("SB_LINKWARDEN_URL", ""),
        linkwarden_token_file=_path_env("SB_LINKWARDEN_TOKEN_FILE"),
        linkwarden_link=env("SB_LINKWARDEN_LINK", ""),
        solver_url=env("SB_SOLVER_URL", ""),
        sure_url=env("SB_SURE_URL", "http://127.0.0.1:3010"),
        sure_key_file=_path_env("SB_SURE_KEY_FILE"),
        sure_link=env("SB_SURE_LINK", ""),
        sure_mcp_token_file=_path_env("SB_SURE_MCP_TOKEN_FILE"),
        image_dir=Path(env("SB_IMAGE_DIR", "/var/lib/hermes/.hermes/cache/images")),
    )


def _writer(name: str) -> str:
    # It names a file in state_dir: no separators, no dots.
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise ToolError(f"SB_WRITER must match [a-z0-9-]+, got {name!r}")
    return name


def _folders(raw: str) -> tuple[str, ...]:
    try:
        folders = json.loads(raw)
    except ValueError:
        folders = None
    if not isinstance(folders, list) or not all(isinstance(f, str) and f for f in folders):
        raise ToolError(f"SB_PRIVATE_FOLDERS must be a JSON list of folder names, got {raw!r}")
    return tuple(folders)


def _path_env(name: str) -> Path | None:
    raw = os.environ.get(name)
    return Path(raw) if raw else None


@dataclass(frozen=True)
class Fetched:
    body: bytes
    content_type: str
    final_url: str
    encoding: str | None


def _declared_encoding(content_type: str, requests_encoding: str | None) -> str | None:
    """Trust requests' encoding only when the server declared a charset.

    Without one, requests reports ISO-8859-1 for text/*, which garbles UTF-8
    pages that declare their charset only in <meta>.
    """
    return requests_encoding if "charset=" in content_type.lower() else None


def is_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def strip_cache_prefix(name: str) -> str:
    """Hermes caches Telegram documents as doc_<12 hex>_<original name>."""
    return _CACHE_PREFIX.sub("", name, count=1)


# Global by IANA's registry, but they reach IPv4 space we must check ourselves.
_IPV6_EMBEDDING_IPV4 = (
    ipaddress.ip_network("::/96"),  # IPv4-compatible (deprecated)
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64
)

_REDIRECTS = requests.sessions.SessionRedirectMixin()


def _connect_target(url: str) -> tuple[str, str, int]:
    """(the URL requests will send, the host it will connect to, the port).

    Parsers disagree on odd URLs: urlsplit reads http://127.0.0.1\\@evil.example/
    as host evil.example, requests sends it to 127.0.0.1. So check the host of
    the URL requests prepares, and refuse URLs the two parsers read differently.
    """
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise ToolError(f"only http(s) URLs can be fetched: {url}", code=INVALID)
    if "\\" in parts.netloc:
        raise ToolError(f"bad URL (backslash in the host part): {url}", code=INVALID)
    try:
        prepared = requests.Request("GET", url).prepare().url
        target = parse_url(prepared)
        port = target.port or (443 if target.scheme == "https" else 80)
    except (requests.RequestException, ValueError) as err:  # urllib3 parse errors are ValueErrors
        raise ToolError(f"bad URL: {url}: {err}", code=INVALID) from err
    host = (target.host or "").strip("[]").lower()
    if not host:
        raise ToolError(f"bad URL (no host): {url}", code=INVALID)
    if host not in _host_spellings(parts.hostname or ""):
        raise ToolError(f"bad URL (ambiguous host): {url}", code=INVALID)
    return prepared, host, port


def _host_spellings(hostname: str) -> set[str]:
    spellings = {hostname.lower()}
    try:  # requests sends international names as punycode
        spellings.add(requests.PreparedRequest._get_idna_encoded_host(hostname).lower())
    except (UnicodeError, requests.RequestException):
        pass
    return spellings


def _require_public(host: str, port: int) -> None:
    """Refuse hosts that resolve to anything but globally routable addresses.

    The server hosts admin UIs and databases on loopback, the LAN and the
    tailnet; a link (or a redirect) must not reach them. Every address the
    host resolves to must be global. DNS rebinding between this check and
    the connection is out of scope (the unit's IPAddressDeny backs this up).
    """
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as err:
        raise ToolError(f"fetch failed: cannot resolve {host}: {err}") from err
    for *_, sockaddr in infos:
        addr = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if (
            not addr.is_global
            or addr.is_multicast  # 224/4 counts as "global"
            or any(addr in net for net in _IPV6_EMBEDDING_IPV4)
        ):
            raise ToolError(f"refusing to fetch a private or local address: {host}", code=INVALID)
    if not infos:
        raise ToolError(f"fetch failed: {host} has no addresses")


def require_public_url(url: str) -> None:
    """Refuse a URL we would not fetch ourselves, before another program does."""
    _, host, port = _connect_target(url)
    _require_public(host, port)


def _request(method: str, url: str, user_agent: str | None = None, **kwargs: Any) -> requests.Response:
    """One request, following up to MAX_REDIRECTS redirects by hand, each hop checked."""
    for _ in range(MAX_REDIRECTS + 1):
        prepared, host, port = _connect_target(url)
        _require_public(host, port)
        resp = requests.request(
            method,
            prepared,
            headers={"User-Agent": user_agent or USER_AGENT, "Accept-Language": "en;q=1.0, *;q=0.5"},
            timeout=HTTP_TIMEOUT,
            allow_redirects=False,
            **kwargs,
        )
        location = _REDIRECTS.get_redirect_target(resp)  # None unless a redirect
        if not location:
            return resp
        resp.close()
        url = urljoin(prepared, location)
    raise ToolError(f"too many redirects (more than {MAX_REDIRECTS})")


def _refuse_reddit(url: str) -> None:
    """Since late 2026 Reddit answers servers with a CAPTCHA or a login page, often as a
    200, and its feeds and open API are closed. The assistant's browser does open threads."""
    host = (urlsplit(url).hostname or "").lower()
    if host in ("reddit.com", "redd.it") or host.endswith(".reddit.com"):  # i.redd.it serves pictures
        raise ToolError(
            "Reddit answers this tool with a bot check. Open the thread with the browser_navigate "
            "tool instead; if that fails too, the owner can send it as a PDF or paste the comments."
        )


def fetch(url: str, max_bytes: int = MAX_DOWNLOAD_BYTES, user_agent: str | None = None) -> Fetched:
    """GET with a browser-ish UA (or `user_agent`), redirects followed, public addresses only, and a size cap."""
    _refuse_reddit(url)
    try:
        with _request("GET", url, user_agent=user_agent, stream=True) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            for chunk in resp.iter_content(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ToolError(f"download larger than {max_bytes / 2**20:g} MiB")
                chunks.append(chunk)
            ctype = resp.headers.get("Content-Type", "")
            return Fetched(
                body=b"".join(chunks),
                content_type=ctype.lower(),
                final_url=resp.url,
                encoding=_declared_encoding(ctype, resp.encoding),
            )
    except requests.HTTPError as err:
        raise ToolError(f"fetch failed: {err}", http_status=err.response.status_code) from err
    except requests.RequestException as err:
        raise ToolError(f"fetch failed: {err}") from err


def content_type(url: str) -> str:
    """Best-effort Content-Type without downloading the body; "" when unknown or refused."""
    try:
        with _request("HEAD", url) as resp:
            if not resp.ok:  # an error page's text/html says nothing about the resource
                return ""
            return resp.headers.get("Content-Type", "").lower()
    except (requests.RequestException, ToolError):
        return ""


def emit(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")


def run_cli(fn: Callable[[], Any]) -> None:
    """Run `fn`, print its result as one JSON object; every failure is one JSON object too."""
    try:
        out = json.dumps(fn(), ensure_ascii=False, default=str)
    except ToolError as err:
        emit({**err.extra, "error": str(err)})
        sys.exit(err.code)
    except KeyboardInterrupt:  # SIGINT from the agent's shell (e.g. a timeout)
        emit({"error": "interrupted"})
        sys.exit(130)
    except Exception as err:  # the contract: always exactly one JSON object
        traceback.print_exc(file=sys.stderr)
        emit({"error": f"internal error: {type(err).__name__}: {err}"})
        sys.exit(1)
    sys.stdout.write(out + "\n")


# Added by mailers, ad networks and share buttons; the page is the same without them.
_TRACKING = re.compile(
    r"utm_\w+|fbclid|gclid|dclid|gbraid|wbraid|msclkid|twclid|yclid|igshid|mc_cid|mc_eid|_hsenc|_hsmi|mkt_tok", re.I
)
# Medium's, on any domain its publications use. Elsewhere these names can matter, so the value decides.
_TRACKING_PAIR = re.compile(r"gi=[0-9a-f]{12}|source=[^&]*---[^&]*")
# Share codes whose names mean something else on other sites (YouTube's `t` is the start time).
_YOUTUBE = {"si", "feature", "pp", "ab_channel"}
_TWITTER = {"s", "t", "ref_src", "ref_url"}
_TRACKING_AT = {
    "youtube.com": _YOUTUBE, "youtu.be": _YOUTUBE, "x.com": _TWITTER, "twitter.com": _TWITTER,
    "open.spotify.com": {"si"}, "instagram.com": {"igsh"}, "linkedin.com": {"trk", "trackingId", "rcm"},
    "tiktok.com": {"_t", "_r", "is_from_webapp", "sender_device"},
}  # fmt: skip
# A link in a note's text. Parentheses only in pairs: a lone one closes a Markdown link.
_LINK = re.compile(r"""https?://(?:[^\s<>"`|\[\]()]|\([^\s<>"`|\[\]()]*\))+""", re.I)


def without_tracking(url: str) -> str:
    """The URL without tracking parameters; everything else stays exactly as it was."""
    rest, hash_, fragment = url.partition("#")
    base, mark, query = rest.partition("?")
    if not query:
        return url
    host = base.partition("://")[2].partition("/")[0].lower()
    here = next((names for site, names in _TRACKING_AT.items() if f".{host}".endswith(f".{site}")), set())
    pairs = query.split("&")
    kept = [
        p for p in pairs
        if not (_TRACKING.fullmatch(name := p.split("=", 1)[0]) or name in here or _TRACKING_PAIR.fullmatch(p))
    ]  # fmt: skip
    if len(kept) == len(pairs):
        return url
    return base + (mark + "&".join(kept) if kept else "") + hash_ + fragment


def clean_links(text: str) -> str:
    """The text with tracking removed from every link in it."""

    def clean(m: re.Match[str]) -> str:
        url = m[0].rstrip(".,;:!?'*")  # the sentence's, not the link's
        return without_tracking(url) + m[0][len(url) :]

    return _LINK.sub(clean, text)
