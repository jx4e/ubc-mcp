"""End-to-end against real CWL and Duo, with a human at the keyboard.

    UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s

The `-s` is not optional: pytest swallows the "sign-in window is opening"
notice without it. A browser window opens; sign in there by hand and approve
the Duo prompt. Never runs in CI.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

from ubc_mcp.auth.flow import probe_session
from ubc_mcp.auth.manual import PlaywrightWindow, sign_in
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.auth.targets import CANVAS

from tests.live_session import live_canvas_session

pytestmark = pytest.mark.skipif(
    os.environ.get("UBC_LIVE_TESTS") != "1",
    reason="set UBC_LIVE_TESTS=1 to run live tests",
)


@pytest.mark.live
async def test_real_manual_sign_in(tmp_path):
    """Sign in by hand in the window and approve Duo. Duo trust is only
    reported, not asserted: UBC's Duo (checked 2026-12-12) goes straight back
    to Canvas without offering "remember this device", so there is often no
    device-trust cookie to find."""
    store = FileSessionStore(tmp_path)
    print(
        "A sign-in window is opening — sign in there and approve Duo.",
        file=sys.stderr, flush=True,
    )
    session = await sign_in(
        "livetest", CANVAS,
        sessions=store,
        window=PlaywrightWindow(),
        root=Path(tempfile.mkdtemp(prefix="ubc-live-")),
    )

    assert session.storage_state["cookies"], "no cookies captured"
    assert store.load("livetest", CANVAS.name) is not None, "session was not saved"
    assert await probe_session(session, CANVAS) is True
    trust = session.duo_trust_expires_at()
    print(f"Duo trust expires: {trust}", file=sys.stderr, flush=True)


@pytest.mark.live
async def test_second_call_reuses_the_session(tmp_path):
    """The second call must not open a window."""
    store = FileSessionStore(tmp_path)
    first = await live_canvas_session(store)
    second = await live_canvas_session(store)
    assert first.created_at == second.created_at  # reused, not signed in again
