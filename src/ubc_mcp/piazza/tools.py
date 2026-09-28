"""The tool bodies, as plain async functions over an injected client.

Nothing here signs in, builds a client or imports MCP; `server.py` owns all
three, so each of these is testable against a fake.
"""

from datetime import UTC, date, datetime, timedelta

from ..sites.dates import Term
from ..sites.registry import course_key
from . import shape
from .errors import PiazzaError

FEED_LIMIT = 30
PAGE_SIZE = 50
MAX_PAGES = 10


def piazza_term(term: Term) -> str:
    """Piazza's label for a UBC term. Piazza names the calendar year, so the
    January half of 2025W is "Winter Term 2 2026"."""
    if term.session == "S":
        return f"Summer {term.year}"
    year = term.year if term.part == 1 else term.year + 1
    return f"Winter Term {term.part} {year}"


async def _networks(client) -> list[dict]:
    status = await client.call("user.status")
    return (status or {}).get("networks") or []


def _resolve(networks: list[dict], course: str) -> str:
    """The network id for `course`: an id, or any spelling course_key knows.
    Past offerings share a key, so the most recently started one wins."""
    for net in networks:
        if net.get("id") == course:
            return course
    wanted = course_key(course)
    matches = [
        net for net in networks
        if wanted is not None and course_key(net.get("course_number") or "") == wanted
    ]
    if not matches:
        known = sorted({
            course_key(net.get("course_number") or "") or net.get("course_number") or "?"
            for net in networks
        })
        raise PiazzaError(
            f"No Piazza class matches '{course}'. Your Piazza classes: {', '.join(known)}."
        )
    return max(matches, key=lambda net: net.get("start_date") or "")["id"]


async def classes(client, *, current_only: bool = True, today: date | None = None,
                  full: bool = False) -> list[dict]:
    networks = await _networks(client)
    if current_only:
        label = piazza_term(Term.current(today or date.today()))
        networks = [net for net in networks if net.get("term") == label]
    return [shape.apply(shape.network, net, full=full) for net in networks]


def _updated(item: dict) -> datetime:
    try:
        return datetime.fromisoformat(item.get("updated") or "")
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)


async def feed(client, course: str, *, unread_only: bool = False, since_days: int = 7,
               limit: int = FEED_LIMIT, now: datetime | None = None,
               full: bool = False) -> list[dict]:
    """Posts updated in the last `since_days`, pinned first, then newest, at
    most `limit` of them.

    Piazza serves the feed newest first in pages, so this reads pages until
    one reaches past the window (pinned posts aside, which sit on top
    whatever their age), Piazza says there are no more, or `limit` is met.
    """
    nid = _resolve(await _networks(client), course)
    method = "network.filter_feed" if unread_only else "network.get_my_feed"
    extra = {"unread": 1} if unread_only else {}
    cutoff = (now or datetime.now(UTC)) - timedelta(days=since_days)

    items: list[dict] = []
    for page in range(MAX_PAGES):
        result = await client.call(
            method, nid=nid, limit=PAGE_SIZE, offset=page * PAGE_SIZE, sort="updated", **extra
        ) or {}
        batch = result.get("feed") or []
        items.extend(item for item in batch if _updated(item) >= cutoff)
        reached_past_window = any(
            not item.get("pin") and _updated(item) < cutoff for item in batch
        )
        if reached_past_window or not result.get("more") or len(items) >= limit:
            break

    items.sort(key=lambda item: (not item.get("pin"), -_updated(item).timestamp()))
    return [
        shape.apply(lambda raw: shape.feed_item(raw, nid), item, full=full)
        for item in items[:limit]
    ]


async def post(client, course: str, number: int, *, full: bool = False) -> dict:
    nid = _resolve(await _networks(client), course)
    raw = await client.call("content.get", nid=nid, cid=number)
    return shape.apply(lambda r: shape.post(r, nid), raw, full=full)


async def search(client, course: str, query: str, *, full: bool = False) -> list[dict]:
    nid = _resolve(await _networks(client), course)
    hits = await client.call("network.search", nid=nid, query=query)
    return [shape.apply(lambda raw: shape.search_hit(raw, nid), hit, full=full)
            for hit in hits or []]
