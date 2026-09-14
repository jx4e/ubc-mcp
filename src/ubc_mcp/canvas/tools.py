"""The tool bodies, as plain async functions over an injected client.

Nothing here constructs a client, authenticates, or imports MCP — `server.py`
owns all three. That separation is what lets every one of these be tested
against a fake with no network and no MCP client in the loop.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from ..auth.errors import SessionExpired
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


def _raise_if_fanout_failed(results: list) -> None:
    """Distinguish a partial failure (fine, filtered by the caller) from a
    total one (not fine: it must not read as an empty, plausible result).

    A `SessionExpired` is re-raised unconditionally, even alongside a
    surviving course: `with_canvas`'s one-retry-and-reauthenticate machinery
    only ever sees exceptions that escape the tool function, so swallowing it
    here as a mere partial failure would bypass that machinery entirely.

    Otherwise, if every result is an exception, the first is re-raised
    rather than letting the caller's filter reduce the whole fan-out to `[]`
    -- for `whats_due` in particular, that would turn a Canvas outage or
    rate limit into a missed deadline rather than a visible error.
    """
    for result in results:
        if isinstance(result, SessionExpired):
            raise result
    if results and all(isinstance(result, BaseException) for result in results):
        raise results[0]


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
    _raise_if_fanout_failed(results)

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

    now = datetime.now(UTC)
    start = (now - timedelta(days=since_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Canvas's documented default is end_date = start_date + 28 days, which
    # for a since_days beyond that would end up in the past and silently
    # drop the newest announcements. Always send an explicit end_date.
    end = (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = await client.paginate(
        "/api/v1/announcements",
        **{"context_codes[]": codes, "start_date": start, "end_date": end},
    )
    return [shape.apply(shape.announcement, item, full=full) for item in raw]


async def modules(client, course_id: int, *, full: bool = False) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/modules", **{"include[]": "items"}
    )
    return [shape.apply(shape.module, item, full=full) for item in raw]


def _due_within(due_at: str | None, *, days: int) -> bool:
    """True when a due date is in the future and inside the window.

    Canvas returns ISO-8601 with a trailing Z, which `fromisoformat` accepts
    only from Python 3.11 onward; this project requires 3.12.
    """
    if not due_at:
        return False
    try:
        due = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return False
    now = datetime.now(UTC)
    return now <= due <= now + timedelta(days=days)


async def whats_due(
    client, *, days: int = 14, full: bool = False, listing: list[dict] | None = None
) -> list[dict]:
    """Unsubmitted work due in the next `days`, across every active course.

    Exists because this is the question worth asking most often and costs N+1
    round-trips otherwise: one call to list courses, then one per course. The
    fan-out is concurrent and a single failing course is skipped rather than
    losing the rest. A caller that already holds the course listing (the
    cross-source digest) passes it in to save the round-trip.
    """
    if listing is None:
        listing = await courses(client)
    if not listing:
        return []

    results = await _gather_capped(
        [assignments(client, c["id"], full=full) for c in listing]
    )
    _raise_if_fanout_failed(results)

    rows: list[dict] = []
    for course_row, result in zip(listing, results):
        if isinstance(result, BaseException):
            continue
        for item in result:
            due_at = item.get("due_at")
            submitted = item.get("submitted")
            if full:
                submission = item.get("submission") or {}
                submitted = bool(submission.get("submitted_at"))
            if submitted or not _due_within(due_at, days=days):
                continue
            row = {
                "course": course_row["course_code"],
                "assignment": item.get("name"),
                "due_at": due_at,
                "points_possible": item.get("points_possible"),
                "url": item.get("url") or item.get("html_url"),
            }
            if full:
                row["raw"] = item
            rows.append(row)

    rows.sort(key=lambda row: row["due_at"])
    return rows
