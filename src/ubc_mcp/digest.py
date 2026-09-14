"""What's due, across Canvas and the course websites, as one sorted list.

The Canvas half is `canvas.tools.whats_due`, unchanged. The site half is
`sites.tools.deadlines` over the sites whose course appears in the user's
active Canvas enrolments, so a student not in CPSC 340 never sees its
deadlines, and each site gets its term from the Canvas course code.
"""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from .canvas import tools as canvas_tools
from .sites import tools as site_tools
from .sites.dates import Term
from .sites.registry import course_key

VANCOUVER = ZoneInfo("America/Vancouver")


def sort_key(row: dict) -> datetime:
    """A bare date (a site deadline) sorts as 23:59 that day in Vancouver."""
    due = row["due_at"]
    if len(due) == 10:
        return datetime.combine(date.fromisoformat(due), time(23, 59), tzinfo=VANCOUVER)
    return datetime.fromisoformat(due.replace("Z", "+00:00"))


def _enrolled(listing: list[dict], today: date) -> list[tuple[str, Term]]:
    out = []
    for course in listing:
        code = course.get("course_code") or ""
        key = course_key(code)
        if key is None:
            continue
        try:
            term = Term.from_code(code)
        except ValueError:
            term = Term.current(today)
        out.append((key, term))
    return out


async def whats_due(
    canvas_client, fetcher, *, days: int = 14, full: bool = False, today: date | None = None
) -> dict:
    today = today or datetime.now(VANCOUVER).date()
    listing = await canvas_tools.courses(canvas_client)
    canvas_rows = await canvas_tools.whats_due(canvas_client, days=days, full=full, listing=listing)
    items = [
        {"source": "canvas", "kind": "assignment", "submitted": False, **row}
        for row in canvas_rows
    ]
    site_rows, unavailable = await site_tools.deadlines(
        fetcher, _enrolled(listing, today), days=days, today=today
    )
    items.extend(site_rows)
    items.sort(key=sort_key)
    return {"items": items, "unavailable": unavailable}
