"""LIVE integration smoke tests. They are SKIPPED unless real credentials are configured:

    OLOSTEP_API_KEY=... CRUSTDATA_API_KEY=... pytest tests/test_live_smoke.py -v

Each test spends a small number of real API credits.
"""
import os
from dataclasses import replace

import pytest

from backend.config import get_settings
from backend.services.crustdata import CrustdataClient
from backend.services.olostep import OlostepClient

pytestmark = pytest.mark.live


@pytest.mark.skipif(not os.environ.get("OLOSTEP_API_KEY"), reason="OLOSTEP_API_KEY not set")
def test_live_olostep_scrape_example_com():
    s = replace(get_settings(), demo_mode=False)
    res = OlostepClient(s).scrape("https://example.com")
    assert res.status_code == 200 and "Example Domain" in res.markdown and res.mode == "live"


@pytest.mark.skipif(not os.environ.get("CRUSTDATA_API_KEY"), reason="CRUSTDATA_API_KEY not set")
def test_live_crustdata_company_search_by_domain():
    s = replace(get_settings(), demo_mode=False)
    prof = CrustdataClient(s).enrich_by_domain("retool.com")      # domain used in Crustdata's own documentation examples
    assert prof is not None and prof.domain == "retool.com" and prof.match_basis == "exact_domain"
