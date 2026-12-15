import json
import os
import socket
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from second_brain import stt, stt_client
from second_brain.captions import Cue
from second_brain.common import ToolError


@pytest.fixture
def server(cfg):
    """A one-shot fake service on a short socket path (AF_UNIX paths max out at 108 bytes)."""
    d = tempfile.mkdtemp(prefix="sb")
    path = Path(d) / "s"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(1)
    seen = {}
    state = {
        "reply": b'{"ok": true, "engine": "e", "device": "cpu", "language": "en", "seconds": 1.0, "cues": [[0.5, "hi"]]}\n',
        "refuse_early": False,
    }

    def run():
        conn, _ = srv.accept()
        with conn:
            data = b""
            while chunk := conn.recv(65536):
                data += chunk
                if state["refuse_early"] and b"\n" in data:
                    break  # like stt_server: reply and close without reading the audio
            head, _, audio = data.partition(b"\n")
            seen["header"], seen["audio"] = stt.decode_header(head + b"\n"), audio
            if state["reply"] is not None:
                conn.sendall(state["reply"])

    t = threading.Thread(target=run, daemon=True)
    t.start()
    yield replace(cfg, stt_socket=path), seen, state
    srv.close()
    t.join(timeout=5)
    os.unlink(path)
    os.rmdir(d)


def _audio(tmp_path, size=300000):
    p = tmp_path / "a.ogg"
    p.write_bytes(b"OGG" * (size // 3))  # several sendall chunks
    return p


def test_round_trip(server, tmp_path):
    cfg, seen, _ = server
    reply = stt_client.transcribe(cfg, _audio(tmp_path), "en-GB")
    assert seen["header"] == stt.Header(language="en", max_seconds=cfg.whisper_max_seconds)
    assert seen["audio"] == b"OGG" * 100000
    assert stt_client.cues(reply) == [Cue(0.5, "hi")]


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (b'{"ok": false, "error": "unusable", "detail": "mostly repeated text"}\n', "unusable transcript (mostly repeated text)"),
        (b'{"ok": false, "error": "too_long", "detail": "audio is over the 45-min cap"}\n', "audio is over the 45-min cap"),
        (b'{"ok": false, "error": "internal", "detail": "RuntimeError: x"}\n', "transcription failed: internal: RuntimeError: x"),
        (b"", "stopped without a reply"),
        (b"not json\n", "unreadable reply"),
    ],
)
def test_failures(server, tmp_path, reply, words):
    cfg, _, state = server
    state["reply"] = reply if reply else None
    with pytest.raises(ToolError) as e:
        stt_client.transcribe(cfg, _audio(tmp_path), None)
    assert words in str(e.value) and e.value.code == 1
    # Only a verdict on the audio itself is final; a broken service may do better elsewhere.
    assert isinstance(e.value, stt_client.Refused) == (b'"unusable"' in reply or b'"too_long"' in reply)


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (
            json.dumps({"ok": False, "error": "bad_request", "detail": "audio is over 1024 MB"}).encode() + b"\n",
            "transcription failed: bad_request: audio is over 1024 MB",
        ),
        (None, "transcription service failed ("),
    ],
)
def test_early_refusal_reports_the_servers_reply(server, tmp_path, reply, words):
    """The server replies and closes before reading the audio: the client's send breaks."""
    cfg, _, state = server
    state["refuse_early"], state["reply"] = True, reply
    with pytest.raises(ToolError) as e:
        stt_client.transcribe(cfg, _audio(tmp_path, size=32 * 1024 * 1024), None)
    assert words in str(e.value) and e.value.code == 1


def test_service_down(cfg, tmp_path):
    with pytest.raises(ToolError) as e:
        stt_client.transcribe(cfg, _audio(tmp_path), None)
    assert "transcription service unavailable" in str(e.value)
