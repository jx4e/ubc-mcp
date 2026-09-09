"""End-to-end against real Canvas.

    UBC_LIVE_TESTS=1 uv run pytest tests/canvas/test_live_canvas.py -v -s

The `-s` is not optional: a sign-in URL may be printed and pytest swallows
stdout without it. Never runs in CI.
"""

import os
import sys
import tempfile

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
from ubc_mcp.canvas import shape, tools
from ubc_mcp.canvas.client import CanvasClient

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


async def _client():
    scratch = tempfile.mkdtemp(prefix="ubc-canvas-live-")
    surface = AnnouncingSurface()
    session = await ensure_session(
        "livetest", CANVAS,
        sessions=FileSessionStore(scratch),
        credentials=ChainCredentialProvider([
            EnvCredentialProvider(),
            FileCredentialProvider(FileCredentialStore(scratch), surface),
        ]),
        surface=surface,
    )
    return CanvasClient(session)


@pytest.mark.live
async def test_real_courses_and_whats_due():
    client = await _client()
    try:
        # Check the RAW Canvas response, not the shaped one. shape.course()
        # unconditionally builds {"id": raw.get("id"), ...} for every key it
        # returns, so `set(shape.course(raw))` is always exactly
        # {"id", "course_code", "name", "term"} no matter what `raw` is —
        # asserting on the shaped output can never fail, even if Canvas's
        # real field names are completely different. The real question is
        # whether Canvas's raw object actually has the keys shape.course
        # assumes it does.
        raw_courses = await tools.courses(client, full=True)
        print(f"\n{len(raw_courses)} active courses", file=sys.stderr, flush=True)
        for raw in raw_courses:
            missing = {"id", "course_code", "name", "term"} - raw.keys()
            assert not missing, (
                f"Canvas's real course object is missing {sorted(missing)}, "
                "which shape.course assumes exists — run "
                "_dev/capture_canvas.py and correct shape.py"
            )
            if raw["term"] is not None:
                assert "name" in raw["term"], (
                    "shape.course reads term['name'], but Canvas's real "
                    "term object has no such key — correct shape.py"
                )

        courses = [shape.course(raw) for raw in raw_courses]
        for course in courses:
            print(f"  {course['course_code']}: {course['name']}",
                  file=sys.stderr, flush=True)

        due = await tools.whats_due(client, days=30)
        print(f"{len(due)} items due in 30 days", file=sys.stderr, flush=True)
        for row in due[:10]:
            print(f"  {row['due_at']}  {row['course']}  {row['assignment']}",
                  file=sys.stderr, flush=True)
    finally:
        await client.aclose()
