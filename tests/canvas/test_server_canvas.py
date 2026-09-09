import pytest

from ubc_mcp.auth.errors import DuoNotApproved, SessionExpired
from ubc_mcp.server import with_canvas


class FakeCtx:
    pass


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


async def test_with_canvas_runs_the_callable_and_returns_its_value(monkeypatch):
    calls = {"sessions": 0}

    async def fake_ensure(*a, **k):
        calls["sessions"] += 1
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", FakeCanvasClient)

    received = {}

    async def fn(client):
        received["client"] = client
        return "result"

    got = await with_canvas(FakeCtx(), fn)
    assert got == "result"
    assert calls["sessions"] == 1
    assert received["client"] is FakeCanvasClient.instances[0]
    assert len(FakeCanvasClient.instances) == 1
    assert FakeCanvasClient.instances[0].closed is True


async def test_with_canvas_reauthenticates_once_when_the_session_is_dead(monkeypatch):
    """A session can pass its probe and still 401 moments later."""
    calls = {"sessions": 0, "runs": 0}

    async def fake_ensure(*a, **k):
        calls["sessions"] += 1
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", FakeCanvasClient)

    async def fn(client):
        calls["runs"] += 1
        if calls["runs"] == 1:
            raise SessionExpired("dead")
        return "second try"

    assert await with_canvas(FakeCtx(), fn) == "second try"
    assert calls["sessions"] == 2
    assert calls["runs"] == 2
    assert len(FakeCanvasClient.instances) == 2
    assert all(c.closed for c in FakeCanvasClient.instances)


async def test_with_canvas_gives_up_after_one_retry(monkeypatch):
    calls = {"runs": 0}

    async def fake_ensure(*a, **k):
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", FakeCanvasClient)

    async def fn(client):
        calls["runs"] += 1
        raise SessionExpired("still dead")

    with pytest.raises(SessionExpired):
        await with_canvas(FakeCtx(), fn)
    assert calls["runs"] == 2
    assert len(FakeCanvasClient.instances) == 2
    assert all(c.closed for c in FakeCanvasClient.instances)


async def test_with_canvas_does_not_retry_other_auth_errors(monkeypatch):
    """A refused Duo push is not something a second attempt fixes."""
    calls = {"runs": 0}

    async def fake_ensure(*a, **k):
        calls["runs"] += 1
        raise DuoNotApproved("not approved")

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    with pytest.raises(DuoNotApproved):
        await with_canvas(FakeCtx(), lambda client: _async("x"))
    assert calls["runs"] == 1


async def test_canvas_tools_are_registered():
    from ubc_mcp.server import server

    names = {tool.name for tool in await server.list_tools()}
    assert {
        "ubc_canvas_courses", "ubc_canvas_assignments", "ubc_canvas_grades",
        "ubc_canvas_announcements", "ubc_canvas_modules", "ubc_canvas_whats_due",
    } <= names


async def test_grade_tool_description_warns_it_is_not_official():
    """A student reading a Canvas current score as their final standing would
    be misled; UBC's official grades live in Workday."""
    from ubc_mcp.server import server

    tools = {tool.name: tool for tool in await server.list_tools()}
    description = (tools["ubc_canvas_grades"].description or "").lower()
    assert "workday" in description or "not official" in description
