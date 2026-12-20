"""stdio <-> sba-mcp's Unix socket, for the owner's agents on the server itself
(Claude Code, Codex): they speak MCP over stdio, sba-mcp serves Streamable HTTP
on a socket. Each JSON-RPC line from stdin is POSTed; the reply (JSON or an
SSE stream) goes back to stdout, one message per line. No sign-in: whoever
can open the socket is the owner (sba-owner-mcp.socket is the owner's, 0600).
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

URL = "http://localhost/mcp"
TIMEOUT = 300  # captures and imports can take a while


class Bridge:
    def __init__(self, sock: str):
        import httpx2

        self.http = httpx2.AsyncClient(transport=httpx2.AsyncHTTPTransport(uds=sock), timeout=TIMEOUT)
        self.session: str | None = None
        self.protocol: str | None = None
        self.out = asyncio.Lock()
        self.ready = asyncio.Event()  # later requests wait for initialize's session id

    async def emit(self, msg: Any) -> None:
        async with self.out:
            sys.stdout.write(json.dumps(msg, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    async def forward(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            return
        first = isinstance(msg, dict) and msg.get("method") == "initialize"
        if not first:
            await self.ready.wait()
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        try:
            async with self.http.stream("POST", URL, content=line, headers=headers) as r:
                if sid := r.headers.get("mcp-session-id"):
                    self.session = sid
                if r.status_code == 202:
                    return
                ctype = r.headers.get("content-type", "")
                if r.status_code >= 400:
                    raise RuntimeError(f"HTTP {r.status_code}: {(await r.aread())[:300]!r}")
                if "text/event-stream" in ctype:
                    data: list[str] = []
                    async for raw in r.aiter_lines():
                        if raw.startswith("data:"):
                            data.append(raw[5:].lstrip())
                        elif raw == "" and data:
                            await self.reply(json.loads("\n".join(data)), first)
                            data = []
                    if data:
                        await self.reply(json.loads("\n".join(data)), first)
                else:
                    await self.reply(json.loads(await r.aread()), first)
        except Exception as err:  # report it to the client instead of hanging it
            if isinstance(msg, dict) and "id" in msg:
                await self.emit({"jsonrpc": "2.0", "id": msg["id"],
                                 "error": {"code": -32603, "message": f"sba-mcp unreachable: {err}"}})  # fmt: skip
        finally:
            if first:
                self.ready.set()

    async def reply(self, msg: Any, first: bool) -> None:
        if first and isinstance(msg, dict):
            self.protocol = (msg.get("result") or {}).get("protocolVersion") or self.protocol
        await self.emit(msg)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        tasks: set[asyncio.Task[None]] = set()
        while line := await loop.run_in_executor(None, sys.stdin.readline):
            if line.strip():
                task = asyncio.create_task(self.forward(line.strip()))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.http.aclose()


def main() -> None:
    import os

    sock = os.environ.get("SB_MCP_OWNER_SOCKET", "/run/sba/owner-mcp.sock")
    asyncio.run(Bridge(sock).run())
