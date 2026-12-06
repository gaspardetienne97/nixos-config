import json
from pathlib import Path

import pytest
import requests

from second_brain.common import (
    Fetched,
    ToolError,
    _declared_encoding,
    config,
    content_type,
    run_cli,
)


def test_config_reads_env(monkeypatch):
    monkeypatch.setenv("SB_VAULT_DIR", "/v")
    monkeypatch.setenv("SB_STATE_DIR", "/s")
    cfg = config()
    assert str(cfg.git_dir) == "/s/vault.git"
    assert str(cfg.scan_request) == "/s/nextcloud-scan-request"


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


def test_fetched_text_defaults_to_utf8():
    f = Fetched(body="café".encode(), content_type="text/html", final_url="u", encoding=None)
    assert f.text() == "café"


def test_fetched_text_bogus_encoding_falls_back_to_utf8():
    f = Fetched(body="café".encode(), content_type="text/html", final_url="u", encoding="x-bogus")
    assert f.text() == "café"


def test_fetched_text_honours_declared_latin1():
    f = Fetched(
        body="café".encode("latin-1"), content_type="text/html", final_url="u", encoding="iso-8859-1"
    )
    assert f.text() == "café"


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


class _FakeResp:
    def __init__(self, ok, ctype):
        self.ok = ok
        self.headers = {"Content-Type": ctype}


def test_content_type_ignores_error_responses(monkeypatch):
    monkeypatch.setattr(requests, "head", lambda *a, **k: _FakeResp(False, "text/html"))
    assert content_type("https://example.com/x.pdf") == ""


def test_content_type_returns_ok_type(monkeypatch):
    monkeypatch.setattr(requests, "head", lambda *a, **k: _FakeResp(True, "Application/PDF"))
    assert content_type("https://example.com/x.pdf") == "application/pdf"
