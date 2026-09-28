"""End-to-end against real Piazza, signed in through real Canvas.

    UBC_LIVE_TESTS=1 uv run pytest tests/piazza/test_live_piazza.py -v -s

Reuses your saved Canvas session (~/.ubc-mcp), signing in again only if it
has expired; the `-s` is so a sign-in URL can reach you if it has. The
Piazza session it launches is kept in memory, never saved. Checks the one
thing the unit fixtures cannot: that Piazza still answers in the shape
shape.py assumes. Never runs in CI.
"""

import os
import sys

import pytest

from ubc_mcp.auth.flow import ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS
from ubc_mcp.canvas.client import CanvasClient
from ubc_mcp.piazza import tools
from ubc_mcp.piazza.client import PiazzaClient
from ubc_mcp.piazza.launch import sign_in
from ubc_mcp.server import current_user_id

pytestmark = pytest.mark.skipif(
    os.environ.get("UBC_LIVE_TESTS") != "1",
    reason="set UBC_LIVE_TESTS=1 to run live tests",
)


class AnnouncingSurface:
    def __init__(self):
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", file=sys.stderr, flush=True)
        return handle


@pytest.fixture
async def piazza():
    user_id = current_user_id()
    canvas_session = await ensure_session(
        user_id, CANVAS,
        sessions=FileSessionStore(),
        credentials=ChainCredentialProvider([
            EnvCredentialProvider(),
            FileCredentialProvider(FileCredentialStore()),
        ]),
        surface=AnnouncingSurface(),
    )
    canvas = CanvasClient(canvas_session)
    try:
        session = await sign_in(canvas, user_id)
    finally:
        await canvas.aclose()
    client = PiazzaClient(session)
    yield client
    await client.aclose()


async def test_launch_signs_in_and_lists_classes(piazza):
    classes = await tools.classes(piazza, current_only=False)
    assert classes, "a successful launch should list at least the launching class"
    assert all(set(c) == {"id", "course", "name", "term"} for c in classes)


async def test_feed_and_search_return_shaped_rows(piazza):
    current = await tools.classes(piazza)
    assert current, "no Piazza class this term"
    course = current[0]["id"]
    rows = await tools.feed(piazza, course, since_days=60)
    for row in rows:
        assert isinstance(row["number"], int)
        assert row["url"].startswith("https://piazza.com/class/")
    await tools.search(piazza, course, "the")
