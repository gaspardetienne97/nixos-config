"""Read a page through FlareSolverr's real browser, for sites that answer plain
requests with a bot check (Medium and others behind Cloudflare). It sees what
any visitor without an account sees: no logins, no paywalled text."""

from __future__ import annotations

import requests

from . import common
from .common import Fetched, ToolError

MAX_WAIT = 60  # seconds the browser gets to pass the check
# Answers a bot check hides behind; a 404 or 410 is the page's own.
BLOCKED = {403, 429, 503}


def fetch(solver_url: str, url: str) -> Fetched:
    common.require_public_url(url)
    try:
        r = requests.post(f"{solver_url}/v1", timeout=MAX_WAIT + 30, allow_redirects=False,
                          json={"cmd": "request.get", "url": url, "maxTimeout": MAX_WAIT * 1000})  # fmt: skip
        body = r.json()
    except (requests.RequestException, ValueError) as err:
        raise ToolError(f"the browser helper did not answer: {type(err).__name__}") from err
    page = body.get("solution") if isinstance(body, dict) else None
    if not page or body.get("status") != "ok":
        raise ToolError("the site's bot check could not be passed")
    if page.get("status") != 200:
        raise ToolError(f"the site refused the browser too: HTTP {page.get('status')}")
    common.require_public_url(page["url"])  # where it ended up, after redirects
    html = (page.get("response") or "").encode("utf-8", errors="replace")
    if len(html) > common.MAX_DOWNLOAD_BYTES:
        raise ToolError("the page is too large")
    return Fetched(body=html, content_type="text/html", final_url=page["url"], encoding="utf-8")
