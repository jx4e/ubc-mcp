from datetime import UTC, datetime

import pytest

from ubc_mcp.auth.errors import SessionExpired, SignInRequired
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import FileSessionStore
import ubc_mcp.server as server_module
from ubc_mcp.server import SIGN_IN_NEVER, logout, ubc_logout, with_piazza


def _session(service="piazza"):
    return Session(
        user_id="jake", service=service,
        storage_state={"cookies": [], "origins": []},
        created_at=datetime.now(UTC),
    )


class FakePiazzaClient:
    instances: list["FakePiazzaClient"] = []

    def __init__(self, session):
        self.session = session
        self.closed = False
        FakePiazzaClient.instances.append(self)

    async def aclose(self):
        self.closed = True


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A sandboxed store, a fake client, and a fake sign-in that counts launches."""
    FakePiazzaClient.instances.clear()
    store = FileSessionStore(tmp_path)
    launches = []

    async def fake_with_canvas(ctx, fn, user_id=None):
        return await fn("canvas-client")

    async def fake_sign_in(canvas, user_id, **kw):
        launches.append(canvas)
        return _session()

    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: store)
    monkeypatch.setattr("ubc_mcp.server.with_canvas", fake_with_canvas)
    monkeypatch.setattr("ubc_mcp.server.piazza_sign_in", fake_sign_in)
    monkeypatch.setattr("ubc_mcp.server.PiazzaClient", FakePiazzaClient)
    return store, launches


async def _ok(client):
    return "result"


async def test_a_saved_piazza_session_is_used_without_launching(env):
    store, launches = env
    store.save(_session())
    assert await with_piazza(None, _ok, user_id="jake") == "result"
    assert launches == []
    assert FakePiazzaClient.instances[0].closed is True


async def test_no_saved_session_launches_through_canvas_and_saves(env):
    store, launches = env
    assert await with_piazza(None, _ok, user_id="jake") == "result"
    assert launches == ["canvas-client"]
    assert store.load("jake", "piazza") is not None


async def test_an_expired_session_is_deleted_and_relaunched_once(env):
    store, launches = env
    store.save(_session())
    runs = []

    async def fn(client):
        runs.append(client)
        if len(runs) == 1:
            raise SessionExpired("expired")
        return "second"

    assert await with_piazza(None, fn, user_id="jake") == "second"
    assert len(launches) == 1
    assert all(c.closed for c in FakePiazzaClient.instances)


async def test_a_session_that_stays_expired_raises(env):
    async def fn(client):
        raise SessionExpired("expired")

    with pytest.raises(SessionExpired):
        await with_piazza(None, fn, user_id="jake")


async def test_logout_all_services_removes_the_piazza_session(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session("canvas"))
    store.save(_session("piazza"))
    message = await logout(user_id="jake", sessions=store)
    assert store.load("jake", "piazza") is None
    assert "piazza" in message


async def test_logout_piazza_only_keeps_canvas(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session("canvas"))
    store.save(_session("piazza"))
    await logout("piazza", user_id="jake", sessions=store)
    assert store.load("jake", "piazza") is None
    assert store.load("jake", "canvas") is not None


async def test_ubc_logout_accepts_piazza(monkeypatch):
    seen = {}

    async def fake_logout(service, forget_device):
        seen["service"] = service
        return "ok"

    monkeypatch.setattr("ubc_mcp.server.logout", fake_logout)
    assert await ubc_logout("piazza") == "ok"
    assert seen["service"] == "piazza"


async def test_piazza_tool_without_canvas_returns_sign_in_message(env, monkeypatch):
    class Page:
        async def open(self, *, force):
            return "http://127.0.0.1:9/status/t"

    async def no_canvas(ctx, fn, user_id=None):
        raise SignInRequired("no canvas", never=True)

    monkeypatch.setattr("ubc_mcp.server._status_page", lambda: Page())
    monkeypatch.setattr("ubc_mcp.server.with_canvas", no_canvas)
    monkeypatch.setattr("ubc_mcp.server.current_user_id", lambda: "jake")
    out = await server_module.ubc_piazza_classes()
    assert out == SIGN_IN_NEVER.format(url="http://127.0.0.1:9/status/t")
