import json
from pathlib import Path

import pytest

from second_brain.common import (
    INVALID,
    ToolError,
    _connect_target,
    _declared_encoding,
    config,
    content_type,
    fetch,
    is_url,
    run_cli,
    strip_cache_prefix,
)


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("SB_VAULT_DIR", "/v")
    monkeypatch.setenv("SB_STATE_DIR", "/s")
    monkeypatch.delenv("SB_DOCUMENT_DIR", raising=False)
    cfg = config()
    assert str(cfg.git_dir) == "/s/vault.git"
    assert str(cfg.scan_request) == "/s/nextcloud-scan-request"
    assert str(cfg.document_dir) == "/var/lib/hermes/.hermes/cache/documents"
    monkeypatch.setenv("SB_DOCUMENT_DIR", "/d")
    assert str(config().document_dir) == "/d"


def test_config_rejects_a_non_integer_whisper_limit(monkeypatch):
    monkeypatch.setenv("SB_WHISPER_MAX_SECONDS", "abc")
    with pytest.raises(ToolError) as e:
        config()
    assert e.value.code == 1
    assert str(e.value) == "SB_WHISPER_MAX_SECONDS must be a positive integer, got 'abc'"


@pytest.mark.parametrize(("name", "raw"), [("SB_WHISPER_MAX_SECONDS", "0"), ("SB_STT_TIMEOUT", "-5")])
def test_config_rejects_a_non_positive_integer(monkeypatch, name, raw):
    # 0 s would refuse every audio; a 0 or negative socket timeout fails at once or never waits.
    monkeypatch.setenv(name, raw)
    with pytest.raises(ToolError) as e:
        config()
    assert str(e.value) == f"{name} must be a positive integer, got {raw!r}"


def test_run_cli_reports_an_interrupt(capsys):
    def interrupted():
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as e:
        run_cli(interrupted)
    assert e.value.code == 130
    assert json.loads(capsys.readouterr().out) == {"error": "interrupted"}


def test_run_cli_maps_tool_error(capsys):
    def fail():
        raise ToolError("nope", code=4, hash="abc")

    with pytest.raises(SystemExit) as e:
        run_cli(fail)
    assert e.value.code == 4
    assert json.loads(capsys.readouterr().out) == {"error": "nope", "hash": "abc"}


def test_run_cli_maps_unexpected_exception(capsys):
    def boom():
        raise RuntimeError("kaput")

    with pytest.raises(SystemExit) as e:
        run_cli(boom)
    assert e.value.code == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": "internal error: RuntimeError: kaput"}
    assert "Traceback" in captured.err


def test_run_cli_serializes_paths(capsys):
    run_cli(lambda: {"path": Path("/a/b.md")})
    assert json.loads(capsys.readouterr().out) == {"path": "/a/b.md"}


def test_run_cli_extra_cannot_overwrite_error(capsys):
    def fail():
        raise ToolError("real message", code=2, error="spoofed")

    with pytest.raises(SystemExit):
        run_cli(fail)
    assert json.loads(capsys.readouterr().out)["error"] == "real message"


@pytest.mark.parametrize(
    ("header", "requests_encoding", "expected"),
    [
        ("text/html", "ISO-8859-1", None),
        ("", None, None),
        ("text/html; charset=windows-1252", "windows-1252", "windows-1252"),
        ("text/html; Charset=UTF-8", "UTF-8", "UTF-8"),
    ],
)
def test_declared_encoding(header, requests_encoding, expected):
    assert _declared_encoding(header, requests_encoding) == expected


def test_content_type_ignores_error_responses(web):
    web.host("example.com", "93.184.216.34")
    web.page("https://example.com/x.pdf", status=403, Content_Type="text/html")
    assert content_type("https://example.com/x.pdf") == ""


def test_content_type_returns_ok_type(web):
    web.host("example.com", "93.184.216.34")
    web.page("https://example.com/x.pdf", Content_Type="Application/PDF")
    assert content_type("https://example.com/x.pdf") == "application/pdf"
    assert web.requests == [("HEAD", "https://example.com/x.pdf")]


def test_fetch_public_address(web):
    web.host("example.com", "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")
    web.page("https://example.com/a", b"hello", Content_Type="text/html; charset=utf-8")
    got = fetch("https://example.com/a")
    assert got.body == b"hello"
    assert got.final_url == "https://example.com/a"
    assert got.content_type == "text/html; charset=utf-8" and got.encoding == "utf-8"


def test_fetch_follows_relative_redirects(web):
    web.host("example.com", "93.184.216.34")
    web.redirect("https://example.com/a", "/b?x=1", status=301)
    web.page("https://example.com/b?x=1", b"moved")
    got = fetch("https://example.com/a")
    assert got.body == b"moved" and got.final_url == "https://example.com/b?x=1"


def _refused(err):
    return err.value.code == INVALID and "private or local address" in str(err.value)


def test_redirect_to_loopback_is_refused(web):
    web.host("example.com", "93.184.216.34")
    web.redirect("https://example.com/a", "http://127.0.0.1/admin")
    with pytest.raises(ToolError) as err:
        fetch("https://example.com/a")
    assert _refused(err)
    assert web.requests == [("GET", "https://example.com/a")]


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5/",
        "http://127.0.0.1:9000/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.7/",  # CGNAT: the tailnet
        "http://[fd7a:115c:a1e0::1]/",  # ULA: the tailnet over IPv6
        "http://0.0.0.0/",
        "http://[::ffff:127.0.0.1]/",
        "http://224.0.0.1/",
        "http://[::7f00:1]/",  # IPv4-compatible
        "http://[64:ff9b::a00:5]/",  # NAT64 to 10.0.0.5
    ],
)
def test_non_global_ip_literals_are_refused(web, url):
    with pytest.raises(ToolError) as err:
        fetch(url)
    assert _refused(err)
    assert web.requests == []


@pytest.mark.parametrize("ips", [("192.168.1.2",), ("93.184.216.34", "192.168.1.2")])
def test_host_resolving_to_a_private_address_is_refused(web, ips):
    web.host("nas.example.com", *ips)
    with pytest.raises(ToolError) as err:
        fetch("https://nas.example.com/")
    assert _refused(err)
    assert web.requests == []


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "gopher://example.com/"])
def test_non_http_schemes_are_refused(web, url):
    with pytest.raises(ToolError) as err:
        fetch(url)
    assert err.value.code == INVALID
    assert web.requests == []


def test_redirect_to_another_scheme_is_refused(web):
    web.host("example.com", "93.184.216.34")
    web.redirect("https://example.com/a", "file:///etc/passwd")
    with pytest.raises(ToolError) as err:
        fetch("https://example.com/a")
    assert err.value.code == INVALID


def test_redirect_loops_give_up(web):
    web.host("example.com", "93.184.216.34")
    for i in range(10):
        web.redirect(f"https://example.com/{i}", f"/{i + 1}")
    with pytest.raises(ToolError, match="redirects"):
        fetch("https://example.com/0")
    assert len(web.requests) == 6  # the first request and five hops


def test_unresolvable_host_is_a_fetch_failure(web):
    with pytest.raises(ToolError, match="fetch failed"):
        fetch("https://nowhere.invalid/")


def test_content_type_is_empty_for_refused_addresses(web):
    web.host("example.com", "93.184.216.34")
    web.redirect("https://example.com/a", "http://192.168.1.1/")
    assert content_type("http://10.0.0.5/") == ""
    assert content_type("https://example.com/a") == ""
    assert content_type("https://nowhere.invalid/") == ""
    assert web.requests == [("HEAD", "https://example.com/a")]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("https://ex.com", True),
        ("HTTPS://ex.com", True),
        ("Http://ex.com", True),
        ("ex.com/a", False),
        ("/tmp/a.md", False),
        ("ftp://ex.com", False),
    ],
)
def test_is_url(source, expected):
    assert is_url(source) is expected


def test_strip_cache_prefix():
    assert strip_cache_prefix("doc_0123456789ab_notes.md") == "notes.md"
    assert strip_cache_prefix("doc_notes.md") == "doc_notes.md"


# --- the host requests will actually connect to --------------------------------


@pytest.mark.parametrize(
    ("url", "target"),
    [
        ("HTTPS://Ex.COM/a", ("https://ex.com/a", "ex.com", 443)),
        ("http://[::1]:8080/x", ("http://[::1]:8080/x", "::1", 8080)),
        ("https://bücher.example/a", ("https://xn--bcher-kva.example/a", "xn--bcher-kva.example", 443)),
        ("http://a@b@evil.example/", ("http://a%40b@evil.example/", "evil.example", 80)),
    ],
)
def test_connect_target(url, target):
    assert _connect_target(url) == target


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1\\@evil.example/",  # urlsplit: evil.example; requests: 127.0.0.1
        "http://evil.example\\.127.0.0.1/",
        "http:///nohost",
    ],
)
def test_connect_target_refuses_ambiguous_hosts(url):
    with pytest.raises(ToolError) as err:
        _connect_target(url)
    assert err.value.code == INVALID


def test_backslash_userinfo_is_refused_before_any_request(web):
    web.host("evil.example", "93.184.216.34")
    with pytest.raises(ToolError) as err:
        fetch("http://127.0.0.1\\@evil.example/")
    assert err.value.code == INVALID
    assert web.requests == []


def test_backslash_userinfo_in_a_redirect_is_refused(web):
    web.host("example.com", "93.184.216.34")
    web.host("evil.example", "93.184.216.34")
    web.redirect("https://example.com/a", "http://127.0.0.1\\@evil.example/")
    with pytest.raises(ToolError) as err:
        fetch("https://example.com/a")
    assert err.value.code == INVALID
    assert web.requests == [("GET", "https://example.com/a")]


def test_the_prepared_url_is_what_gets_sent(web):
    web.host("ex.com", "93.184.216.34")
    web.page("https://ex.com/a%20b", b"ok")
    assert fetch("HTTPS://Ex.COM/a b").body == b"ok"
    assert web.requests == [("GET", "https://ex.com/a%20b")]


def test_redirect_location_is_decoded_like_requests_does(web):
    web.host("example.com", "93.184.216.34")
    # HTTP headers arrive latin-1 decoded; the server meant UTF-8 "/café".
    web.redirect("https://example.com/a", "/café".encode().decode("latin-1"))
    web.page("https://example.com/caf%C3%A9", b"ok")
    assert fetch("https://example.com/a").body == b"ok"


@pytest.mark.parametrize(
    "url, clean",
    [
        ("https://e.com/a?gi=0a1b2c3d4e5f", "https://e.com/a"),
        ("https://e.com/a?id=7&utm_source=x&b=%20c+d#part", "https://e.com/a?id=7&b=%20c+d#part"),
        ("https://e.com/a?source=rss----abc---4&fbclid=x", "https://e.com/a"),
        ("https://e.com/a?gi=guitars&source=web", "https://e.com/a?gi=guitars&source=web"),
        ("https://youtu.be/abc?si=XyZ&t=42", "https://youtu.be/abc?t=42"),
        ("https://www.youtube.com/watch?v=abc&feature=shared&pp=x", "https://www.youtube.com/watch?v=abc"),
        ("https://notyoutube.com/a?si=1&t=2", "https://notyoutube.com/a?si=1&t=2"),
        ("https://x.com/u/status/1?s=20&t=ab", "https://x.com/u/status/1"),
        ("https://e.com/a?", "https://e.com/a?"),
        ("https://e.com/a#x?utm_source=y", "https://e.com/a#x?utm_source=y"),
    ],
)
def test_without_tracking(url, clean):
    from second_brain.common import without_tracking

    assert without_tracking(url) == clean


@pytest.mark.parametrize(
    "text, clean",
    [
        ("see [a](https://e.com/a?utm_source=x), ok", "see [a](https://e.com/a), ok"),
        ("read https://e.com/a?id=1&utm_source=x.\nsource_url: \"https://e.com/b?fbclid=1\"\n",
         "read https://e.com/a?id=1.\nsource_url: \"https://e.com/b\"\n"),
        ("<https://e.com/T_(x)?gclid=1> utm_source=x", "<https://e.com/T_(x)> utm_source=x"),
        ("no links\r\n", "no links\r\n"),
    ],
)  # fmt: skip
def test_clean_links(text, clean):
    from second_brain.common import clean_links

    assert clean_links(text) == clean and clean_links(clean) == clean
