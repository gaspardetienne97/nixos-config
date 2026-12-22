import json
from datetime import datetime, timedelta, timezone

import pytest

from second_brain import common, deals
from second_brain.common import INVALID, ToolError

NOW = datetime(2026, 12, 21, 13, 5, tzinfo=timezone.utc)  # 08:05 in Boston

SPEC = {
    "name": "Nylon guitars",
    "items": [
        {"name": "Ibanez TOD10N", "query": "ibanez tod10n", "good": 500, "exceptional": 350, "retail": 749.99},
        {"name": "Cordoba Stage", "query": "cordoba stage", "retail": 700, "priority": True},
    ],
    "good_discount_pct": 20,
    "exceptional_discount_pct": 40,
    "pickup_states": ["MA", "RI", "FL"],
}


def _listing(lid, title, price, ship="0.00", region="KY", local=False, rates=True, state="live", shop="Gear Co"):
    return {
        "id": lid, "title": title, "model": "", "finish": "Black",
        "price": {"amount": price, "currency": "USD"},
        "condition": {"display_name": "Very Good"},
        "shipping": {"local": local, "rates": [{"region_code": "US_CON", "rate": {"amount": ship}}] if rates else []},
        "shop_name": shop, "shop": {"rating_percentage": 0.99, "feedback_count": 120},
        "location": {"region": region, "display_location": f"Somewhere, {region}"},
        "photos": [{"_links": {"full": {"href": f"https://img.example.com/{lid}.jpg"}}}],
        "state": {"slug": state}, "description": "<p>Great   guitar</p>",
        "_links": {"web": {"href": f"https://reverb.com/item/{lid}-x"}},
    }  # fmt: skip


class FakeReverb:
    def __init__(self):
        self.search: dict[str, list[dict]] = {}
        self.items: dict[int, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.fail = False

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.removeprefix(deals.REVERB + "/")
        self.calls.append((path, params or {}))
        if self.fail:
            return _Resp(503, None)
        if path == "listings":
            return _Resp(200, {"listings": self.search.get(params["query"], [])})
        lid = int(path.split("/")[1])
        return _Resp(200, self.items[lid]) if lid in self.items else _Resp(404, None)

    def put(self, query, *listings):
        self.search[query] = list(listings)
        for li in listings:
            self.items[li["id"]] = li


class _Resp:
    def __init__(self, code, body):
        self.status_code, self._body = code, body

    def json(self):
        if self._body is None:
            raise ValueError
        return self._body


@pytest.fixture
def rev(monkeypatch):
    fake = FakeReverb()
    monkeypatch.setattr(deals.requests, "get", fake.get)
    return fake


@pytest.fixture
def watch(cfg, rev):
    return deals.create(cfg, SPEC, NOW - timedelta(days=1))["id"]


def test_a_watch_is_checked_and_percentages_become_prices(cfg, watch):
    spec = deals.show(cfg, watch)["spec"]
    stage = spec["items"][1]
    assert (stage["good"], stage["exceptional"]) == (560.0, 420.0)  # 20% and 40% off $700
    assert spec["times"] == ["08:00", "19:00"] and spec["timezone"] == "America/New_York"
    for bad in ({"name": "x", "items": []}, {"name": "x", "items": [{"name": "a"}]},
                {**SPEC, "times": ["8am"]}, {**SPEC, "sources": ["facebook"]}):  # fmt: skip
        with pytest.raises(ToolError) as err:
            deals.create(cfg, bad, NOW)
        assert err.value.code == INVALID


def test_a_deal_is_reported_once_then_only_after_a_further_drop(cfg, rev, watch):
    rev.put("ibanez tod10n", _listing(1, "Ibanez TOD10N Tim Henson Black", "480.00", ship="15.00"))
    out = deals.run(cfg, watch, NOW)
    (ev,) = out["events"]
    assert (ev["kind"], ev["item"], ev["total"], ev["savings_pct"]) == ("new_deal", "Ibanez TOD10N", 495.0, 34.0)
    assert ev["location"] == "Somewhere, KY" and ev["seller_feedback"] == 120 and ev["photos"]
    assert ev["description"] == "Great guitar"
    assert {"source": "reverb", "item": "Ibanez TOD10N", "ok": True, "results": 1} in out["coverage"]

    assert deals.run(cfg, watch, NOW + timedelta(hours=11))["events"] == []  # nothing changed: silent
    rev.put("ibanez tod10n", _listing(1, "Ibanez TOD10N Tim Henson Black", "475.00", ship="15.00"))
    assert deals.run(cfg, watch, NOW + timedelta(hours=12))["events"] == []  # $5 is not meaningful
    rev.put("ibanez tod10n", _listing(1, "Ibanez TOD10N Tim Henson Black", "440.00", ship="15.00"))
    (ev,) = deals.run(cfg, watch, NOW + timedelta(hours=13))["events"]
    assert ev["kind"] == "further_drop" and ev["previous_notified_total"] == 495.0
    assert [h["total"] for h in ev["history"]] == [495.0, 490.0, 455.0]
    rev.put("ibanez tod10n", _listing(1, "Ibanez TOD10N Tim Henson Black", "330.00", ship="15.00"))
    (ev,) = deals.run(cfg, watch, NOW + timedelta(hours=14))["events"]
    assert ev["kind"] == "now_exceptional"


def test_listings_above_the_price_are_kept_and_reported_when_they_drop(cfg, rev, watch):
    rev.put("ibanez tod10n", _listing(2, "Ibanez TOD10N", "650.00"))
    assert deals.run(cfg, watch, NOW)["events"] == []
    assert deals.listings(cfg, watch)["listings"][0]["total"] == 650.0
    rev.put("ibanez tod10n", _listing(2, "Ibanez TOD10N", "499.00"))
    (ev,) = deals.run(cfg, watch, NOW + timedelta(hours=1))["events"]
    assert ev["kind"] == "now_below_threshold"


def test_other_models_parts_and_unreachable_listings_are_skipped(cfg, rev, watch):
    rev.put(
        "ibanez tod10n",
        _listing(3, "Ibanez TOD10 case only", "40.00"),
        _listing(4, "Ibanez TOD100N", "400.00"),  # tod100n does contain "tod10"... but not "tod10n"
        _listing(5, "Ibanez TOD10N pickup only", "300.00", rates=False, local=True, region="CA"),
        _listing(6, "Ibanez TOD10N local deal", "300.00", rates=False, local=True, region="RI"),
        _listing(7, "Ibanez TOD10N overseas", "300.00", rates=False),
    )
    events = deals.run(cfg, watch, NOW)["events"]
    assert [e["key"] for e in events] == ["reverb:6"]  # pickup in Rhode Island only


def test_cross_posts_are_not_reported_twice(cfg, rev, watch):
    rev.put("ibanez tod10n", _listing(8, "Ibanez TOD10N", "450.00", shop="Joe"), _listing(9, "Ibanez TOD10N black", "450.00", shop="Joe"))
    events = deals.run(cfg, watch, NOW)["events"]
    assert len(events) == 1
    everything = deals.listings(cfg, watch, include_all=True)["listings"]
    assert sorted(bool(x.get("duplicate_of")) for x in everything) == [False, True]


def test_sold_listings_are_tracked_and_a_failed_search_proves_nothing(cfg, rev, watch):
    rev.put("ibanez tod10n", _listing(10, "Ibanez TOD10N", "450.00"))
    deals.run(cfg, watch, NOW)
    rev.fail = True
    out = deals.run(cfg, watch, NOW + timedelta(hours=1))
    assert not any(c["ok"] for c in out["coverage"]) and "503" in out["coverage"][0]["error"]
    assert deals.listings(cfg, watch)["listings"][0]["status"] == "active"  # not assumed sold
    rev.fail = False
    rev.search["ibanez tod10n"] = []
    rev.items[10] = _listing(10, "Ibanez TOD10N", "450.00", state="sold")
    deals.run(cfg, watch, NOW + timedelta(hours=2))
    (gone,) = deals.listings(cfg, watch, include_all=True)["listings"]
    assert gone["status"] == "sold" and gone["history"][-1]["status"] == "sold"


def test_suspicious_listings_stay_quiet(cfg, rev, watch):
    rev.put("ibanez tod10n", _listing(11, "Ibanez TOD10N", "600.00"))
    deals.run(cfg, watch, NOW)
    deals.mark(cfg, watch, "reverb:11", "suspicious", "copied photos")
    rev.put("ibanez tod10n", _listing(11, "Ibanez TOD10N", "200.00"))
    assert deals.run(cfg, watch, NOW + timedelta(hours=1))["events"] == []
    (x,) = deals.listings(cfg, watch, include_all=True)["listings"]
    assert x["status"] == "suspicious" and x["url"].startswith("https://reverb.com/item/11")


def test_schedule_wakes_once_per_check_time(cfg, rev, watch):
    assert deals.due(cfg, NOW) == [watch]
    line = deals.slots(cfg, NOW)
    assert line == f"{watch} 2026-12-21T13:00:00+00:00"  # 08:00 Eastern
    deals.run(cfg, watch, NOW)
    assert deals.due(cfg, NOW) == [] and deals.slots(cfg, NOW + timedelta(hours=5)) == line
    assert deals.due(cfg, datetime(2026, 12, 22, 0, 1, tzinfo=timezone.utc)) == [watch]  # 19:01 Eastern
    deals.set_active(cfg, watch, False)
    assert deals.slots(cfg, NOW) == "" and deals.due(cfg, NOW + timedelta(days=2)) == []


PRODUCT_PAGE = """<html><head><title>Used Cordoba Stage</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "Product",
 "name": "Used Cordoba Stage Nylon Natural Amber", "image": ["https://shop.example.com/stage.jpg"],
 "offers": {"@type": "Offer", "price": "499.99", "priceCurrency": "USD",
  "availability": "https://schema.org/InStock", "itemCondition": "https://schema.org/UsedCondition",
  "shippingDetails": {"shippingRate": {"value": 0, "currency": "USD"}}}}</script></head><body></body></html>"""


@pytest.fixture
def pages(monkeypatch):
    served: dict[str, str] = {}

    def fetch(url, max_bytes=None, user_agent=None):
        if url not in served:
            raise ToolError("fetch failed: 403")
        return common.Fetched(body=served[url].encode(), content_type="text/html", final_url=url, encoding="utf-8")

    monkeypatch.setattr(common, "fetch", fetch)
    return served


def test_a_retailer_page_is_read_from_its_own_data(cfg, rev, watch, pages):
    url = "https://www.shop.example.com/used/cordoba-stage/123"
    pages[url] = PRODUCT_PAGE
    out = deals.add_url(cfg, watch, url, NOW)
    assert out["item"] == "Cordoba Stage" and out["event"]["kind"] == "new_deal"
    listing = out["listing"]
    assert (listing["total"], listing["shipping_known"], listing["condition"]) == (499.99, True, "Used")
    assert listing["photos"] == ["https://shop.example.com/stage.jpg"] and listing["source"] == "shop.example.com"
    # Re-read on each run: sold out is tracked, not reported.
    pages[url] = PRODUCT_PAGE.replace("InStock", "OutOfStock")
    assert deals.run(cfg, watch, NOW + timedelta(hours=1))["events"] == []
    assert deals.listings(cfg, watch, include_all=True)["listings"][0]["status"] == "sold"


def test_a_page_without_a_readable_price_is_kept_unverified(cfg, rev, watch, pages):
    url = "https://deals.example.com/cordoba-stage"
    out = deals.add_url(cfg, watch, url, NOW, item_name="Cordoba Stage")
    assert out["recorded"] and "403" in out["error"] and "event" not in out
    assert out["listing"]["status"] == "unverified" and out["listing"]["url"] == url
    nothing = deals.add_url(cfg, watch, "https://x.example.com/p", NOW) if pages.setdefault(
        "https://x.example.com/p", PRODUCT_PAGE.replace("Cordoba Stage", "Yamaha NTX")) else None
    assert nothing["recorded"] is False


def test_a_reverb_link_goes_through_the_api(cfg, rev, watch):
    rev.items[12] = _listing(12, "Ibanez TOD10N", "340.00")
    out = deals.add_url(cfg, watch, "https://reverb.com/item/12-ibanez-tod10n", NOW)
    assert out["event"]["kind"] == "new_exceptional"


def test_cli_slots_and_usage(cfg, rev, watch, monkeypatch, capsys):
    from second_brain import cli

    monkeypatch.setattr(cli, "config", lambda: cfg)
    monkeypatch.setattr("sys.argv", ["sba-deals", "slots"])
    cli.deals_main()
    assert capsys.readouterr().out.startswith(watch)
    monkeypatch.setattr("sys.argv", ["sba-deals", "list"])
    cli.deals_main()
    out = json.loads(capsys.readouterr().out)
    assert out["watches"][0]["id"] == watch


def test_a_case_named_after_the_guitar_is_flagged_and_can_be_dropped(cfg, rev, watch):
    rev.put("cordoba stage", _listing(13, "Cordoba Stage Hard Case for Stage guitars", "199.99"),
            _listing(14, "Cordoba Stage Natural Amber", "520.00"))  # fmt: skip
    events = {e["key"]: e for e in deals.run(cfg, watch, NOW)["events"]}
    assert "check" in events["reverb:13"] and "check" not in events["reverb:14"]
    deals.mark(cfg, watch, "reverb:13", "not_item", "a case")
    rev.put("cordoba stage", _listing(13, "Cordoba Stage Hard Case for Stage guitars", "99.99"))
    assert deals.run(cfg, watch, NOW + timedelta(hours=1))["events"] == []
    assert [x["key"] for x in deals.listings(cfg, watch)["listings"]] == ["reverb:14"]
