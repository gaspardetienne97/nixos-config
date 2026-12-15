import ipaddress
import socket

import pytest
import requests
from requests.structures import CaseInsensitiveDict
from requests.utils import get_encoding_from_headers

from second_brain.common import Config


class FakeWeb:
    """Fake DNS (socket.getaddrinfo) and HTTP (requests.request), recording every request."""

    def __init__(self, monkeypatch):
        self.hosts: dict[str, list[str]] = {}
        self.pages: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self.requests: list[tuple[str, str]] = []
        monkeypatch.setattr(socket, "getaddrinfo", self._resolve)
        monkeypatch.setattr(requests, "request", self._request)

    def host(self, name: str, *ips: str) -> None:
        self.hosts[name] = list(ips)

    def page(self, url: str, body: bytes = b"", status: int = 200, **headers: str) -> None:
        self.pages[url] = (status, body, {k.replace("_", "-"): v for k, v in headers.items()})

    def redirect(self, url: str, location: str, status: int = 302) -> None:
        self.page(url, status=status, Location=location)

    def _resolve(self, host, port, *args, **kwargs):
        try:
            ips = [str(ipaddress.ip_address(host))]
        except ValueError:
            if host not in self.hosts:
                raise socket.gaierror(socket.EAI_NONAME, "Name or service not known") from None
            ips = self.hosts[host]
        return [
            (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in ips
        ]

    def _request(self, method, url, **kwargs):
        assert kwargs.get("allow_redirects") is False, "redirects must be followed by hand"
        self.requests.append((method, url))
        status, body, headers = self.pages.get(url, (404, b"not found", {}))
        resp = requests.Response()
        resp.status_code = status
        resp.headers = CaseInsensitiveDict(headers)
        resp.url = url
        resp._content = b"" if method == "HEAD" else body
        resp._content_consumed = True
        resp.encoding = get_encoding_from_headers(resp.headers)
        return resp


@pytest.fixture
def web(monkeypatch):
    return FakeWeb(monkeypatch)


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    """Every fetch resolves its host first; a test that forgot to fake that fails loudly."""

    def refuse(host, *args, **kwargs):
        raise AssertionError(f"test tried to resolve {host!r}; fake socket.getaddrinfo")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    # git must not read the builder's or the user's config.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    for var in ("XDG_CONFIG_HOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    vault = tmp_path / "vault"
    vault.mkdir()
    documents = tmp_path / "documents"
    documents.mkdir()
    return Config(
        vault_dir=vault,
        state_dir=tmp_path / "state",
        document_dir=documents,
        whisper_max_seconds=60,
        stt_socket=tmp_path / "no-stt.sock",
        stt_timeout=5,
    )
