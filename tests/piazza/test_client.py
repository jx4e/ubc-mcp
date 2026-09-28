import json
from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable, SessionExpired
from ubc_mcp.auth.session import Session
from ubc_mcp.piazza.client import PiazzaClient
from ubc_mcp.piazza.errors import PiazzaError


def _session():
    return Session(
        user_id="jake",
        service="piazza",
        storage_state={"cookies": [
            {"name": "session_id", "value": "sid-123", "domain": "piazza.com", "path": "/"},
            {"name": "piazza_session", "value": "ps-456", "domain": "piazza.com", "path": "/"},
            {"name": "canvas_session", "value": "nope", "domain": "canvas.ubc.ca", "path": "/"},
        ], "origins": []},
        created_at=datetime.now(UTC),
    )


def _client(handler):
    return PiazzaClient(_session(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_call_returns_the_result():
    client = _client(lambda r: httpx.Response(200, json={"result": {"networks": []}, "error": None}))
    assert await client.call("user.status") == {"networks": []}


async def test_call_posts_method_and_params_with_csrf_and_piazza_cookies_only():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["csrf"] = request.headers.get("csrf-token")
        seen["cookie"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={"result": {}, "error": None})

    await _client(handler).call("content.get", nid="n1", cid=5)
    assert seen["url"] == "https://piazza.com/logic/api?method=content.get"
    assert seen["body"] == {"method": "content.get", "params": {"nid": "n1", "cid": 5}}
    assert seen["csrf"] == "sid-123"
    assert "piazza_session=ps-456" in seen["cookie"]
    assert "canvas_session" not in seen["cookie"]


async def test_call_refuses_methods_outside_the_read_allowlist():
    def handler(request):
        raise AssertionError("must not reach the network")

    with pytest.raises(ValueError):
        await _client(handler).call("content.create", nid="n1")


async def test_authentication_error_in_body_means_session_expired():
    client = _client(lambda r: httpx.Response(200, json={"result": None, "error": "Please authenticate"}))
    with pytest.raises(SessionExpired):
        await client.call("user.status")


async def test_other_errors_in_body_raise_piazza_error_with_the_message():
    client = _client(lambda r: httpx.Response(200, json={"result": None, "error": "Content not found"}))
    with pytest.raises(PiazzaError, match="Content not found"):
        await client.call("content.get", nid="n1", cid=999)


async def test_non_2xx_is_service_unreachable():
    client = _client(lambda r: httpx.Response(502, text="bad gateway"))
    with pytest.raises(ServiceUnreachable):
        await client.call("user.status")


async def test_non_json_is_service_unreachable():
    client = _client(lambda r: httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(ServiceUnreachable):
        await client.call("user.status")


async def test_transport_error_is_service_unreachable():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(ServiceUnreachable):
        await _client(handler).call("user.status")
