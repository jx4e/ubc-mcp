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
            FileCredentialProvider(FileCredentialStore(scratch)),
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


@pytest.mark.live
async def test_real_assignment_grade_announcement_and_module_shapes():
    """`test_real_courses_and_whats_due` only ever asserts against `courses`
    — `assignment`, `course_grade`, `announcement`, and `module` never meet
    real Canvas there. This is also the only test that exercises
    `announcements`, which is the one call that proves `context_codes[]`
    actually serialises acceptably to Canvas (a rejected param would have
    raised out of `paginate` before we get anywhere near the assertions
    below).

    Same principle as the other live test: assert against the RAW object,
    not the shaped one, since the shaped output can never fail regardless of
    what Canvas actually returns.
    """
    client = await _client()
    try:
        raw_courses = await tools.courses(client, full=True)
        if not raw_courses:
            pytest.skip("account has no active courses to check shapes against")
        course_id = raw_courses[0]["id"]
        course_code = raw_courses[0].get("course_code")

        # -- assignments --------------------------------------------------
        raw_assignments = await tools.assignments(client, course_id, full=True)
        print(f"\n{len(raw_assignments)} assignments in {course_code}",
              file=sys.stderr, flush=True)
        if not raw_assignments:
            print("  (no assignments to check field shapes against)",
                  file=sys.stderr, flush=True)
        for raw in raw_assignments:
            missing = {"name", "due_at", "points_possible", "html_url"} - raw.keys()
            assert not missing, (
                f"Canvas's real assignment object is missing {sorted(missing)}, "
                "which shape.assignment assumes exists — run "
                "_dev/capture_canvas.py and correct shape.py"
            )
            # include[]=submission is what makes `submitted` meaningful in
            # shape.assignment / whats_due. If Canvas silently stopped
            # honouring it, every assignment would read as unsubmitted —
            # which is exactly the failure whats_due exists to prevent — so
            # this must fail loudly rather than pass on a technicality.
            assert "submission" in raw, (
                "Canvas did not populate `submission` on a real assignment "
                "even with include[]=submission requested. shape.assignment "
                "and ubc_canvas_whats_due both assume it is present to "
                "determine whether work has been submitted; without it "
                "they would silently treat already-submitted work as due — "
                "run _dev/capture_canvas.py and correct shape.py or the "
                "include[] parameter."
            )

        # -- grades ---------------------------------------------------------
        raw_grades = await tools.grades(client, course_id, full=True)
        print(f"{len(raw_grades)} enrollments in {course_code}",
              file=sys.stderr, flush=True)
        if not raw_grades:
            print("  (no enrollments to check field shapes against)",
                  file=sys.stderr, flush=True)
        for raw in raw_grades:
            assert "grades" in raw, (
                "Canvas's real enrollment object has no `grades` sub-object, "
                "which shape.course_grade reads — run "
                "_dev/capture_canvas.py and correct shape.py"
            )
            grades = raw["grades"]
            assert isinstance(grades, dict), (
                f"Canvas's real enrollment `grades` is {type(grades).__name__}, "
                "not the object shape.course_grade reads — correct shape.py"
            )
            # `current_score` is optional, not guaranteed: a former/completed
            # course's grades block carries only `html_url` and none of the
            # score keys. shape.course_grade reads it with .get(), so this must
            # not require presence — but when a score IS there, shape must
            # surface exactly it rather than silently dropping it.
            shaped = shape.course_grade(raw)
            if "current_score" in grades:
                assert shaped["current_score"] == grades["current_score"], (
                    "shape.course_grade did not surface the enrollment's real "
                    "current_score — correct shape.py"
                )

        # -- announcements ----------------------------------------------
        # Reaching this line at all is the proof that context_codes[]
        # serialises acceptably to Canvas: a rejected query param raises out
        # of client.paginate before any of these assertions run.
        raw_announcements = await tools.announcements(client, course_id, full=True)
        print(f"{len(raw_announcements)} announcements in {course_code}",
              file=sys.stderr, flush=True)
        if not raw_announcements:
            print("  (course genuinely has no announcements to check "
                  "field shapes against)", file=sys.stderr, flush=True)
        for raw in raw_announcements:
            missing = {"title", "posted_at", "context_code"} - raw.keys()
            assert not missing, (
                f"Canvas's real announcement object is missing {sorted(missing)}, "
                "which shape.announcement assumes exists — run "
                "_dev/capture_canvas.py and correct shape.py"
            )

        # -- modules --------------------------------------------------------
        raw_modules = await tools.modules(client, course_id, full=True)
        print(f"{len(raw_modules)} modules in {course_code}",
              file=sys.stderr, flush=True)
        if not raw_modules:
            print("  (no modules to check field shapes against)",
                  file=sys.stderr, flush=True)
        for raw in raw_modules:
            assert "name" in raw, (
                "Canvas's real module object has no `name`, which "
                "shape.module assumes exists — run _dev/capture_canvas.py "
                "and correct shape.py"
            )
            items = raw.get("items")
            if items:
                for item in items:
                    missing = {"title", "type"} - item.keys()
                    assert not missing, (
                        f"Canvas's real module item is missing {sorted(missing)}, "
                        "which shape.module assumes exists — run "
                        "_dev/capture_canvas.py and correct shape.py"
                    )
    finally:
        await client.aclose()
