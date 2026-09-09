"""The tool bodies, as plain async functions over an injected client.

Nothing here constructs a client, authenticates, or imports MCP — `server.py`
owns all three. That separation is what lets every one of these be tested
against a fake with no network and no MCP client in the loop.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from . import shape

FANOUT_LIMIT = 8


async def _gather_capped(coros: list) -> list:
    """Run coroutines with a concurrency cap, returning results and exceptions.

    A single failing course must not lose the others, so exceptions come back
    as values for the caller to filter.
    """
    semaphore = asyncio.Semaphore(FANOUT_LIMIT)

    async def guarded(coro):
        async with semaphore:
            return await coro

    return await asyncio.gather(*(guarded(c) for c in coros), return_exceptions=True)


async def courses(client, *, active_only: bool = True, full: bool = False) -> list[dict]:
    params: dict[str, Any] = {"include[]": "term"}
    if active_only:
        params["enrollment_state"] = "active"
    raw = await client.paginate("/api/v1/courses", **params)
    return [shape.apply(shape.course, item, full=full) for item in raw]


async def assignments(client, course_id: int, *, full: bool = False) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/assignments", **{"include[]": "submission"}
    )
    return [shape.apply(shape.assignment, item, full=full) for item in raw]


async def _enrolment_grades(client, course_id: int, full: bool) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/enrollments", user_id="self"
    )
    return [shape.apply(shape.course_grade, item, full=full) for item in raw]


async def grades(client, course_id: int | None = None, *, full: bool = False) -> list[dict]:
    """Coursework scores. NOT an official grade — UBC's final grades are in
    Workday, and a Canvas current score can omit unmarked work entirely."""
    if course_id is not None:
        return await _enrolment_grades(client, course_id, full)

    listing = await courses(client)
    codes = {c["id"]: c["course_code"] for c in listing}
    results = await _gather_capped(
        [_enrolment_grades(client, c["id"], full) for c in listing]
    )

    out: list[dict] = []
    for course_row, result in zip(listing, results):
        if isinstance(result, BaseException):
            continue
        for row in result:
            if not full:
                row = {**row, "course": codes.get(course_row["id"])}
            out.append(row)
    return out


async def announcements(
    client, course_id: int | None = None, *, since_days: int = 14, full: bool = False
) -> list[dict]:
    """Recent announcements. Canvas addresses these by context code rather than
    by course path, and rejects the call with no codes at all — so an account
    with no active courses returns early rather than asking."""
    if course_id is not None:
        codes = [f"course_{course_id}"]
    else:
        listing = await courses(client)
        codes = [f"course_{c['id']}" for c in listing]
        if not codes:
            return []

    start = (datetime.now(UTC) - timedelta(days=since_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    raw = await client.paginate(
        "/api/v1/announcements", **{"context_codes[]": codes, "start_date": start}
    )
    return [shape.apply(shape.announcement, item, full=full) for item in raw]


async def modules(client, course_id: int, *, full: bool = False) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/modules", **{"include[]": "items"}
    )
    return [shape.apply(shape.module, item, full=full) for item in raw]
