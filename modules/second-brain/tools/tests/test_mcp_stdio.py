import asyncio
import io
import json

import httpx2

from second_brain import mcp_stdio


def test_bridge_relays_sse_and_json_and_keeps_the_session(monkeypatch):
    seen = []

    def handler(request):
        msg = json.loads(request.content)
        seen.append((msg.get("method"), request.headers.get("mcp-session-id"), request.headers.get("mcp-protocol-version")))
        if msg["method"] == "initialize":
            body = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2026-01-01"}}) + "\n\n"
            return httpx2.Response(200, headers={"content-type": "text/event-stream", "mcp-session-id": "s1"}, text=body)
        if "id" not in msg:
            return httpx2.Response(202)
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": []}})

    bridge = mcp_stdio.Bridge("/nonexistent.sock")
    bridge.http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]
    monkeypatch.setattr(mcp_stdio.sys, "stdin", io.StringIO("\n".join(lines) + "\n"))
    out = io.StringIO()
    monkeypatch.setattr(mcp_stdio.sys, "stdout", out)
    asyncio.run(bridge.run())

    replies = {m["id"]: m for m in map(json.loads, out.getvalue().splitlines())}
    assert replies[1]["result"]["protocolVersion"] == "2026-01-01"
    assert replies[2]["result"] == {"tools": []}
    assert seen[0] == ("initialize", None, None)
    assert ("tools/list", "s1", "2026-01-01") in seen  # later calls carry the session and version


def test_unreachable_server_answers_the_request_with_an_error(monkeypatch):
    def handler(request):
        raise httpx2.ConnectError("no socket")

    bridge = mcp_stdio.Bridge("/nonexistent.sock")
    bridge.http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(mcp_stdio.sys, "stdin", io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "initialize"}) + "\n"))
    out = io.StringIO()
    monkeypatch.setattr(mcp_stdio.sys, "stdout", out)
    asyncio.run(bridge.run())
    reply = json.loads(out.getvalue())
    assert reply["id"] == 7 and "sba-mcp unreachable" in reply["error"]["message"]


def test_a_restarted_server_gets_a_new_session_and_the_call_is_retried(monkeypatch):
    sessions = {"s1"}  # what the server knows; the restart forgets s1
    seen = []

    def handler(request):
        msg = json.loads(request.content)
        sid = request.headers.get("mcp-session-id")
        seen.append((msg.get("method"), sid))
        if msg["method"] == "initialize":
            new = "s2" if seen.count(("initialize", None)) > 1 else "s1"
            sessions.add(new)
            return httpx2.Response(200, headers={"mcp-session-id": new},
                                   json={"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "v"}})
        if sid not in sessions:
            return httpx2.Response(404, json={"error": {"message": "Session not found"}})
        if "id" not in msg:
            return httpx2.Response(202)
        if msg["method"] == "tools/list" and sid == "s1":
            sessions.discard("s1")  # the server restarts after the first call
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"sid": sid}})

    bridge = mcp_stdio.Bridge("/nonexistent.sock")
    bridge.http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ]

    async def go():
        for line in lines:
            await bridge.forward(line)
        await bridge.forward(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call"}))

    out = io.StringIO()
    monkeypatch.setattr(mcp_stdio.sys, "stdout", out)
    asyncio.run(go())
    replies = {m["id"]: m for m in map(json.loads, out.getvalue().splitlines())}
    assert replies[2]["result"] == {"sid": "s1"}
    assert replies[3]["result"] == {"sid": "s2"}  # retried on the new session
    assert len(replies) == 3  # the quiet re-initialize sent nothing to the client
