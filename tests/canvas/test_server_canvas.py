from datetime import UTC, datetime

import pytest

from ubc_mcp.auth.errors import DuoNotApproved, SessionExpired, SignInRequired
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.server import with_canvas


class FakeCtx:
    pass


def _session(user_id="jake", service="canvas"):
    return Session(
        user_id=user_id,
        service=service,
        storage_state={"cookies": [], "origins": []},
        created_at=datetime.now(UTC),
    )


class FakeCanvasClient:
    """Stands in for CanvasClient. Records that it was closed, because a
    leaked httpx client is exactly the bug this project shipped once before
    (the auth module's credential providers opened a login handle nothing
    could ever close)."""

    instances: list["FakeCanvasClient"] = []

    def __init__(self, session):
        self.session = session
        self.closed = False
        FakeCanvasClient.instances.append(self)

    async def aclose(self):
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_fake_clients():
    FakeCanvasClient.instances.clear()
    yield


async def _async(value):
    return value


@pytest.fixture
def store(monkeypatch, tmp_path):
    store = FileSessionStore(tmp_path)
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: store)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", FakeCanvasClient)
    return store


def _probe(monkeypatch, ok):
    async def fake(*a, **k):
        return ok

    monkeypatch.setattr("ubc_mcp.server.probe_session", fake)


async def test_with_canvas_runs_the_callable_and_returns_its_value(monkeypatch, store):
    store.save(_session())
    _probe(monkeypatch, True)
    received = {}

    async def fn(client):
        received["client"] = client
        return "result"

    assert await with_canvas(FakeCtx(), fn, user_id="jake") == "result"
    assert received["client"] is FakeCanvasClient.instances[0]
    assert FakeCanvasClient.instances[0].closed is True


async def test_with_canvas_without_session_raises_sign_in_required_never(monkeypatch, store):
    _probe(monkeypatch, True)
    with pytest.raises(SignInRequired) as info:
        await with_canvas(FakeCtx(), lambda c: _async("x"), user_id="jake")
    assert info.value.never is True
    assert FakeCanvasClient.instances == []


async def test_with_canvas_with_dead_session_raises_sign_in_required(monkeypatch, store):
    store.save(_session())
    _probe(monkeypatch, False)
    with pytest.raises(SignInRequired) as info:
        await with_canvas(FakeCtx(), lambda c: _async("x"), user_id="jake")
    assert info.value.never is False
    assert FakeCanvasClient.instances == []


async def test_with_canvas_401_midcall_deletes_session_and_raises_sign_in_required(monkeypatch, store):
    store.save(_session())
    _probe(monkeypatch, True)

    async def fn(client):
        raise SessionExpired("dead")

    with pytest.raises(SignInRequired) as info:
        await with_canvas(FakeCtx(), fn, user_id="jake")
    assert info.value.never is False
    assert store.load("jake", "canvas") is None
    assert all(c.closed for c in FakeCanvasClient.instances)


async def test_with_canvas_does_not_swallow_other_auth_errors(monkeypatch, store):
    store.save(_session())
    _probe(monkeypatch, True)

    async def fn(client):
        raise DuoNotApproved("no")

    with pytest.raises(DuoNotApproved):
        await with_canvas(FakeCtx(), fn, user_id="jake")


async def test_canvas_tools_are_registered():
    from ubc_mcp.server import server

    names = {tool.name for tool in await server.list_tools()}
    assert {
        "ubc_canvas_courses", "ubc_canvas_assignments", "ubc_canvas_grades",
        "ubc_canvas_announcements", "ubc_canvas_modules",
    } <= names


async def test_grade_tool_description_warns_it_is_not_official():
    """A student reading a Canvas current score as their final standing would
    be misled; UBC's official grades live in Workday."""
    from ubc_mcp.server import server

    tools = {tool.name: tool for tool in await server.list_tools()}
    description = (tools["ubc_canvas_grades"].description or "").lower()
    assert "workday" in description or "not official" in description
