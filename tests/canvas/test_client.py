from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable, SessionExpired
from ubc_mcp.auth.session import Session
from ubc_mcp.canvas.client import CanvasClient


def _session(cookies=None):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state={"cookies": cookies or [], "origins": []},
        created_at=datetime.now(UTC),
    )


def _cookie(name, value, domain="canvas.ubc.ca"):
    return {"name": name, "value": value, "domain": domain, "path": "/", "expires": -1}


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_get_returns_parsed_json():
    async with _client(lambda r: httpx.Response(200, json={"id": 7})) as c:
        got = await CanvasClient(_session(), client=c).get("/api/v1/users/self")
    assert got == {"id": 7}


async def test_get_sends_the_session_cookies():
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={})

    session = _session([_cookie("canvas_session", "CANVAS-VALUE")])
    async with _client(handler) as c:
        await CanvasClient(session, client=c).get("/api/v1/users/self")
    assert "canvas_session=CANVAS-VALUE" in seen["cookie"]


async def test_get_does_not_send_cookies_scoped_to_other_hosts():
    """The IdP and Duo cookies live in the same storage_state and must not
    follow a request to Canvas."""
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={})

    session = _session([
        _cookie("canvas_session", "CANVAS-VALUE"),
        _cookie("shib_idp_session", "IDP-VALUE", domain="authentication.ubc.ca"),
    ])
    async with _client(handler) as c:
        await CanvasClient(session, client=c).get("/api/v1/users/self")
    assert "canvas_session=CANVAS-VALUE" in seen["cookie"]
    assert "IDP-VALUE" not in seen["cookie"]


async def test_401_raises_session_expired():
    async with _client(lambda r: httpx.Response(401, json={"errors": []})) as c:
        with pytest.raises(SessionExpired):
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")


async def test_500_raises_service_unreachable_with_the_status():
    async with _client(lambda r: httpx.Response(500, text="boom")) as c:
        with pytest.raises(ServiceUnreachable) as exc:
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")
    assert "500" in str(exc.value)


async def test_network_error_raises_service_unreachable():
    def handler(request):
        raise httpx.ConnectError("no route")

    async with _client(handler) as c:
        with pytest.raises(ServiceUnreachable):
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")


async def test_paginate_follows_the_link_header_across_pages():
    """The bug this guards: returning page 1 and looking fine."""
    def handler(request):
        page = request.url.params.get("page")
        if page is None or page == "1":
            return httpx.Response(
                200, json=[{"id": 1}, {"id": 2}],
                headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=2>; rel="next"'},
            )
        return httpx.Response(200, json=[{"id": 3}])

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert [item["id"] for item in got] == [1, 2, 3]


async def test_paginate_stops_when_there_is_no_next_link():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(
            200, json=[{"id": 1}],
            headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=1>; rel="first"'},
        )

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert got == [{"id": 1}]
    assert calls["n"] == 1


async def test_paginate_caps_at_max_pages():
    """A server that always advertises a next page must not hang the tool."""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(
            200, json=[{"id": calls["n"]}],
            headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=99>; rel="next"'},
        )

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses", max_pages=3)
    assert calls["n"] == 3
    assert len(got) == 3


async def test_paginate_asks_for_a_full_page():
    """Leaving per_page at Canvas's default of 10 turns every list into a
    pagination exercise."""
    seen = {}

    def handler(request):
        seen["per_page"] = request.url.params.get("per_page")
        return httpx.Response(200, json=[])

    async with _client(handler) as c:
        await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert seen["per_page"] == "100"


async def test_paginate_rejects_a_non_list_page():
    async with _client(lambda r: httpx.Response(200, json={"errors": ["nope"]})) as c:
        with pytest.raises(ServiceUnreachable):
            await CanvasClient(_session(), client=c).paginate("/api/v1/courses")


async def test_paginate_does_not_resend_params_to_the_next_url():
    """The next URL already carries the query Canvas wants; re-appending ours
    can double parameters or fight its cursor."""
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(
                200, json=[],
                headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=2&per_page=100>; rel="next"'},
            )
        return httpx.Response(200, json=[])

    async with _client(handler) as c:
        await CanvasClient(_session(), client=c).paginate("/api/v1/courses", enrollment_state="active")
    assert "enrollment_state=active" in seen[0]
    assert seen[1] == "https://canvas.ubc.ca/api/v1/courses?page=2&per_page=100"


async def test_reused_client_keeps_sending_canvas_session_after_a_response_sets_cookies():
    """Canvas returns Set-Cookie on its responses. httpx stores those in the
    reused client's jar; on the next request they pre-fill the Cookie header,
    and httpx's set_cookie_header then will not overwrite it — silently
    dropping the manually-attached canvas_session. Every call after the first
    would 401. This is the live-test failure where courses() worked but the
    very next whats_due() got SessionExpired."""
    seen = []

    def handler(request):
        cookie = request.headers.get("cookie", "")
        seen.append(cookie)
        if "canvas_session=CANVAS-VALUE" not in cookie:
            return httpx.Response(401, json={"errors": []})
        resp = httpx.Response(200, json={"ok": True})
        resp.headers["set-cookie"] = "_csrf_token=ROTATED; Path=/"
        return resp

    session = _session([
        _cookie("canvas_session", "CANVAS-VALUE"),
        _cookie("_csrf_token", "ORIGINAL"),
    ])
    async with _client(handler) as c:
        client = CanvasClient(session, client=c)
        await client.get("/api/v1/courses")
        await client.get("/api/v1/courses")  # must not 401
    assert all("canvas_session=CANVAS-VALUE" in cookie for cookie in seen)
