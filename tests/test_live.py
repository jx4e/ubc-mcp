"""End-to-end against real CWL and Duo.

    UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s

The `-s` is not optional: these tests print the sign-in URL you need to
open, and pytest swallows stdout without it. If UBC_CWL_USERNAME and
UBC_CWL_PASSWORD are both set, no page is needed at all and the Duo push
still arrives on your phone. Approve it when it does. Never runs in CI.
"""

import os
import sys
import time

import pytest

from ubc_mcp.auth.flow import PlaywrightRunner, ensure_session, probe_session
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
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", file=sys.stderr, flush=True)
        return handle


class NarratingRunner:
    """Prints what the headless browser is doing.

    Without this the run is silent for its slowest stretch. Measured on a
    warm machine: ~0.4s to start Playwright, ~3.5s to launch Chromium, ~1.4s
    to load Canvas and follow the redirect to CWL, then up to 12s in the
    bad-password detection window before Duo is reached — around 18 seconds
    of nothing, on the one path where a human is most likely to assume it has
    hung.

    The auth package is deliberately quiet here: `ensure_session` opens its
    status page lazily, on the first message worth showing, so that a silent
    re-login never flashes a page at anyone. That is right for the product
    and wrong for a terminal, which has no spinner of its own.
    """

    def __init__(self) -> None:
        self._inner = PlaywrightRunner()

    async def run(self, target, creds, report, storage_state):
        seeded = bool((storage_state or {}).get("cookies"))
        print(
            f"    launching headless Chromium for {target.name} "
            f"(seeded session: {'yes' if seeded else 'no — expect a Duo push'})",
            file=sys.stderr, flush=True,
        )
        t0 = time.monotonic()
        try:
            state = await self._inner.run(target, creds, report, storage_state)
        finally:
            print(f"    browser finished after {time.monotonic() - t0:.1f}s",
                  file=sys.stderr, flush=True)
        return state


@pytest.mark.live
async def test_real_canvas_login(tmp_path):
    sessions = FileSessionStore(tmp_path)
    surface = AnnouncingSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])

    print(
        "\nIf UBC_CWL_USERNAME/UBC_CWL_PASSWORD are not set, a sign-in URL "
        "will be printed below — open it and approve the Duo push.",
        file=sys.stderr, flush=True,
    )

    print("  signing in — this can take ~20s before anything else appears",
          file=sys.stderr, flush=True)
    session = await ensure_session(
        "livetest", CANVAS,
        sessions=sessions, credentials=credentials, surface=surface,
        browser=NarratingRunner(),
    )
    print("  signed in", file=sys.stderr, flush=True)

    assert session.storage_state["cookies"], "no cookies captured"
    assert await probe_session(session, CANVAS) is True

    trust = session.duo_trust_expires_at()
    print(f"Duo trust expires: {trust}", file=sys.stderr, flush=True)


@pytest.mark.live
async def test_second_login_reuses_the_session(tmp_path):
    """The whole point: the second call must not open a browser."""
    sessions = FileSessionStore(tmp_path)
    surface = AnnouncingSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])
    print("  first login (opens a browser)", file=sys.stderr, flush=True)
    first = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface, browser=NarratingRunner(),
    )
    print("  second login (must NOT open a browser)", file=sys.stderr, flush=True)
    second = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface, browser=NarratingRunner(),
    )
    assert first.created_at == second.created_at  # short-circuited, not re-logged-in
