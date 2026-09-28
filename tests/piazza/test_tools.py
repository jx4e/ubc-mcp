from datetime import UTC, date, datetime

import pytest

from ubc_mcp.piazza import tools
from ubc_mcp.piazza.errors import PiazzaError
from ubc_mcp.sites.dates import Term

from .fixtures import NETWORKS, NID_340, feed_item, post_raw, search_hit

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


class FakePiazza:
    """Replays results by method; records every call."""

    def __init__(self, results=None):
        self.results = {"user.status": {"networks": NETWORKS}, **(results or {})}
        self.calls = []

    async def call(self, method, **params):
        self.calls.append((method, params))
        return self.results[method]


def test_piazza_term_labels_match_what_piazza_uses():
    assert tools.piazza_term(Term(2026, "W", 1)) == "Winter Term 1 2026"
    assert tools.piazza_term(Term(2025, "W", 2)) == "Winter Term 2 2026"
    assert tools.piazza_term(Term(2025, "S", 1)) == "Summer 2025"


async def test_classes_current_only_keeps_this_terms_classes():
    got = await tools.classes(FakePiazza(), today=date(2026, 9, 27))
    assert [c["course"] for c in got] == [
        "CPSC_V 340/540 101/102 2026W1", "STAT_V 302 101 2026W1", "CPSC 424",
    ]


async def test_classes_can_list_every_class():
    got = await tools.classes(FakePiazza(), current_only=False, today=date(2026, 9, 27))
    assert len(got) == len(NETWORKS)


@pytest.mark.parametrize("spelling", ["CPSC 340", "cpsc340", "CPSC_V 340/540 101/102 2026W1", NID_340])
async def test_course_resolves_to_the_latest_matching_class(spelling):
    client = FakePiazza({"network.get_my_feed": {"feed": []}})
    await tools.feed(client, spelling, now=NOW)
    assert client.calls[-1][1]["nid"] == NID_340  # not the 2024 offering


async def test_unknown_course_lists_the_current_classes():
    with pytest.raises(PiazzaError) as err:
        await tools.feed(FakePiazza(), "MATH 999", now=NOW)
    message = str(err.value)
    assert "MATH 999" in message
    assert "CPSC 424" in message


async def test_feed_keeps_the_window_and_puts_pinned_first():
    feed = [
        feed_item(3, "new question", "2026-09-26T10:00:00Z"),
        feed_item(1, "welcome", "2026-09-24T10:00:00Z", pin=1, type_="note"),
        feed_item(2, "old question", "2026-09-01T10:00:00Z"),
    ]
    client = FakePiazza({"network.get_my_feed": {"feed": feed}})
    got = await tools.feed(client, "CPSC 340", since_days=7, now=NOW)
    assert [p["number"] for p in got] == [1, 3]
    assert client.calls[-1][0] == "network.get_my_feed"


async def test_feed_unread_only_asks_piazza_for_unread_posts():
    client = FakePiazza({"network.filter_feed": {"feed": [
        feed_item(3, "new", "2026-09-26T10:00:00Z", is_new=True),
    ]}})
    got = await tools.feed(client, "CPSC 340", unread_only=True, now=NOW)
    assert [p["number"] for p in got] == [3]
    method, params = client.calls[-1]
    assert method == "network.filter_feed"
    assert params["unread"] == 1


async def test_feed_full_returns_raw_items():
    raw = feed_item(3, "new", "2026-09-26T10:00:00Z")
    client = FakePiazza({"network.get_my_feed": {"feed": [raw]}})
    assert await tools.feed(client, "CPSC 340", full=True, now=NOW) == [raw]


async def test_post_fetches_by_number_and_shapes():
    client = FakePiazza({"content.get": post_raw()})
    got = await tools.post(client, "CPSC 340", 66)
    assert client.calls[-1] == ("content.get", {"nid": NID_340, "cid": 66})
    assert got["instructor_answer"] == "Yes, it is negated."


async def test_search_returns_shaped_hits():
    client = FakePiazza({"network.search": [search_hit(66, "Assignment deadline")]})
    got = await tools.search(client, "CPSC 340", "assignment")
    assert client.calls[-1] == ("network.search", {"nid": NID_340, "query": "assignment"})
    assert [h["number"] for h in got] == [66]


class PagedPiazza(FakePiazza):
    """Serves a feed in pages by offset, like Piazza's `more` flag."""

    def __init__(self, items):
        super().__init__()
        self.items = items

    async def call(self, method, **params):
        if method == "user.status":
            return await super().call(method, **params)
        self.calls.append((method, params))
        start, size = params["offset"], params["limit"]
        return {"feed": self.items[start:start + size], "more": start + size < len(self.items)}


async def test_feed_reads_further_pages_while_posts_are_inside_the_window(monkeypatch):
    monkeypatch.setattr(tools, "PAGE_SIZE", 5)
    items = [feed_item(100 - i, f"p{i}", "2026-09-26T10:00:00Z") for i in range(12)]
    items += [feed_item(50, "old", "2026-08-01T10:00:00Z")]
    client = PagedPiazza(items)
    got = await tools.feed(client, "CPSC 340", since_days=7, limit=50, now=NOW)
    assert len(got) == 12
    offsets = [params["offset"] for method, params in client.calls if method != "user.status"]
    assert offsets == [0, 5, 10]


async def test_feed_stops_paging_once_a_page_reaches_past_the_window(monkeypatch):
    monkeypatch.setattr(tools, "PAGE_SIZE", 5)
    items = [feed_item(100 - i, f"p{i}", "2026-09-26T10:00:00Z") for i in range(3)]
    items += [feed_item(90 - i, "old", "2026-08-01T10:00:00Z") for i in range(20)]
    client = PagedPiazza(items)
    await tools.feed(client, "CPSC 340", since_days=7, now=NOW)
    offsets = [params["offset"] for method, params in client.calls if method != "user.status"]
    assert offsets == [0]


async def test_feed_caps_results_at_limit(monkeypatch):
    monkeypatch.setattr(tools, "PAGE_SIZE", 10)
    items = [feed_item(100 - i, f"p{i}", "2026-09-26T10:00:00Z") for i in range(40)]
    client = PagedPiazza(items)
    got = await tools.feed(client, "CPSC 340", since_days=7, limit=15, now=NOW)
    assert len(got) == 15
