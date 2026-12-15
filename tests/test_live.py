"""End-to-end against real CWL and Duo, with a human at the keyboard.

    UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s

The `-s` is not optional: pytest swallows the "sign-in window is opening"
notice without it. A browser window opens; sign in there by hand and approve
the Duo prompt, ticking "remember this device" (the test checks for Duo's
device-trust cookie). Never runs in CI.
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
    """Sign in by hand in the window. On the Duo prompt, tick "remember this
    device" (or "Yes, this is my device") before approving: the last assertion
    checks Duo's device-trust cookie, which Duo only sets when you do."""
    store = FileSessionStore(tmp_path)
    print(
        "A sign-in window is opening — sign in there. On the Duo prompt, tick "
        "\"remember this device\" before approving, or this test fails.",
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
    assert trust is not None, "no Duo device-trust record in the session"


@pytest.mark.live
async def test_second_call_reuses_the_session(tmp_path):
    """The second call must not open a window."""
    store = FileSessionStore(tmp_path)
    first = await live_canvas_session(store)
    second = await live_canvas_session(store)
    assert first.created_at == second.created_at  # reused, not signed in again
