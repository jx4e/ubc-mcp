"""Fetches the real course sites. Needs the network and nothing else — no
CWL, no Duo — but shares the UBC_LIVE_TESTS gate so it never runs in CI."""

import os
from datetime import date

import pytest

from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.fetch import SiteFetcher
from ubc_mcp.sites.registry import SITES
from ubc_mcp.sites.tools import fetch_site

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("UBC_LIVE_TESTS"), reason="set UBC_LIVE_TESTS=1"),
]


@pytest.mark.parametrize("key", sorted(SITES))
async def test_each_site_still_parses_to_at_least_one_deadline(key):
    site = SITES[key]
    fetcher = SiteFetcher()
    try:
        items = site.parse(await fetch_site(fetcher, site), Term.current(date.today()))
    finally:
        await fetcher.aclose()
    kinds = {item.kind for item in items}
    assert kinds & {"due", "exam"}, f"{key}: no deadlines or exams parsed"
