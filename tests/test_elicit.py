import pytest

from ubc_mcp.auth.elicit import McpLoginSurface
from ubc_mcp.auth.errors import LoginCancelled
from ubc_mcp.auth.stores import Credentials


class FakeInnerHandle:
    def __init__(self):
        self.statuses = []
        self.reprompted = []
        self.finished = None
        self.closed = False

    @property
    def url(self):
        return "http://127.0.0.1:5555/login/tok123"

    async def await_credentials(self):
        return Credentials("jakeg", "hunter2")

    def status(self, msg):
        self.statuses.append(msg)

    def reprompt(self, msg):
        self.reprompted.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    async def aclose(self):
        self.closed = True


class FakeInnerSurface:
    def __init__(self):
        self.handle = FakeInnerHandle()

    async def open(self, *, need_password: bool):
        return self.handle


class Result:
    def __init__(self, action):
        self.action = action


class FakeSession:
    def __init__(self):
        self.completed = []

    async def send_elicit_complete(self, elicitation_id):
        self.completed.append(elicitation_id)


class FakeCtx:
    def __init__(self, action="accept", raises=None):
        self._action = action
        self._raises = raises
        self.elicited = []
        self.infos = []
        self.session = FakeSession()

    async def elicit_url(self, message, url, elicitation_id):
        if self._raises:
            raise self._raises
        self.elicited.append({"message": message, "url": url, "id": elicitation_id})
        return Result(self._action)

    async def info(self, data):
        self.infos.append(data)


async def test_accept_returns_a_handle_and_elicits_the_url():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    assert handle is not None
    assert ctx.elicited[0]["url"] == inner.handle.url


async def test_decline_raises_login_cancelled_and_closes_inner():
    ctx = FakeCtx("decline")
    inner = FakeInnerSurface()
    with pytest.raises(LoginCancelled):
        await McpLoginSurface(ctx, inner).open(need_password=True)
    assert inner.handle.closed is True


async def test_cancel_raises_login_cancelled():
    ctx = FakeCtx("cancel")
    with pytest.raises(LoginCancelled):
        await McpLoginSurface(ctx, FakeInnerSurface()).open(need_password=True)


async def test_unsupported_url_mode_falls_back_to_a_text_instruction():
    """A client without URL-mode elicitation must degrade, not break."""
    ctx = FakeCtx(raises=RuntimeError("url mode not supported"))
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    assert handle is not None
    assert any(inner.handle.url in str(m) for m in ctx.infos)


async def test_elicitation_message_never_contains_the_token():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    await McpLoginSurface(ctx, inner).open(need_password=True)
    assert "tok123" not in ctx.elicited[0]["message"]


async def test_send_elicit_complete_on_done():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    handle.done(True, "Signed in.")
    await handle.aclose()
    assert ctx.session.completed  # the client was told the flow finished


async def test_reprompt_reaches_the_local_page():
    """A rejected password re-asks on the same local page; the wrapper must
    not swallow that, or the human would wait on a form that never
    reappears."""
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    handle.reprompt("CWL rejected that username or password. Try again.")
    assert inner.handle.reprompted == ["CWL rejected that username or password. Try again."]
