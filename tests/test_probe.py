from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.auth.flow import probe_session
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.targets import CANVAS


def _session(user="jake"):
    return Session(
        user_id=user,
        service="canvas",
        storage_state={"cookies": [], "origins": []},
        created_at=datetime.now(UTC),
    )


def _session_with_cookies(user="jake"):
    return Session(
        user_id=user,
        service="canvas",
        storage_state={
            "cookies": [
                {"name": "canvas_session", "value": "canvas-secret",
                 "domain": "canvas.ubc.ca", "path": "/", "expires": -1},
                {"name": "idp_session", "value": "idp-secret",
                 "domain": "authentication.ubc.ca", "path": "/", "expires": -1},
            ],
            "origins": [],
        },
        created_at=datetime.now(UTC),
    )


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_probe_true_on_2xx():
    async with _client(lambda r: httpx.Response(200, json={"id": 1})) as c:
        assert await probe_session(_session(), CANVAS, client=c) is True


async def test_probe_false_on_redirect_to_idp():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://authentication.ubc.ca/idp"})

    async with _client(handler) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_false_on_401():
    async with _client(lambda r: httpx.Response(401)) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


@pytest.mark.parametrize(
    "exc", [httpx.ConnectError("boom"), httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("x")]
)
async def test_probe_raises_unreachable_on_network_error(exc):
    """Offline is not "signed out": it must not send the user to sign in."""
    def handler(request):
        raise exc

    async with _client(handler) as c:
        with pytest.raises(ServiceUnreachable) as info:
            await probe_session(_session(), CANVAS, client=c)
    assert "Canvas" in str(info.value)
    assert "boom" not in str(info.value)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_probe_raises_unreachable_on_5xx(status):
    async with _client(lambda r: httpx.Response(status)) as c:
        with pytest.raises(ServiceUnreachable):
            await probe_session(_session(), CANVAS, client=c)


@pytest.mark.parametrize("status", [403, 404, 429])
async def test_probe_false_on_other_4xx(status):
    async with _client(lambda r: httpx.Response(status)) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_sends_the_canvas_cookie_but_not_the_idp_cookie():
    """Every _session() elsewhere in this file has cookies: [], so an empty
    cookie jar would pass all the probe tests above just as well as a
    correctly scoped one. This test actually inspects what left the wire."""
    captured = {}

    def handler(request):
        assert str(request.url) == CANVAS.session_probe
        captured["cookie_header"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={"id": 1})

    async with _client(handler) as c:
        result = await probe_session(_session_with_cookies(), CANVAS, client=c)

    assert result is True
    cookie_header = captured["cookie_header"]
    assert "canvas_session=canvas-secret" in cookie_header
    assert "idp_session" not in cookie_header
