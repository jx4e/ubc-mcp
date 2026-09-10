import asyncio

import httpx
import pytest

from ubc_mcp.auth.errors import LoginCancelled
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.stores import Credentials


async def test_url_is_loopback_with_a_token():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        assert handle.url.startswith("http://127.0.0.1:")
        assert "/login/" in handle.url
        token = handle.url.rsplit("/", 1)[-1]
        assert len(token) >= 32
    finally:
        await handle.aclose()


async def test_page_renders_password_field_when_needed():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url)).text
        assert 'type="password"' in body
    finally:
        await handle.aclose()


async def test_page_hides_the_form_when_password_not_needed():
    """The form stays in the page so a later reprompt() can show it; only
    its visibility on first paint depends on need_password."""
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url)).text
        assert '<form id="f" hidden>' in body
    finally:
        await handle.aclose()


async def test_submitting_credentials_resolves_the_waiter():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        waiter = asyncio.create_task(handle.await_credentials())
        async with httpx.AsyncClient() as client:
            r = await client.post(
                handle.url + "/credentials",
                data={"username": "jakeg", "password": "hunter2"},
            )
        assert r.status_code == 200
        assert await asyncio.wait_for(waiter, timeout=2) == Credentials("jakeg", "hunter2")
    finally:
        await handle.aclose()


async def test_credentials_can_only_be_submitted_once():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        asyncio.create_task(handle.await_credentials())
        async with httpx.AsyncClient() as client:
            first = await client.post(
                handle.url + "/credentials",
                data={"username": "a", "password": "b"},
            )
            second = await client.post(
                handle.url + "/credentials",
                data={"username": "c", "password": "d"},
            )
        assert first.status_code == 200
        assert second.status_code == 409
    finally:
        await handle.aclose()


async def test_wrong_token_404s():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        base = handle.url.rsplit("/login/", 1)[0]
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{base}/login/not-the-real-token")
        assert r.status_code == 404
    finally:
        await handle.aclose()


async def test_expired_token_410s():
    surface = LocalLoginSurface(ttl_seconds=0)
    handle = await surface.open(need_password=True)
    try:
        await asyncio.sleep(0.05)
        async with httpx.AsyncClient() as client:
            r = await client.get(handle.url)
        assert r.status_code == 410
    finally:
        await handle.aclose()


async def test_status_endpoint_reflects_status_calls():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        handle.status("Push sent - approve on your phone")
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url + "/status")).json()
        assert body["state"] == "pending"
        assert body["message"] == "Push sent - approve on your phone"
    finally:
        await handle.aclose()


async def test_done_marks_terminal_state():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        handle.done(True, "Signed in.")
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url + "/status")).json()
        assert body["state"] == "ok"
        assert body["message"] == "Signed in."
    finally:
        await handle.aclose()


async def test_await_credentials_raises_when_handle_closes_first():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    waiter = asyncio.create_task(handle.await_credentials())
    await asyncio.sleep(0.05)
    await handle.aclose()
    with pytest.raises(LoginCancelled):
        await asyncio.wait_for(waiter, timeout=2)


async def test_server_stops_listening_after_close():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    url = handle.url
    await handle.aclose()
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.ConnectError):
            await client.get(url)


async def test_two_handles_get_different_ports_and_tokens():
    surface = LocalLoginSurface()
    a = await surface.open(need_password=True)
    b = await surface.open(need_password=True)
    try:
        assert a.url != b.url
    finally:
        await a.aclose()
        await b.aclose()


async def test_non_ascii_token_404s_not_500():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        base = handle.url.rsplit("/login/", 1)[0]
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{base}/login/h%C3%A9llo-not-the-real-token")
        assert r.status_code == 404
    finally:
        await handle.aclose()


async def test_concurrent_submissions_exactly_one_succeeds():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        asyncio.create_task(handle.await_credentials())
        async with httpx.AsyncClient() as client:
            first, second = await asyncio.gather(
                client.post(
                    handle.url + "/credentials",
                    data={"username": "a", "password": "b"},
                ),
                client.post(
                    handle.url + "/credentials",
                    data={"username": "c", "password": "d"},
                ),
            )
        assert sorted([first.status_code, second.status_code]) == [200, 409]
    finally:
        await handle.aclose()


async def test_ttl_expiry_releases_await_credentials():
    """A human who opens the page and walks away must not leave the tool
    call blocked forever: the TTL itself has to resolve the waiter, not
    just make the HTTP endpoints 410."""
    surface = LocalLoginSurface(ttl_seconds=0.2)
    handle = await surface.open(need_password=True)
    try:
        with pytest.raises(LoginCancelled):
            await asyncio.wait_for(handle.await_credentials(), timeout=1.0)
    finally:
        await handle.aclose()


async def test_initial_message_is_html_escaped():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        handle.status("<script>alert(1)</script>")
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url)).text
        assert "<script>alert(1)</script>" not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    finally:
        await handle.aclose()


async def test_reprompt_rearms_the_form_for_a_second_submission():
    """A rejected password must be re-asked on the same page, not on a
    fresh link: after reprompt() the status says a password is needed
    again, carries the reason, and a second POST resolves a new waiter."""
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        async with httpx.AsyncClient() as client:
            waiter = asyncio.create_task(handle.await_credentials())
            await client.post(
                handle.url + "/credentials",
                data={"username": "jakeg", "password": "wrong"},
            )
            assert await asyncio.wait_for(waiter, timeout=2) == Credentials("jakeg", "wrong")

            handle.reprompt("CWL rejected that username or password. Try again.")

            status = (await client.get(handle.url + "/status")).json()
            assert status["need_password"] is True
            assert status["state"] == "pending"
            assert status["message"] == "CWL rejected that username or password. Try again."

            waiter = asyncio.create_task(handle.await_credentials())
            r = await client.post(
                handle.url + "/credentials",
                data={"username": "jakeg", "password": "right"},
            )
            assert r.status_code == 200
            assert await asyncio.wait_for(waiter, timeout=2) == Credentials("jakeg", "right")
    finally:
        await handle.aclose()
