from datetime import UTC, datetime, timedelta

from ubc_mcp import digest
from ubc_mcp.sites import registry, tools as site_tools
from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.model import Link, SiteItem
from ubc_mcp.sites.registry import CourseSite


def _iso(days_from_now: float, hour: int = 6) -> str:
    when = datetime.now(UTC) + timedelta(days=days_from_now)
    return when.replace(hour=hour, minute=59, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeCanvas:
    def __init__(self, pages):
        self._pages = pages
        self.calls = []

    async def paginate(self, path, **params):
        self.calls.append(path)
        return self._pages[path]


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    async def get(self, url):
        self.calls.append(url)
        return self.pages[url]


def _canvas():
    return FakeCanvas({
        "/api/v1/courses": [
            {"id": 1, "course_code": "CPSC_V 340/540 101/102 2026W1", "name": "ML", "term": {"name": "2026W1_V"}},
            {"id": 2, "course_code": "STAT_V 302 101 2026W1", "name": "Prob", "term": {"name": "2026W1_V"}},
            {"id": 3, "course_code": "WS.SAP", "name": "Athlete portal", "term": {"name": "Default Term"}},
        ],
        "/api/v1/courses/1/assignments": [],
        "/api/v1/courses/2/assignments": [{
            "id": 9, "name": "WebWork 2", "due_at": _iso(2), "points_possible": 5.0,
            "html_url": "https://canvas.ubc.ca/ww2", "submission": {"submitted_at": None},
        }],
        "/api/v1/courses/3/assignments": [],
    })


def _today():
    return datetime.now(digest.VANCOUVER).date()


def _install_sites(monkeypatch, today):
    seen = {}

    def parse_340(pages, term):
        seen["term"] = term
        return [SiteItem(
            "CPSC 340", "due", "Assignment 1", today + timedelta(days=3),
            links=(Link("A1", "https://x/a1.pdf"),),
        )]

    sites = {
        "CPSC 340": CourseSite("CPSC 340", "https://a/", ("https://a/",), parse_340),
        "STAT 302": CourseSite("STAT 302", "https://c/", ("https://c/",), lambda p, t: []),
    }
    monkeypatch.setattr(registry, "SITES", sites)
    monkeypatch.setattr(site_tools, "SITES", sites)
    return seen


def _fetcher():
    return FakeFetcher({"https://a/": b"", "https://c/": b""})


async def test_whats_due_interleaves_canvas_and_site_rows_by_date(monkeypatch):
    _install_sites(monkeypatch, _today())
    got = await digest.whats_due(_canvas(), _fetcher(), days=14)
    assert [(r["source"], r["assignment"]) for r in got["items"]] == [
        ("canvas", "WebWork 2"), ("site", "Assignment 1"),
    ]
    assert got["unavailable"] == []
    canvas_row = got["items"][0]
    assert canvas_row["kind"] == "assignment" and canvas_row["submitted"] is False
    assert canvas_row["course"] == "STAT_V 302 101 2026W1"


def test_sort_key_treats_a_bare_date_as_end_of_that_vancouver_day():
    """06:59Z on Oct 6 is 23:59 PDT on Oct 5 — the same minute as the bare
    date's key — and 07:00Z is the first minute of Oct 6."""
    rows = [
        {"source": "canvas", "due_at": "2026-10-06T07:00:00Z"},
        {"source": "site", "due_at": "2026-10-05"},
        {"source": "canvas", "due_at": "2026-10-05T18:00:00Z"},
    ]
    rows.sort(key=digest.sort_key)
    assert [r["due_at"] for r in rows] == ["2026-10-05T18:00:00Z", "2026-10-05", "2026-10-06T07:00:00Z"]
    assert digest.sort_key({"due_at": "2026-10-05"}) == digest.sort_key({"due_at": "2026-10-06T06:59:00Z"})


async def test_whats_due_lists_canvas_courses_once_and_passes_the_term(monkeypatch):
    seen = _install_sites(monkeypatch, _today())
    canvas = _canvas()
    await digest.whats_due(canvas, _fetcher())
    assert canvas.calls.count("/api/v1/courses") == 1
    assert seen["term"] == Term(2026, "W", 1)


async def test_whats_due_full_keeps_raw_canvas_rows(monkeypatch):
    _install_sites(monkeypatch, _today())
    got = await digest.whats_due(_canvas(), _fetcher(), full=True)
    canvas_rows = [r for r in got["items"] if r["source"] == "canvas"]
    assert "raw" in canvas_rows[0]
