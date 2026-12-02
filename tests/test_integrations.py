"""External API contracts (mocked transport) + n8n workflow structure. No network access."""
import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from backend.config import get_settings
from backend.services.crustdata import CrustdataClient, CrustdataError
from backend.services.olostep import OlostepClient, ScrapeError
from backend.services.regulatory_monitor import parse_listing

ROOT = Path(__file__).resolve().parent.parent


def settings(**kw):
    return replace(get_settings(), demo_mode=False, olostep_api_key="ok-key", crustdata_api_key="cd-key", http_retry_base=0, http_max_retries=3, **kw)


def client_with(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- Olostep
def test_olostep_request_matches_documented_contract():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(url=str(req.url), auth=req.headers["authorization"], body=json.loads(req.content))
        return httpx.Response(200, json={"id": "scrape_1", "object": "scrape", "result": {
            "markdown_content": "# P\n" + "x" * 200, "page_metadata": {"status_code": 200, "title": "P"}}})

    res = OlostepClient(settings(), http=client_with(handler)).scrape("https://brand.com/p")
    assert seen["url"] == "https://api.olostep.com/v1/scrapes"
    assert seen["auth"] == "Bearer ok-key"
    assert seen["body"] == {"url_to_scrape": "https://brand.com/p", "formats": ["markdown"]}
    assert res.mode == "live" and res.status_code == 200 and res.provider_id == "scrape_1"


def test_olostep_retries_504_then_succeeds_and_does_not_retry_402():
    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(504, json={"error": {"code": "scrape_poll_timeout"}})
        return httpx.Response(200, json={"id": "s", "result": {"markdown_content": "ok", "page_metadata": {"status_code": 200}}})

    assert OlostepClient(settings(), http=client_with(flaky)).scrape("https://brand.com/p").markdown == "ok"
    assert calls["n"] == 3                                           # bounded: 2 retries then success

    calls["n"] = 0

    def bad_key(req):
        calls["n"] += 1
        return httpx.Response(402, json={})

    with pytest.raises(ScrapeError) as e:
        OlostepClient(settings(), http=client_with(bad_key)).scrape("https://brand.com/p")
    assert calls["n"] == 1 and "key" in str(e.value)                 # permanent errors are not retried


def test_olostep_gives_up_after_bounded_retries():
    calls = {"n": 0}

    def down(req):
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(ScrapeError) as e:
        OlostepClient(settings(), http=client_with(down)).scrape("https://brand.com/p")
    assert calls["n"] == 3 and e.value.retryable


def test_olostep_missing_key_is_explicit_not_silent_fallback():
    with pytest.raises(ScrapeError, match="OLOSTEP_API_KEY"):
        OlostepClient(replace(settings(), olostep_api_key="")).scrape("https://brand.com/p")


# ---------------------------------------------------------------- Crustdata
def test_crustdata_headers_body_and_cache(conn):
    calls = []

    def handler(req: httpx.Request):
        calls.append((dict(req.headers), json.loads(req.content), str(req.url)))
        return httpx.Response(200, json={"companies": [{"crustdata_company_id": 633593, "basic_info": {"name": "Acme Foods", "primary_domain": "acme.in", "industries": ["Food and Beverage Manufacturing"]},
                                                        "headcount": {"total": 120}, "locations": {"headquarters": "Mumbai", "country": "IND"}}],
                                             "next_cursor": None, "total_count": None})

    cd = CrustdataClient(settings(), conn=conn, http=client_with(handler))
    out = cd.discover("indian protein bar brand", limit=5)
    h, body, url = calls[0]
    assert url == "https://api.crustdata.com/company/search"
    assert h["authorization"] == "Bearer cd-key" and h["x-api-version"] == "2025-11-01"
    assert body["search"] == {"query": "indian protein bar brand", "mode": "hybrid"} and "basic_info.primary_domain" in body["fields"] and body["limit"] == 5
    c = out[0]
    assert (c.name, c.domain, c.employee_count, c.headquarters, c.industry) == ("Acme Foods", "acme.in", 120, "Mumbai", "Food and Beverage Manufacturing")
    assert c.description is None and c.crustdata_confidence is None      # never invented
    cd.discover("indian protein bar brand", limit=5)
    assert len(calls) == 1                                                # second identical request served from cache
    assert cd.discover("indian protein bar brand", limit=5)[0].cached is True


def test_crustdata_enrich_uses_domain_equality_filter(conn):
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"companies": []})

    assert CrustdataClient(settings(), conn=conn, http=client_with(handler)).enrich_by_domain("Acme.in") is None
    assert seen["filters"] == {"field": "basic_info.primary_domain", "type": "=", "value": "acme.in"} and seen["limit"] == 1


def test_crustdata_failure_is_explicit_and_does_not_block_monitoring(conn, dbpath):
    with pytest.raises(CrustdataError):
        CrustdataClient(settings(), conn=conn, http=client_with(lambda r: httpx.Response(401, text="bad key"))).discover("x y")
    # Monitoring of previously verified products never touches Crustdata:
    from tests.conftest import run
    assert run(conn, "cd-down")["status"] == "success"


def test_api_calls_are_logged_for_system_health(conn):
    CrustdataClient(settings(), conn=conn, http=client_with(lambda r: httpx.Response(200, json={"companies": []}))).discover("zzz qqq")
    row = conn.execute("SELECT * FROM api_call_log WHERE service='crustdata'").fetchone()
    assert row["ok"] == 1 and row["status_code"] == 200


# ---------------------------------------------------------------- Regulatory parsing
def test_regulatory_listing_parser_only_extracts_relevant_notices():
    md = """| 12/11/2026 | [Draft Food Safety and Standards (Labelling and Display) Amendment Regulations, 2026](/uploads/a.pdf) |
| 01/11/2026 | [Annual report of the authority 2025](https://x.gov.in/r.pdf) |
| 05 Nov 2026 | [Food Safety and Standards (Packaging) Amendment Regulations, 2026](https://x.gov.in/p.pdf) |"""
    items = parse_listing(md, "https://www.fssai.gov.in/notifications.php")
    assert [i["title"][:12] for i in items] == ["Draft Food S", "Food Safety "]
    assert items[0]["status"] == "proposed" and items[0]["notification_date"] == "2026-11-12"
    assert items[0]["source_url"] == "https://www.fssai.gov.in/uploads/a.pdf"
    assert items[1]["status"] == "requires_verification" and items[1]["notification_date"] == "2026-11-05"


# ---------------------------------------------------------------- n8n workflows
@pytest.mark.parametrize("name", ["monitoring", "notifications", "regulations", "weekly_report"])
def test_n8n_workflows_are_importable_and_secret_free(name):
    path = ROOT / "n8n" / f"{name}.json"
    wf = json.loads(path.read_text(encoding="utf-8"))
    names = [n["name"] for n in wf["nodes"]]
    assert len(names) == len(set(names)) and wf["name"].startswith("RivalSens")
    for src, outs in wf["connections"].items():
        assert src in names, f"connection from unknown node {src}"
        for branch in outs["main"]:
            for link in branch:
                assert link["node"] in names, f"{src} -> unknown node {link['node']}"
    assert any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in wf["nodes"])
    text = path.read_text(encoding="utf-8").lower()
    for forbidden in ("bearer sk", "xoxb", "api_key\":\"", "bot123", "password\":\""):
        assert forbidden not in text
    for n in wf["nodes"]:                                            # credentials are referenced by name only
        for cred in n.get("credentials", {}).values():
            assert cred.get("id") in ("", None) or not cred["id"].isalnum() or len(cred["id"]) < 4
