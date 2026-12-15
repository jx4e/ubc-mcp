"""Shared helper for live tests and _dev scripts: a real Canvas session.

Reuses the saved session when it still works; otherwise opens the real
sign-in window so a human can sign in. Never takes or stores a password.
"""

import sys
import tempfile
from pathlib import Path

from ubc_mcp.auth.flow import probe_session
from ubc_mcp.auth.manual import PlaywrightWindow, sign_in
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import SessionStore
from ubc_mcp.auth.targets import CANVAS


async def live_canvas_session(store: SessionStore, user_id: str = "livetest") -> Session:
    session = store.load(user_id, CANVAS.name)
    if session is not None and await probe_session(session, CANVAS):
        return session
    print("A sign-in window is opening — sign in there.", file=sys.stderr, flush=True)
    return await sign_in(
        user_id, CANVAS,
        sessions=store,
        window=PlaywrightWindow(),
        root=Path(tempfile.mkdtemp(prefix="ubc-live-")),
    )
