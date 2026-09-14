import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.sites.fetch import SiteFetcher


def _fetcher(handler):
    return SiteFetcher(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_get_returns_the_raw_bytes():
    latin1 = "caf\xe9".encode("latin-1")
    fetcher = _fetcher(lambda req: httpx.Response(200, content=latin1))
    assert await fetcher.get("https://site/") == latin1


async def test_get_sends_no_cookies():
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie")
        return httpx.Response(200, content=b"ok")

    await _fetcher(handler).get("https://site/")
    assert seen["cookie"] is None


async def test_non_2xx_is_service_unreachable_with_status():
    fetcher = _fetcher(lambda req: httpx.Response(503, content=b""))
    with pytest.raises(ServiceUnreachable, match="503"):
        await fetcher.get("https://site/")


async def test_network_error_is_service_unreachable():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(ServiceUnreachable):
        await _fetcher(handler).get("https://site/")
