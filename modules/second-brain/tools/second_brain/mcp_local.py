"""Call sba-mcp's local Unix socket without exposing its Nextcloud credential to Hermes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from .common import ToolError

TIMEOUT = 60
# A recipe import may wait on Tandoor's AI (180 s) or the browser helper (90 s).
SLOW = {"recipes_import": 230, "recipes_edit": 180}


async def _call(sock: Path, tool: str, args: dict[str, Any], timeout: int) -> Any:
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    http = httpx2.AsyncClient(transport=httpx2.AsyncHTTPTransport(uds=str(sock)), timeout=timeout)
    async with http, Client(streamable_http_client("http://localhost/mcp", http_client=http)) as c:
        r = await c.call_tool(tool, args)
    if r.is_error:
        raise ToolError(" ".join(getattr(x, "text", "") for x in r.content).strip() or f"{tool} failed")
    data = r.structured_content
    return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data


def call(sock: Path | None, tool: str, args: dict[str, Any]) -> Any:
    if sock is None:
        raise ToolError("SB_MCP_SOCKET is not set: Nextcloud tools go through sba-mcp")
    timeout = SLOW.get(tool, TIMEOUT)
    try:
        return asyncio.run(asyncio.wait_for(_call(sock, tool, args, timeout), timeout + 5))
    except ToolError:
        raise
    except (OSError, TimeoutError) as err:
        raise ToolError(f"sba-mcp is not reachable on {sock}: {err}") from err
    except BaseExceptionGroup as group:  # the transport's task group: report the first cause
        leaf: BaseException = group
        while isinstance(leaf, BaseExceptionGroup):
            leaf = leaf.exceptions[0]
        raise ToolError(f"sba-mcp call failed: {type(leaf).__name__}: {leaf}") from group
