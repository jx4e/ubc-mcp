"""The tool bodies, as plain async functions over an injected fetcher.

Nothing here constructs a fetcher or imports MCP — `server.py` owns both —
so every function is testable with a fake and no network.
"""

import asyncio
from datetime import date, timedelta

from .dates import Term
from .errors import SiteError, UnknownCourse
from .model import KINDS, SiteItem
from .registry import SITES, CourseSite, course_key

DEADLINE_KINDS = ("due", "exam")


async def fetch_site(fetcher, site: CourseSite) -> dict[str, bytes]:
    contents = await asyncio.gather(*(fetcher.get(url) for url in site.pages))
    return dict(zip(site.pages, contents))


def _sort_key(item: SiteItem) -> tuple:
    return (item.date is None, item.date or date.min, KINDS.index(item.kind))


def site_row(item: SiteItem) -> dict:
    """The what's-due row shape, shared with the Canvas half of the digest.
    A site gives a date but no time and cannot know whether you submitted."""
    return {
        "source": "site",
        "course": item.course,
        "kind": item.kind,
        "assignment": item.title,
        "due_at": item.date.isoformat() if item.date else None,
        "submitted": None,
        "url": item.links[0].url if item.links else None,
        "detail": item.detail,
    }


async def schedule(
    fetcher, course: str, *, kind: str | None = None,
    term: Term | None = None, today: date | None = None,
) -> list[dict]:
    key = course_key(course)
    if key is None or key not in SITES:
        raise UnknownCourse(course, sorted(SITES))
    if kind is not None and kind not in KINDS:
        raise SiteError(f"Unknown kind '{kind}'. Known: {', '.join(KINDS)}.")
    site = SITES[key]
    term = term or Term.current(today or date.today())
    items = site.parse(await fetch_site(fetcher, site), term)
    if kind is not None:
        items = [item for item in items if item.kind == kind]
    return [item.to_dict() for item in sorted(items, key=_sort_key)]


async def _site_items(fetcher, site: CourseSite, term: Term) -> list[SiteItem]:
    return site.parse(await fetch_site(fetcher, site), term)


async def deadlines(
    fetcher, enrolled: list[tuple[str, Term]], *, days: int, today: date,
) -> tuple[list[dict], list[str]]:
    """Deadlines and exams within `days` of `today`, for the enrolled courses
    that have a site. A failing site is named in the second value, never
    silently dropped: an empty list must not read as "nothing due"."""
    targets = [(SITES[key], term) for key, term in enrolled if key in SITES]
    results = await asyncio.gather(
        *(_site_items(fetcher, site, term) for site, term in targets),
        return_exceptions=True,
    )
    end = today + timedelta(days=days)
    rows: list[dict] = []
    unavailable: list[str] = []
    for (site, _), result in zip(targets, results):
        if isinstance(result, Exception):
            unavailable.append(f"{site.course}: {result}")
            continue
        for item in result:
            if item.kind in DEADLINE_KINDS and item.date and today <= item.date <= end:
                rows.append(site_row(item))
    rows.sort(key=lambda row: row["due_at"])
    return rows, unavailable
