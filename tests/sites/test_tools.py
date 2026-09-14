from datetime import date

import pytest

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.sites import registry, tools
from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.errors import SiteError, SiteLayoutChanged, UnknownCourse
from ubc_mcp.sites.model import Link, SiteItem
from ubc_mcp.sites.registry import CourseSite

TERM = Term(2026, "W", 1)
TODAY = date(2026, 9, 13)


class FakeFetcher:
    def __init__(self, pages: dict):
        self.pages = pages
        self.calls: list[str] = []

    async def get(self, url):
        self.calls.append(url)
        value = self.pages[url]
        if isinstance(value, Exception):
            raise value
        return value


def _items(course):
    return [
        SiteItem(course, "lecture", "Intro", date(2026, 9, 9), links=(Link("L1", "https://x/L1.pdf"),)),
        SiteItem(course, "due", "Assignment 1", date(2026, 9, 21), links=(Link("A1", "https://x/a1.pdf"),)),
        SiteItem(course, "exam", "Midterm 1", date(2026, 10, 16), detail="1.1 - 2.4"),
        SiteItem(course, "due", "Assignment 6", date(2026, 12, 4)),
        SiteItem(course, "lecture", "Slides 01: Intro", None),
    ]


def _site(course, url, parse=None):
    return CourseSite(course, url, (url,), parse or (lambda pages, term: _items(course)))


@pytest.fixture
def fake_sites(monkeypatch):
    sites = {
        "CPSC 340": _site("CPSC 340", "https://a/"),
        "CPSC 424": _site("CPSC 424", "https://b/"),
        "STAT 302": _site("STAT 302", "https://c/"),
    }
    monkeypatch.setattr(registry, "SITES", sites)
    monkeypatch.setattr(tools, "SITES", sites)
    return sites


async def test_schedule_sorts_by_date_with_undated_last(fake_sites):
    fetcher = FakeFetcher({"https://a/": b"<html>"})
    got = await tools.schedule(fetcher, "cpsc340", term=TERM)
    assert [row["title"] for row in got] == ["Intro", "Assignment 1", "Midterm 1", "Assignment 6", "Slides 01: Intro"]
    assert got[0]["links"] == [{"text": "L1", "url": "https://x/L1.pdf"}]
    assert fetcher.calls == ["https://a/"]


async def test_schedule_filters_by_kind(fake_sites):
    got = await tools.schedule(FakeFetcher({"https://a/": b""}), "CPSC 340", kind="due", term=TERM)
    assert [row["title"] for row in got] == ["Assignment 1", "Assignment 6"]


async def test_schedule_rejects_unknown_kind(fake_sites):
    with pytest.raises(SiteError, match="quiz"):
        await tools.schedule(FakeFetcher({"https://a/": b""}), "CPSC 340", kind="quiz", term=TERM)


async def test_schedule_unknown_course_lists_known(fake_sites):
    with pytest.raises(UnknownCourse, match="CPSC 340, CPSC 424, STAT 302"):
        await tools.schedule(FakeFetcher({}), "MATH 200", term=TERM)


async def test_schedule_defaults_to_the_current_term(fake_sites):
    seen = {}

    def parse(pages, term):
        seen["term"] = term
        return []

    fake_sites["CPSC 340"] = _site("CPSC 340", "https://a/", parse)
    await tools.schedule(FakeFetcher({"https://a/": b""}), "CPSC 340", today=date(2027, 2, 1))
    assert seen["term"] == Term(2026, "W", 2)


async def test_deadlines_fetches_only_enrolled_sites(fake_sites):
    fetcher = FakeFetcher({"https://a/": b"", "https://c/": b""})
    rows, unavailable = await tools.deadlines(
        fetcher, [("CPSC 340", TERM), ("STAT 302", TERM), ("MATH 200", TERM)], days=14, today=TODAY
    )
    assert sorted(fetcher.calls) == ["https://a/", "https://c/"]
    assert unavailable == []


async def test_deadlines_keeps_due_and_exam_inside_the_window(fake_sites):
    rows, _ = await tools.deadlines(FakeFetcher({"https://a/": b""}), [("CPSC 340", TERM)], days=40, today=TODAY)
    assert [(r["kind"], r["assignment"]) for r in rows] == [("due", "Assignment 1"), ("exam", "Midterm 1")]
    assert rows[0] == {
        "source": "site", "course": "CPSC 340", "kind": "due", "assignment": "Assignment 1",
        "due_at": "2026-09-21", "submitted": None, "url": "https://x/a1.pdf", "detail": None,
    }
    assert rows[1]["url"] is None and rows[1]["detail"] == "1.1 - 2.4"


async def test_deadlines_window_is_inclusive_and_excludes_the_past(fake_sites):
    rows, _ = await tools.deadlines(FakeFetcher({"https://a/": b""}), [("CPSC 340", TERM)], days=8, today=TODAY)
    assert [r["assignment"] for r in rows] == ["Assignment 1"]
    rows, _ = await tools.deadlines(FakeFetcher({"https://a/": b""}), [("CPSC 340", TERM)], days=7, today=TODAY)
    assert rows == []
    rows, _ = await tools.deadlines(FakeFetcher({"https://a/": b""}), [("CPSC 340", TERM)], days=100, today=date(2026, 9, 22))
    assert [r["assignment"] for r in rows] == ["Midterm 1", "Assignment 6"]


async def test_deadlines_reports_a_failed_site_and_keeps_the_others(fake_sites):
    def broken(pages, term):
        raise SiteLayoutChanged("CPSC 424", "https://b/", "the list")

    fake_sites["CPSC 424"] = _site("CPSC 424", "https://b/", broken)
    fetcher = FakeFetcher({
        "https://a/": b"", "https://b/": b"",
        "https://c/": ServiceUnreachable("https://c/ returned HTTP 503."),
    })
    rows, unavailable = await tools.deadlines(
        fetcher, [("CPSC 340", TERM), ("CPSC 424", TERM), ("STAT 302", TERM)], days=14, today=TODAY
    )
    assert [r["course"] for r in rows] == ["CPSC 340"]
    assert unavailable == [
        "CPSC 424: The CPSC 424 site's layout has changed: the list not found at https://b/.",
        "STAT 302: https://c/ returned HTTP 503.",
    ]
