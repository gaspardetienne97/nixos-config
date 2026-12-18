import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler

import pytest

from second_brain import embed
from second_brain.common import ToolError


class _UnixHTTP(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def serve(path, reply, status=200):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = json.dumps(reply(body)).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

        def address_string(self):
            return "unix"

    srv = _UnixHTTP(str(path), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_embed_prefixes_and_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(embed, "BATCH", 2)
    seen = []
    srv = serve(tmp_path / "o.sock", lambda b: (seen.append(b), {"embeddings": [[1.0, 0.0]] * len(b["input"])})[1])
    e = embed.Embedder(tmp_path / "o.sock", "nomic-embed-text")
    out = e.documents(["a", "b", "c"])
    q = e.query("x")
    srv.shutdown()
    assert out == [[1.0, 0.0]] * 3 and q == [1.0, 0.0]
    assert seen[0] == {"model": "nomic-embed-text", "input": ["search_document: a", "search_document: b"]}
    assert [s["input"] for s in seen[1:]] == [["search_document: c"], ["search_query: x"]]


def test_missing_socket_is_a_tool_error(tmp_path):
    with pytest.raises(ToolError):
        embed.Embedder(tmp_path / "none.sock", "m").query("x")


def test_an_error_reply_is_a_tool_error(tmp_path):
    srv = serve(tmp_path / "e.sock", lambda b: {"error": "model not found"}, status=404)
    with pytest.raises(ToolError) as err:
        embed.Embedder(tmp_path / "e.sock", "m").query("x")
    srv.shutdown()
    assert "404" in str(err.value) and "model not found" in str(err.value)


def test_a_short_reply_is_a_tool_error(tmp_path):
    srv = serve(tmp_path / "s.sock", lambda b: {"embeddings": []})
    with pytest.raises(ToolError):
        embed.Embedder(tmp_path / "s.sock", "m").documents(["a"])
    srv.shutdown()


def test_from_config(cfg, tmp_path):
    import dataclasses

    assert embed.from_config(cfg) is None
    e = embed.from_config(dataclasses.replace(cfg, ollama_socket=tmp_path / "o.sock", embed_model="m"))
    assert (e.sock, e.model) == (tmp_path / "o.sock", "m")
