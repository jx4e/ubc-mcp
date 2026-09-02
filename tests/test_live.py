"""End-to-end against real CWL and Duo.

    UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s

The `-s` is not optional: these tests print the sign-in URL you need to
open, and pytest swallows stdout without it. If UBC_CWL_USERNAME and
UBC_CWL_PASSWORD are both set, no page is needed at all and the Duo push
still arrives on your phone. Approve it when it does. Never runs in CI.
"""

import os

import pytest

from ubc_mcp.auth.flow import ensure_session, probe_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS

pytestmark = pytest.mark.skipif(
    os.environ.get("UBC_LIVE_TESTS") != "1",
    reason="set UBC_LIVE_TESTS=1 to run live tests",
)


class AnnouncingSurface:
    """Wraps LocalLoginSurface to print the sign-in URL to the terminal.

    In the real MCP server, McpLoginSurface (elicit.py) is what surfaces
    this URL to a human, either via URL-mode elicitation or the ctx.info
    fallback. Neither is running here — this test drives the auth package
    directly, without an MCP client in the loop — so without this wrapper
    the URL is generated but never shown anywhere, and a run that needs a
    password or a fresh Duo push hangs with no way to find it.
    """

    def __init__(self) -> None:
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", flush=True)
        return handle


@pytest.mark.live
async def test_real_canvas_login(tmp_path, capsys):
    sessions = FileSessionStore(tmp_path)
    surface = AnnouncingSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])

    with capsys.disabled():
        print(
            "\nIf UBC_CWL_USERNAME/UBC_CWL_PASSWORD are not set, a sign-in "
            "URL will be printed below — open it and approve the Duo push."
        )

    session = await ensure_session(
        "livetest", CANVAS,
        sessions=sessions, credentials=credentials, surface=surface,
    )

    assert session.storage_state["cookies"], "no cookies captured"
    assert await probe_session(session, CANVAS) is True

    trust = session.duo_trust_expires_at()
    with capsys.disabled():
        print(f"Duo trust expires: {trust}")


@pytest.mark.live
async def test_second_login_reuses_the_session(tmp_path):
    """The whole point: the second call must not open a browser."""
    sessions = FileSessionStore(tmp_path)
    surface = AnnouncingSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])
    first = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface,
    )
    second = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface,
    )
    assert first.created_at == second.created_at  # short-circuited, not re-logged-in
