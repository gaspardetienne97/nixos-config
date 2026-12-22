"""Deal watches: find listings for things the owner wants, keep every listing
and its price history, and report only what is new (a listing under a price
threshold, an exceptional deal, a drop below a threshold or a further drop).

The code decides what is worth a notification, so Hermes cannot repeat one:
a listing is reported at most once per threshold level, and again only after
a meaningful further drop. Hermes does the judgement around it: turning a
request into a watch, finding retailer pages with web search (`add_url`),
checking qualifying listings, and writing the alert.

Sources: Reverb's public API (no key), and pages Hermes found, checked here
against the page's own structured data (schema.org Product offers). A page
whose price cannot be read stays unverified and is never reported as a deal.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import lxml.html
import requests

from . import common
from .common import INVALID, Config, ToolError

REVERB = "https://api.reverb.com/api"
REVERB_HEADERS = {"Accept-Version": "3.0", "Accept": "application/hal+json", "User-Agent": common.USER_AGENT}
REVERB_PAGE = 50
DETAIL_MAX = 15  # listing lookups per run (location, seller feedback, sold or ended)
RECHECK_MAX = 30  # web pages re-read per run
PAGE_MAX_BYTES = 6 * 2**20
DEFAULT_TIMES = ("08:00", "19:00")
DEFAULT_ZONE = "America/New_York"
DEFAULT_EXCLUDE = ("parts only", "for parts", "not working", "case only", "body only", "neck only")
LEVELS = {"none": 0, "good": 1, "exceptional": 2}
# Below this share of the good price a listing is likely an accessory (a case
# titled with the guitar's name), a wrong model, or a scam: reported with a
# `check` for Hermes, who marks it not_item or suspicious when it is.
TOO_CHEAP = 0.45
CHECK = ("far below the usual price: make sure it is the item itself (not a case, part or accessory) "
         "and that the seller is genuine before reporting it")
ACTIVE = "active"
MARKS = ("suspicious", "not_item", "verified", "sold", "ended", "removed")


# ---- storage -------------------------------------------------------------

SCHEMA = """
create table if not exists watches (
  id text primary key, spec text not null, active integer not null default 1,
  created text not null, last_run text
);
create table if not exists listings (
  key text not null, watch text not null, item text not null, source text not null,
  url text not null, data text not null, total real, status text not null,
  verified integer not null, first_seen text not null, last_checked text not null,
  notified_level integer not null default 0, notified_total real, duplicate_of text,
  primary key (watch, key)
);
create table if not exists prices (
  watch text not null, key text not null, at text not null, price real, shipping real, total real, status text not null
);
create table if not exists runs (
  watch text not null, at text not null, source text not null, item text,
  ok integer not null, results integer, error text
);
create index if not exists listings_watch on listings (watch, item);
create index if not exists prices_key on prices (watch, key, at);
"""


def _db(cfg: Config) -> sqlite3.Connection:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.state_dir / "deals.sqlite", timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---- watch specs ---------------------------------------------------------


def _money(value: Any, what: str) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ToolError(f"{what} must be a number of dollars.", code=INVALID) from None
    if out < 0:
        raise ToolError(f"{what} cannot be negative.", code=INVALID)
    return out


def _clean_spec(spec: Any) -> dict[str, Any]:
    """Check and normalize a watch: what to look for, the prices, where, when."""
    if not isinstance(spec, dict):
        raise ToolError("A watch is a JSON object.", code=INVALID)
    name = str(spec.get("name") or "").strip()
    if not name:
        raise ToolError("A watch needs a name.", code=INVALID)
    items = spec.get("items")
    if not isinstance(items, list) or not items:
        raise ToolError("A watch needs at least one item to look for.", code=INVALID)
    good_pct = _money(spec.get("good_discount_pct"), "good_discount_pct")
    exc_pct = _money(spec.get("exceptional_discount_pct"), "exceptional_discount_pct")
    clean_items = []
    for raw in items:
        if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
            raise ToolError("Each item needs a name.", code=INVALID)
        item = {
            "name": str(raw["name"]).strip(),
            "query": str(raw.get("query") or raw["name"]).strip(),
            "good": _money(raw.get("good"), f"{raw['name']}: good"),
            "exceptional": _money(raw.get("exceptional"), f"{raw['name']}: exceptional"),
            "retail": _money(raw.get("retail"), f"{raw['name']}: retail"),
            "must": [str(w).lower() for w in raw.get("must") or []],
            "exclude": [str(w).lower() for w in raw.get("exclude") or []],
            "priority": bool(raw.get("priority")),
        }
        # A percentage off the new price stands in for a missing dollar threshold.
        if item["retail"] is not None:
            if item["good"] is None and good_pct is not None:
                item["good"] = round(item["retail"] * (1 - good_pct / 100), 2)
            if item["exceptional"] is None and exc_pct is not None:
                item["exceptional"] = round(item["retail"] * (1 - exc_pct / 100), 2)
        if item["good"] is None and item["exceptional"] is None:
            raise ToolError(f"{item['name']}: give a good price, or a retail price and a discount.", code=INVALID)
        clean_items.append(item)
    names = [i["name"].lower() for i in clean_items]
    if len(set(names)) != len(names):
        raise ToolError("Item names must be different.", code=INVALID)
    times = [str(t) for t in spec.get("times") or DEFAULT_TIMES]
    for t in times:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise ToolError(f"Check times are HH:MM, not {t!r}.", code=INVALID)
    zone = str(spec.get("timezone") or DEFAULT_ZONE)
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ToolError(f"Unknown time zone {zone!r}.", code=INVALID) from None
    sources = [str(s) for s in spec.get("sources") or ["reverb", "web"]]
    if unknown := set(sources) - {"reverb", "web"}:
        raise ToolError(f"Unknown sources: {', '.join(sorted(unknown))} (reverb, web).", code=INVALID)
    drop = _money(spec.get("min_further_drop_pct", 5), "min_further_drop_pct")
    return {
        "name": name,
        "items": clean_items,
        "good_discount_pct": good_pct,
        "exceptional_discount_pct": exc_pct,
        "sources": sources,
        "ship_to": str(spec.get("ship_to") or "US_CON"),
        "ship_to_zip": str(spec.get("ship_to_zip") or ""),
        "pickup_states": [str(s).upper() for s in spec.get("pickup_states") or []],
        "pickup_note": str(spec.get("pickup_note") or ""),
        "exclude": [str(w).lower() for w in spec.get("exclude") or DEFAULT_EXCLUDE],
        "times": sorted(set(times)),
        "timezone": zone,
        "min_further_drop_pct": drop,
        "notes": str(spec.get("notes") or ""),
    }


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "watch"


def create(cfg: Config, spec: Any, now: datetime) -> dict[str, Any]:
    clean = _clean_spec(spec)
    with _db(cfg) as con:
        base = wid = _slug(clean["name"])
        n = 2
        while con.execute("select 1 from watches where id = ?", (wid,)).fetchone():
            wid, n = f"{base}-{n}", n + 1
        con.execute("insert into watches (id, spec, created) values (?, ?, ?)", (wid, json.dumps(clean), _iso(now)))
    return {"id": wid, "created": True, **_describe(clean)}


def _row(con: sqlite3.Connection, wid: str) -> sqlite3.Row:
    row = con.execute("select * from watches where id = ?", (wid,)).fetchone()
    if row is None:
        raise ToolError(f"No deal watch {wid!r}; see sba-deals list.", code=INVALID)
    return row


def update(cfg: Config, wid: str, spec: Any) -> dict[str, Any]:
    clean = _clean_spec(spec)
    with _db(cfg) as con:
        _row(con, wid)
        con.execute("update watches set spec = ? where id = ?", (json.dumps(clean), wid))
    return {"id": wid, "updated": True, **_describe(clean)}


def set_active(cfg: Config, wid: str, active: bool) -> dict[str, Any]:
    with _db(cfg) as con:
        _row(con, wid)
        con.execute("update watches set active = ? where id = ?", (int(active), wid))
    return {"id": wid, "active": active}


def _describe(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": spec["name"],
        "items": [{k: i[k] for k in ("name", "good", "exceptional", "retail") if i[k] is not None} for i in spec["items"]],
        "sources": spec["sources"],
        "times": spec["times"],
        "timezone": spec["timezone"],
    }


def listing_watches(cfg: Config) -> list[dict[str, Any]]:
    with _db(cfg) as con:
        rows = con.execute("select * from watches order by created").fetchall()
        out = []
        for r in rows:
            counts = con.execute(
                "select count(*), sum(status = 'active') from listings where watch = ?", (r["id"],)
            ).fetchone()
            out.append({
                "id": r["id"], "active": bool(r["active"]), "last_run": r["last_run"],
                "listings": counts[0], "active_listings": counts[1] or 0, **_describe(json.loads(r["spec"])),
            })  # fmt: skip
    return out


def show(cfg: Config, wid: str) -> dict[str, Any]:
    with _db(cfg) as con:
        r = _row(con, wid)
        return {"id": wid, "active": bool(r["active"]), "last_run": r["last_run"], "spec": json.loads(r["spec"])}


# ---- schedule ------------------------------------------------------------


def _last_slot(spec: dict[str, Any], now: datetime) -> datetime:
    """The most recent scheduled check time at or before `now`."""
    zone = ZoneInfo(spec["timezone"])
    local = now.astimezone(zone)
    best = None
    for days in (0, 1):
        day = (local - timedelta(days=days)).date()
        for t in spec["times"]:
            h, m = map(int, t.split(":"))
            slot = datetime(day.year, day.month, day.day, h, m, tzinfo=zone)
            if slot <= local and (best is None or slot > best):
                best = slot
    assert best is not None
    return best


def slots(cfg: Config, now: datetime) -> str:
    """One line per active watch with its latest check time: Hermes' monitor
    script. The text changes only when a check time passes, which wakes the job."""
    with _db(cfg) as con:
        rows = con.execute("select id, spec from watches where active = 1 order by id").fetchall()
    return "\n".join(f"{r['id']} {_iso(_last_slot(json.loads(r['spec']), now))}" for r in rows)


def due(cfg: Config, now: datetime) -> list[str]:
    with _db(cfg) as con:
        rows = con.execute("select id, spec, last_run from watches where active = 1 order by id").fetchall()
    return [
        r["id"] for r in rows
        if not r["last_run"] or datetime.fromisoformat(r["last_run"]) < _last_slot(json.loads(r["spec"]), now)
    ]  # fmt: skip


# ---- matching and thresholds ---------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _matches(spec: dict[str, Any], item: dict[str, Any], title: str) -> bool:
    """Every query word (or `must` word) is in the title, and no excluded phrase."""
    flat = _norm(title)
    squashed = flat.replace(" ", "")
    words = item["must"] or _norm(item["query"]).split()
    if not all(_norm(w).replace(" ", "") in squashed for w in words):
        return False
    return not any(_norm(x) and f" {_norm(x)} " in f" {flat} " for x in item["exclude"] + spec["exclude"])


def _which_item(spec: dict[str, Any], title: str) -> dict[str, Any] | None:
    hits = [i for i in spec["items"] if _matches(spec, i, title)]
    # The most specific query wins (TOD100FMN over TOD100 when both match).
    return max(hits, key=lambda i: len(_norm(i["query"]))) if hits else None


def _level(item: dict[str, Any], total: float | None) -> int:
    if total is None:
        return 0
    if item["exceptional"] is not None and total <= item["exceptional"]:
        return LEVELS["exceptional"]
    if item["good"] is not None and total <= item["good"]:
        return LEVELS["good"]
    return 0


# ---- observations --------------------------------------------------------


def _record(con: sqlite3.Connection, wid: str, spec: dict[str, Any], item: dict[str, Any],
            obs: dict[str, Any], now: datetime) -> dict[str, Any] | None:  # fmt: skip
    """Store one observation of a listing; return the event to report, if any.

    obs: key, source, url, title, price, shipping (None when unknown), status,
    verified, and any details (photos, condition, seller, location...).
    """
    at = _iso(now)
    price, shipping = obs.get("price"), obs.get("shipping")
    total = None if price is None else round(price + (shipping or 0), 2)
    old = con.execute("select * from listings where key = ? and watch = ?", (obs["key"], wid)).fetchone()
    if old is None:
        dup = _duplicate(con, wid, item, obs, total)
        con.execute(
            "insert into listings (key, watch, item, source, url, data, total, status, verified, first_seen,"
            " last_checked, duplicate_of) values (?,?,?,?,?,?,?,?,?,?,?,?)",
            (obs["key"], wid, item["name"], obs["source"], obs["url"], json.dumps(obs), total, obs["status"],
             int(obs["verified"]), at, at, dup),
        )  # fmt: skip
        con.execute("insert into prices values (?,?,?,?,?,?,?)", (wid, obs["key"], at, price, shipping, total, obs["status"]))
        notified_level, notified_total, first = 0, None, True
        if dup:
            return None
    else:
        if old["status"] in ("suspicious", "not_item"):  # Hermes' finding stands until it says otherwise
            obs = {**obs, "status": old["status"], "verified": False}
        data = {**json.loads(old["data"]), **{k: v for k, v in obs.items() if v not in (None, [], "")}}
        con.execute(
            "update listings set data = ?, total = ?, status = ?, verified = ?, last_checked = ?, item = ? where watch = ? and key = ?",
            (json.dumps(data), total, obs["status"], int(obs["verified"]), at, item["name"], wid, obs["key"]),
        )
        last = con.execute("select price, shipping, status from prices where watch = ? and key = ? order by at desc, rowid desc limit 1",
                           (wid, obs["key"])).fetchone()  # fmt: skip
        if last is None or (last["price"], last["shipping"], last["status"]) != (price, shipping, obs["status"]):
            con.execute("insert into prices values (?,?,?,?,?,?,?)", (wid, obs["key"], at, price, shipping, total, obs["status"]))
        notified_level, notified_total, first = old["notified_level"], old["notified_total"], False
        if old["duplicate_of"]:
            return None

    if obs["status"] != ACTIVE or not obs["verified"]:
        return None
    level = _level(item, total)
    if level == 0:
        return None
    if level > notified_level:
        kind = ("new_exceptional" if level == 2 else "new_deal") if first else (
            "now_exceptional" if level == 2 else "now_below_threshold")
    elif notified_total and total <= notified_total * (1 - spec["min_further_drop_pct"] / 100):
        kind = "further_drop"
    else:
        return None
    con.execute("update listings set notified_level = ?, notified_total = ? where watch = ? and key = ?",
                (max(level, notified_level), total, wid, obs["key"]))  # fmt: skip
    floor = TOO_CHEAP * (item["good"] or item["exceptional"] or 0)
    return {"kind": kind, "item": item["name"], "previous_notified_total": notified_total,
            **({"check": CHECK} if total < floor else {}), **_listing(con, wid, obs["key"], item)}  # fmt: skip


def _duplicate(con: sqlite3.Connection, wid: str, item: dict[str, Any], obs: dict[str, Any],
               total: float | None) -> str | None:  # fmt: skip
    """A cross-post: the same seller and item at (nearly) the same delivered price,
    or the same title and price. Kept, but never reported twice."""
    if total is None:
        return None
    seller = _norm(str(obs.get("seller") or ""))
    title = _norm(str(obs.get("title") or ""))
    for r in con.execute("select key, data, total from listings where watch = ? and item = ? and duplicate_of is null"
                         " and total is not null", (wid, item["name"])):  # fmt: skip
        d = json.loads(r["data"])
        close = abs(r["total"] - total) <= max(1.0, total * 0.01)
        if close and ((seller and seller == _norm(str(d.get("seller") or ""))) or (title and title == _norm(str(d.get("title") or "")))):
            return r["key"]
    return None


def _listing(con: sqlite3.Connection, wid: str, key: str, item: dict[str, Any] | None = None) -> dict[str, Any]:
    r = con.execute("select * from listings where watch = ? and key = ?", (wid, key)).fetchone()
    d = json.loads(r["data"])
    history = [dict(h) for h in con.execute("select at, price, shipping, total, status from prices where watch = ? and key = ? order by at, rowid", (wid, key))]
    out = {
        "key": key, "source": r["source"], "url": r["url"], "status": r["status"], "verified": bool(r["verified"]),
        "first_seen": r["first_seen"], "last_checked": r["last_checked"], "total": r["total"],
        **{k: d.get(k) for k in ("title", "price", "shipping", "condition", "finish", "seller", "seller_rating",
                                 "seller_feedback", "location", "photos", "local_pickup", "description") if d.get(k) is not None},
        "shipping_known": d.get("shipping") is not None,
        "history": history,
    }  # fmt: skip
    if r["duplicate_of"]:
        out["duplicate_of"] = r["duplicate_of"]
    if item:
        out["thresholds"] = {k: item[k] for k in ("good", "exceptional", "retail") if item[k] is not None}
        if item["retail"] and r["total"] is not None:
            out["savings_pct"] = round(100 * (1 - r["total"] / item["retail"]), 1)
    return out


# ---- Reverb ----------------------------------------------------------------


def _reverb_get(path: str, **params: Any) -> dict[str, Any]:
    try:
        r = requests.get(f"{REVERB}/{path}", params=params, headers=REVERB_HEADERS, timeout=30)
    except requests.RequestException:
        raise ToolError("Reverb did not answer.") from None
    if r.status_code == 404:
        return {"state": {"slug": "removed"}}
    if r.status_code != 200:
        raise ToolError(f"Reverb returned HTTP {r.status_code}.")
    try:
        return r.json()
    except ValueError:
        raise ToolError("Reverb did not return JSON.") from None


def _amount(m: Any) -> float | None:
    try:
        return float(m["amount"]) if isinstance(m, dict) and m.get("amount") not in (None, "") else None
    except (TypeError, ValueError):
        return None


REVERB_STATUS = {"live": ACTIVE, "sold": "sold", "ended": "ended", "removed": "removed", "draft": "removed"}


def _reverb_obs(spec: dict[str, Any], li: dict[str, Any]) -> dict[str, Any] | None:
    """A Reverb listing as an observation; None when it cannot reach the owner."""
    shipping_info = li.get("shipping") or {}
    rate = next((x for x in shipping_info.get("rates") or [] if x.get("region_code") == spec["ship_to"]), None)
    rate = rate or (shipping_info.get("user_region_rate") if (shipping_info.get("user_region_rate") or {}).get(
        "region_code") == spec["ship_to"] else None)  # fmt: skip
    local = bool(shipping_info.get("local"))
    location = li.get("location") or {}
    if rate is None and not local:
        return None
    shipping = _amount((rate or {}).get("rate")) if rate else None
    if rate and rate.get("carrier_calculated"):
        shipping = None  # quoted at checkout: unknown here
    photos = [p["_links"]["full"]["href"] for p in li.get("photos") or [] if p.get("_links", {}).get("full")]
    shop = li.get("shop") or {}
    return {
        "key": f"reverb:{li['id']}",
        "source": "reverb",
        "url": ((li.get("_links") or {}).get("web") or {}).get("href") or f"https://reverb.com/item/{li['id']}",
        "title": li.get("title") or "",
        "price": _amount(li.get("price")),
        "shipping": shipping if rate else 0.0,  # pickup only: nothing to ship
        "local_pickup": local,
        "ships": rate is not None,
        "condition": (li.get("condition") or {}).get("display_name"),
        "finish": li.get("finish") or None,
        "seller": li.get("shop_name"),
        "seller_rating": shop.get("rating_percentage"),
        "seller_feedback": shop.get("feedback_count"),
        "preferred_seller": shop.get("preferred_seller"),
        "location": location.get("display_location"),
        "region": location.get("region"),
        "photos": photos[:6],
        "description": re.sub(r"\s+", " ", lxml.html.fromstring(li["description"]).text_content()).strip()[:600]
        if li.get("description") else None,
        "status": REVERB_STATUS.get((li.get("state") or {}).get("slug"), "removed"),
        "verified": True,  # Reverb's own data, and its payment protection
    }


def _pickup_ok(spec: dict[str, Any], obs: dict[str, Any]) -> bool:
    """A pickup-only listing counts only in the owner's pickup states."""
    return obs["ships"] or (bool(obs.get("region")) and obs["region"].upper() in spec["pickup_states"])


def _reverb_item(con: sqlite3.Connection, wid: str, spec: dict[str, Any], item: dict[str, Any], now: datetime,
                 budget: list[int]) -> tuple[list[dict[str, Any]], int, set[str]]:  # fmt: skip
    ceiling = max(x for x in (item["good"], item["exceptional"]) if x is not None)
    page = _reverb_get("listings", query=item["query"], per_page=REVERB_PAGE, ships_to=spec["ship_to"],
                       price_max=int(ceiling * 1.5) + 1)  # fmt: skip
    events, seen = [], set()
    results = page.get("listings") or []
    for li in results:
        if not _matches(spec, item, f"{li.get('title', '')} {li.get('model', '')}"):
            continue
        obs = _reverb_obs(spec, li)
        if obs is None:
            continue
        seen.add(obs["key"])
        known = con.execute("select data from listings where watch = ? and key = ?", (wid, obs["key"])).fetchone()
        has_detail = known is not None and json.loads(known["data"]).get("location")
        total = None if obs["price"] is None else obs["price"] + (obs["shipping"] or 0)
        # Search results lack the location and seller feedback: look those up
        # for listings that would qualify, within the run's budget.
        if _level(item, total) and not has_detail and budget[0] > 0:
            budget[0] -= 1
            obs = _reverb_obs(spec, _reverb_get(f"listings/{li['id']}")) or obs
        elif known is not None:
            d = json.loads(known["data"])
            obs.update({k: d.get(k) for k in ("location", "region", "seller_rating", "seller_feedback", "description")
                        if d.get(k) is not None})  # fmt: skip
        if not _pickup_ok(spec, obs):
            continue
        if ev := _record(con, wid, spec, item, obs, now):
            events.append(ev)
    return events, len(results), seen


def _reverb_gone(con: sqlite3.Connection, wid: str, spec: dict[str, Any], seen: set[str], now: datetime,
                 budget: list[int]) -> None:  # fmt: skip
    """Listings the search no longer shows: look up whether they sold or ended."""
    rows = con.execute("select key, item from listings where watch = ? and source = 'reverb' and status = ?"
                       " order by notified_level desc, last_checked", (wid, ACTIVE)).fetchall()  # fmt: skip
    items = {i["name"]: i for i in spec["items"]}
    for r in rows:
        if r["key"] in seen or budget[0] <= 0 or r["item"] not in items:
            continue
        budget[0] -= 1
        li = _reverb_get(f"listings/{r['key'].split(':', 1)[1]}")
        if "id" not in li:
            con.execute("update listings set status = 'removed', last_checked = ? where watch = ? and key = ?", (_iso(now), wid, r["key"]))
            con.execute("insert into prices values (?,?,?,?,?,?,?)", (wid, r["key"], _iso(now), None, None, None, "removed"))
            continue
        if obs := _reverb_obs(spec, li):
            _record(con, wid, spec, items[r["item"]], obs, now)


# ---- web pages ---------------------------------------------------------------


def _offers(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [o for n in node for o in _offers(n)]
    if not isinstance(node, dict):
        return []
    if node.get("@type") in ("AggregateOffer",) and node.get("offers"):
        return _offers(node["offers"])
    return [node]


def _products(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [p for n in node for p in _products(n)]
    if not isinstance(node, dict):
        return []
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    found = [node] if "Product" in kinds or "ProductGroup" in kinds else []
    for key in ("@graph", "mainEntity", "itemListElement", "item"):
        if key in node:
            found += _products(node[key])
    return found


def read_page(url: str) -> dict[str, Any]:
    """A product page's name, price, shipping, availability and photos, from its
    schema.org data (or Open Graph price tags). Never from search snippets."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise ToolError("Listings must be http(s) links.", code=INVALID)
    page = common.fetch(url, PAGE_MAX_BYTES)
    if page.content_type and "html" not in page.content_type:
        raise ToolError("That link is not a web page.")
    doc = lxml.html.fromstring(page.body.decode(page.encoding or "utf-8", errors="replace"))
    out: dict[str, Any] = {"url": page.final_url, "price": None, "shipping": None, "status": ACTIVE, "photos": []}
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text_content())
        except ValueError:
            continue
        for product in _products(data):
            for offer in _offers(product.get("offers")):
                price = offer.get("price") or offer.get("lowPrice")
                try:
                    price = float(str(price).replace(",", "")) if price not in (None, "") else None
                except ValueError:
                    price = None
                if price is None or (offer.get("priceCurrency") or "USD") != "USD":
                    continue
                out["price"] = price
                out["title"] = product.get("name")
                avail = str(offer.get("availability") or "")
                if avail and not re.search(r"InStock|LimitedAvailability|OnlineOnly|InStoreOnly|PreOrder", avail):
                    out["status"] = "sold" if "SoldOut" in avail or "OutOfStock" in avail else "ended"
                cond = str(offer.get("itemCondition") or "")
                if cond:
                    out["condition"] = cond.rsplit("/", 1)[-1].replace("Condition", "")
                ship = offer.get("shippingDetails")
                ship = ship[0] if isinstance(ship, list) and ship else ship
                if isinstance(ship, dict) and isinstance(ship.get("shippingRate"), dict):
                    try:
                        out["shipping"] = float(ship["shippingRate"].get("value"))
                    except (TypeError, ValueError):
                        pass
                seller = offer.get("seller")
                if isinstance(seller, dict) and seller.get("name"):
                    out["seller"] = seller["name"]
                images = product.get("image")
                images = images if isinstance(images, list) else [images] if images else []
                out["photos"] = [i if isinstance(i, str) else i.get("url") for i in images if i][:6]
                break
            if out["price"] is not None:
                break
        if out["price"] is not None:
            break
    if out["price"] is None:
        tag = doc.xpath('//meta[@property="product:price:amount" or @property="og:price:amount"]/@content')
        try:
            out["price"] = float(tag[0].replace(",", "")) if tag else None
        except ValueError:
            pass
    if not out.get("title"):
        title = doc.xpath('//meta[@property="og:title"]/@content') or doc.xpath("//title/text()")
        out["title"] = title[0].strip() if title else page.final_url
    if not out["photos"]:
        out["photos"] = doc.xpath('//meta[@property="og:image"]/@content')[:1]
    return out


def _web_key(url: str) -> str:
    parts = urlsplit(url)
    return f"web:{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}"


def add_url(cfg: Config, wid: str, url: str, now: datetime, item_name: str | None = None,
            note: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A listing Hermes found (web search) or the owner sent: read and record it."""
    url = url.strip()
    if re.match(r"https?://(www\.)?reverb\.com/item/(\d+)", url):
        return _add_reverb(cfg, wid, url, now, item_name)
    with _db(cfg) as con:
        spec = json.loads(_row(con, wid)["spec"])
        try:
            page = read_page(url)
            verified = page["price"] is not None
            error = None if verified else "no price on the page (unverified)"
        except ToolError as err:
            page, verified, error = {"url": url, "price": None, "shipping": None, "status": "unverified", "photos": []}, False, str(err)
        item = _pick_item(spec, item_name, page.get("title") or "")
        if item is None:
            return {"recorded": False, "reason": f"Does not match an item of this watch: {page.get('title')!r}."}
        host = urlsplit(page["url"]).netloc.lower().removeprefix("www.")
        obs = {"key": _web_key(url), "source": host, "url": url, "title": page.get("title") or url,
               "price": page["price"], "shipping": page["shipping"], "status": page["status"] if verified else "unverified",
               "verified": verified, "photos": page["photos"], "condition": page.get("condition"),
               "seller": page.get("seller") or host, "note": note}  # fmt: skip
        event = _record(con, wid, spec, item, obs, now)
        return {"recorded": True, "item": item["name"], **({"error": error} if error else {}),
                "listing": _listing(con, wid, obs["key"], item), **({"event": event} if event else {})}  # fmt: skip


def _pick_item(spec: dict[str, Any], name: str | None, title: str) -> dict[str, Any] | None:
    if name:
        item = next((i for i in spec["items"] if i["name"].lower() == name.strip().lower()), None)
        if item is None:
            raise ToolError(f"No item {name!r} in this watch.", code=INVALID)
        return item
    return _which_item(spec, title)


def _add_reverb(cfg: Config, wid: str, url: str, now: datetime, item_name: str | None) -> dict[str, Any]:
    lid = re.search(r"/item/(\d+)", url).group(1)  # type: ignore[union-attr]
    li = _reverb_get(f"listings/{lid}")
    with _db(cfg) as con:
        spec = json.loads(_row(con, wid)["spec"])
        if "id" not in li:
            return {"recorded": False, "reason": "Reverb no longer has that listing."}
        obs = _reverb_obs(spec, li)
        if obs is None:
            return {"recorded": False, "reason": "It does not ship to the owner and is not local."}
        item = _pick_item(spec, item_name, f"{li.get('title', '')} {li.get('model', '')}")
        if item is None:
            return {"recorded": False, "reason": f"Does not match an item of this watch: {li.get('title')!r}."}
        event = _record(con, wid, spec, item, obs, now)
        return {"recorded": True, "item": item["name"], "listing": _listing(con, wid, obs["key"], item),
                **({"event": event} if event else {})}  # fmt: skip


def mark(cfg: Config, wid: str, key: str, status: str, note: str | None) -> dict[str, Any]:
    """Hermes' finding about a listing: suspicious or not_item (kept, never reported),
    verified, or gone."""
    if status not in MARKS:
        raise ToolError(f"Status is one of {', '.join(MARKS)}.", code=INVALID)
    with _db(cfg) as con:
        r = con.execute("select * from listings where key = ? and watch = ?", (key, wid)).fetchone()
        if r is None:
            raise ToolError(f"No listing {key!r} in {wid!r}.", code=INVALID)
        data = {**json.loads(r["data"]), **({"note": note} if note else {})}
        if status == "verified":
            con.execute("update listings set verified = 1, status = ?, data = ? where watch = ? and key = ?",
                        (ACTIVE if r["status"] in ("unverified", "suspicious", "not_item") else r["status"], json.dumps(data), wid, key))  # fmt: skip
        elif status in ("suspicious", "not_item"):
            con.execute("update listings set verified = 0, status = ?, data = ? where watch = ? and key = ?",
                        (status, json.dumps(data), wid, key))  # fmt: skip
        else:
            con.execute("update listings set status = ?, data = ? where watch = ? and key = ?", (status, json.dumps(data), wid, key))
        con.execute("insert into prices values (?,?,?,?,?,?,?)", (wid, key, _iso(datetime.now(timezone.utc)), None, None, r["total"], status))
        return _listing(con, wid, key)


# ---- runs ----------------------------------------------------------------------


def run(cfg: Config, wid: str, now: datetime) -> dict[str, Any]:
    """Check one watch: search Reverb, re-read known web listings, report events."""
    with _db(cfg) as con:
        spec = json.loads(_row(con, wid)["spec"])
        events: list[dict[str, Any]] = []
        coverage: list[dict[str, Any]] = []
        budget = [DETAIL_MAX]

        def note(source: str, item: str | None, ok: bool, results: int | None = None, error: str | None = None) -> None:
            coverage.append({"source": source, **({"item": item} if item else {}), "ok": ok,
                             **({"results": results} if results is not None else {}), **({"error": error} if error else {})})  # fmt: skip
            con.execute("insert into runs values (?,?,?,?,?,?,?)", (wid, _iso(now), source, item, int(ok), results, error))

        if "reverb" in spec["sources"]:
            seen: set[str] = set()
            failed = False
            for item in spec["items"]:
                try:
                    found, n, keys = _reverb_item(con, wid, spec, item, now, budget)
                    events += found
                    seen |= keys
                    note("reverb", item["name"], True, n)
                except ToolError as err:
                    failed = True
                    note("reverb", item["name"], False, error=str(err))
            if not failed:  # a failed search says nothing about what sold
                try:
                    _reverb_gone(con, wid, spec, seen, now, budget)
                except ToolError as err:
                    note("reverb", None, False, error=f"status checks: {err}")

        items = {i["name"]: i for i in spec["items"]}
        rows = con.execute("select key, url, item, data from listings where watch = ? and source != 'reverb'"
                           " and status in ('active', 'unverified') order by notified_level desc, last_checked limit ?",
                           (wid, RECHECK_MAX)).fetchall()  # fmt: skip
        for r in rows:
            if r["item"] not in items:
                continue
            d = json.loads(r["data"])
            try:
                page = read_page(r["url"])
            except ToolError as err:
                note(d["source"], r["item"], False, error=f"{r['url']}: {err}")
                continue
            verified = page["price"] is not None
            obs = {**d, "price": page["price"], "shipping": page["shipping"] if page["shipping"] is not None else d.get("shipping"),
                   "status": page["status"] if verified else "unverified", "verified": verified,
                   "photos": page["photos"] or d.get("photos") or []}  # fmt: skip
            if ev := _record(con, wid, spec, items[r["item"]], obs, now):
                events.append(ev)
        if rows:
            note("web", None, True, len(rows))

        con.execute("update watches set last_run = ? where id = ?", (_iso(now), wid))
        priority = {i["name"] for i in spec["items"] if i["priority"]}
        events.sort(key=lambda e: (e["item"] not in priority, -LEVELS["exceptional" if "exceptional" in e["kind"] else "good"], e["total"] or 0))
        return {"id": wid, "name": spec["name"], "notes": spec["notes"], "events": events, "coverage": coverage}


def listings(cfg: Config, wid: str, include_all: bool = False, limit: int = 30) -> dict[str, Any]:
    with _db(cfg) as con:
        spec = json.loads(_row(con, wid)["spec"])
        items = {i["name"]: i for i in spec["items"]}
        where = "" if include_all else " and status = 'active' and duplicate_of is null"
        rows = con.execute(f"select key, item from listings where watch = ?{where} order by total limit ?", (wid, limit)).fetchall()
        return {"id": wid, "listings": [{"item": r["item"], **_listing(con, wid, r["key"], items.get(r["item"]))} for r in rows]}
