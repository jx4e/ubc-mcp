# Course Sites Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read three public course websites (CPSC 340, CPSC 424, STAT 302) into one item shape, expose a per-course schedule tool, and fold their deadlines into a cross-source `ubc_whats_due`.

**Architecture:** One small parser per site produces `SiteItem`s; a shared toolkit handles fetching, dates, and nesting-safe HTML cell reading. `sites/tools.py` holds the tool bodies as plain async functions over an injected fetcher; `digest.py` merges the Canvas and site halves of what's due. `server.py` registers two tools and retires `ubc_canvas_whats_due`.

**Tech Stack:** Python 3.12, httpx, BeautifulSoup (html.parser), pytest + pytest-asyncio (asyncio_mode=auto).

**Spec:** `docs/superpowers/specs/2026-09-13-course-sites-design.md`

## Global Constraints

- Python `>=3.12`; async throughout; `httpx>=0.27`; `beautifulsoup4>=4.12`. No new dependencies.
- Read-only: GET only. No cookies are ever attached to a course-site request.
- No Playwright import anywhere under `ubc_mcp/sites/` or in `digest.py`.
- A parser that cannot find its anchor structure raises `SiteLayoutChanged`; it never returns `[]` for a changed layout.
- Fixtures under `tests/sites/fixtures/` are the real public pages captured 2026-09-13; parsers are tested against them.
- Tool return values contain no cookies or session material.
- Run tests with `uv run pytest`.

---

### Task 1: Model and errors

**Files:**
- Create: `src/ubc_mcp/sites/__init__.py` (empty)
- Create: `src/ubc_mcp/sites/model.py`
- Create: `src/ubc_mcp/sites/errors.py`
- Create: `tests/sites/__init__.py` (empty)
- Test: `tests/sites/test_model.py`

**Interfaces:**
- Produces: `Kind`, `KINDS`, `Link(text, url)`, `SiteItem(course, kind, title, date, links=(), detail=None).to_dict()`, `SiteError`, `SiteLayoutChanged(course, url, expected)`, `UnknownCourse(text, known)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_model.py
from datetime import date

from ubc_mcp.sites.errors import SiteError, SiteLayoutChanged, UnknownCourse
from ubc_mcp.sites.model import KINDS, Link, SiteItem


def test_to_dict_serialises_date_and_links():
    item = SiteItem(
        course="CPSC 340", kind="release", title="Assignment 1",
        date=date(2026, 9, 9),
        links=(Link("Assignment 1 (pdf)", "https://x/a1.pdf"),),
        detail=None,
    )
    assert item.to_dict() == {
        "course": "CPSC 340", "kind": "release", "title": "Assignment 1",
        "date": "2026-09-09",
        "links": [{"text": "Assignment 1 (pdf)", "url": "https://x/a1.pdf"}],
        "detail": None,
    }


def test_to_dict_keeps_undated_items_undated():
    item = SiteItem(course="CPSC 424", kind="lecture", title="Slides 01: Intro", date=None)
    assert item.to_dict()["date"] is None
    assert item.to_dict()["links"] == []


def test_kinds_are_the_five_from_the_spec():
    assert KINDS == ("lecture", "release", "due", "exam", "note")


def test_layout_changed_message_names_course_and_url():
    exc = SiteLayoutChanged("CPSC 340", "https://x/", "the schedule table")
    assert isinstance(exc, SiteError)
    assert str(exc) == (
        "The CPSC 340 site's layout has changed: the schedule table not found at https://x/."
    )


def test_unknown_course_lists_known_ones():
    exc = UnknownCourse("MATH 200", ["CPSC 340", "STAT 302"])
    assert "MATH 200" in str(exc)
    assert "CPSC 340, STAT 302" in str(exc)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_model.py -v`
Expected: FAIL with `ModuleNotFoundError: ubc_mcp.sites`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/__init__.py
```
(empty file)

```python
# src/ubc_mcp/sites/model.py
"""The one shape every course-site parser produces.

Three sites, three layouts, one output. Nothing downstream of a parser knows
which site an item came from beyond `course`.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

Kind = Literal["lecture", "release", "due", "exam", "note"]
KINDS: tuple[str, ...] = ("lecture", "release", "due", "exam", "note")


@dataclass(frozen=True)
class Link:
    text: str
    url: str  # always absolute


@dataclass(frozen=True)
class SiteItem:
    course: str          # "CPSC 340"
    kind: Kind
    title: str           # "Assignment 2", "Least Squares", "Midterm 1"
    date: date | None    # None for undated material
    links: tuple[Link, ...] = ()
    detail: str | None = None

    def to_dict(self) -> dict:
        return {
            "course": self.course,
            "kind": self.kind,
            "title": self.title,
            "date": self.date.isoformat() if self.date else None,
            "links": [{"text": link.text, "url": link.url} for link in self.links],
            "detail": self.detail,
        }
```

```python
# src/ubc_mcp/sites/errors.py
"""Course-site failures. Every message is a sentence a user can act on."""


class SiteError(Exception):
    """Base for every course-site failure."""


class SiteLayoutChanged(SiteError):
    """A parser could not find the structure it was written against."""

    def __init__(self, course: str, url: str, expected: str) -> None:
        super().__init__(
            f"The {course} site's layout has changed: {expected} not found at {url}."
        )
        self.course = course
        self.url = url


class UnknownCourse(SiteError):
    """No site is registered for this course."""

    def __init__(self, text: str, known: list[str]) -> None:
        super().__init__(
            f"No course site is known for '{text}'. Known: {', '.join(known)}."
        )
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_model.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/__init__.py src/ubc_mcp/sites/model.py src/ubc_mcp/sites/errors.py tests/sites/__init__.py tests/sites/test_model.py
git commit -m "feat(sites): add the SiteItem model and error hierarchy"
```

---

### Task 2: Terms and dates

**Files:**
- Create: `src/ubc_mcp/sites/dates.py`
- Test: `tests/sites/test_dates.py`

**Interfaces:**
- Produces: `Term(year, session, part)` with `Term.from_code(str) -> Term` (raises `ValueError`), `Term.current(today) -> Term`, `.start() -> date`, `.code -> str`; `resolve(month, day, term) -> date`; `parse_month_day(text, term) -> date | None`; `parse_iso(text) -> date | None`; `find_long_dates(text) -> list[date]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_dates.py
from datetime import date

import pytest

from ubc_mcp.sites.dates import Term, find_long_dates, parse_iso, parse_month_day, resolve


def test_term_from_canvas_code():
    assert Term.from_code("CPSC_V 340/540 101/102 2026W1") == Term(2026, "W", 1)
    assert Term.from_code("2027S2") == Term(2027, "S", 2)


def test_term_from_code_rejects_garbage():
    with pytest.raises(ValueError):
        Term.from_code("Default Term")


@pytest.mark.parametrize("today,expected", [
    (date(2026, 9, 13), Term(2026, "W", 1)),
    (date(2026, 12, 31), Term(2026, "W", 1)),
    (date(2027, 1, 5), Term(2026, "W", 2)),
    (date(2027, 4, 30), Term(2026, "W", 2)),
    (date(2027, 5, 1), Term(2027, "S", 1)),
    (date(2027, 7, 15), Term(2027, "S", 2)),
])
def test_term_current_by_calendar_date(today, expected):
    assert Term.current(today) == expected


def test_term_start_and_code():
    assert Term(2026, "W", 1).start() == date(2026, 9, 1)
    assert Term(2026, "W", 2).start() == date(2027, 1, 1)
    assert Term(2026, "S", 1).start() == date(2026, 5, 1)
    assert Term(2026, "S", 2).start() == date(2026, 7, 1)
    assert Term(2026, "W", 1).code == "2026W1"


def test_resolve_uses_the_term_start_year():
    assert resolve(9, 21, Term(2026, "W", 1)) == date(2026, 9, 21)
    assert resolve(12, 4, Term(2026, "W", 1)) == date(2026, 12, 4)


def test_resolve_rolls_forward_when_far_before_term_start():
    """A W2 page listing "Dec 20" means the December just before term, but a
    W1 page listing "Jan 5" cannot mean eight months before term."""
    assert resolve(12, 20, Term(2026, "W", 2)) == date(2026, 12, 20)
    assert resolve(1, 5, Term(2026, "W", 1)) == date(2027, 1, 5)


def test_parse_month_day_handles_weekday_prefix_and_no_year():
    term = Term(2026, "W", 1)
    assert parse_month_day("Sep 9", term) == date(2026, 9, 9)
    assert parse_month_day("Friday, Sep 11", term) == date(2026, 9, 11)
    assert parse_month_day("September 9th", term) == date(2026, 9, 9)
    assert parse_month_day("Final", term) is None
    assert parse_month_day("", term) is None


def test_parse_iso_tolerates_unpadded_days():
    assert parse_iso("(due 2026-10-2)") == date(2026, 10, 2)
    assert parse_iso("2026-09-25") == date(2026, 9, 25)
    assert parse_iso("no date here") is None


def test_find_long_dates_in_prose():
    text = "(Tentative) October 6, 2026 and November 3, 2026"
    assert find_long_dates(text) == [date(2026, 10, 6), date(2026, 11, 3)]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_dates.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/dates.py
"""Turn the dates course pages actually print into `date`s.

CPSC 340 prints "Sep 21" with no year; STAT 302 prints "Friday, Sep 11";
CPSC 424 prints "2026-10-2" and "October 6, 2026". A `Term` supplies the
year for the yearless forms.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

TERM_CODE = re.compile(r"(\d{4})([WS])([12])")
MONTH_DAY = re.compile(r"\b([A-Za-z]{3})[A-Za-z]*\.?\s+(\d{1,2})(?!\d)")
ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
LONG = re.compile(r"\b([A-Za-z]{3})[A-Za-z]*\s+(\d{1,2}),\s*(\d{4})\b")


@dataclass(frozen=True)
class Term:
    year: int      # the academic year's first calendar year: 2026 for 2026W1 and 2026W2
    session: str   # "W" (Winter) or "S" (Summer)
    part: int      # 1 or 2

    @classmethod
    def from_code(cls, text: str) -> "Term":
        """From "2026W1", or any string containing one (a Canvas course code)."""
        match = TERM_CODE.search(text)
        if match is None:
            raise ValueError(f"No term code like 2026W1 in {text!r}.")
        return cls(int(match.group(1)), match.group(2), int(match.group(3)))

    @classmethod
    def current(cls, today: date) -> "Term":
        if today.month >= 9:
            return cls(today.year, "W", 1)
        if today.month <= 4:
            return cls(today.year - 1, "W", 2)
        if today.month <= 6:
            return cls(today.year, "S", 1)
        return cls(today.year, "S", 2)

    def start(self) -> date:
        if self.session == "W":
            return date(self.year, 9, 1) if self.part == 1 else date(self.year + 1, 1, 1)
        return date(self.year, 5, 1) if self.part == 1 else date(self.year, 7, 1)

    @property
    def code(self) -> str:
        return f"{self.year}{self.session}{self.part}"


def resolve(month: int, day: int, term: Term) -> date:
    """The date a yearless month-day means in this term: the term's starting
    year, unless that lands more than a month before the term starts."""
    start = term.start()
    candidate = date(start.year, month, day)
    if candidate < start - timedelta(days=31):
        candidate = date(start.year + 1, month, day)
    return candidate


def parse_month_day(text: str, term: Term) -> date | None:
    for match in MONTH_DAY.finditer(text or ""):
        month = MONTHS.get(match.group(1).lower())
        if month is None:
            continue  # a weekday name, or any other word before a number
        try:
            return resolve(month, int(match.group(2)), term)
        except ValueError:
            return None
    return None


def parse_iso(text: str) -> date | None:
    match = ISO.search(text or "")
    if match is None:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def find_long_dates(text: str) -> list[date]:
    """Every "October 6, 2026" in a run of prose, in order."""
    found = []
    for match in LONG.finditer(text or ""):
        month = MONTHS.get(match.group(1).lower())
        if month is None:
            continue
        try:
            found.append(date(int(match.group(3)), month, int(match.group(2))))
        except ValueError:
            continue
    return found
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_dates.py -v`
Expected: all passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/dates.py tests/sites/test_dates.py
git commit -m "feat(sites): add Term and the date forms course pages print"
```

---

### Task 3: Nesting-safe HTML helpers

**Files:**
- Create: `src/ubc_mcp/sites/html.py`
- Test: `tests/sites/test_html.py`

**Interfaces:**
- Consumes: `Link` from Task 1.
- Produces: `soup(bytes) -> BeautifulSoup`; `own_text(cell) -> str`; `own_links(cell, base_url) -> list[Link]`; `table_by_headers(doc, *required) -> tuple[Tag, list[str]] | None`; `rows(table) -> list[list[Tag]]`; `column(headers, name) -> int | None`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_html.py
from ubc_mcp.sites import html
from ubc_mcp.sites.model import Link

UNCLOSED = b"""
<table>
<tr><th>Date</th><th>Slides</th><th>Homework</th></tr>
<tr><td>Sep 9</td><td> <a href="slides/L1.pdf">Intro</a>
<td> <a href="https://x/a1.pdf">Assignment 1 (pdf)</a><br> Assignment 0 due </td>
</td></tr>
</table>
"""


def _row():
    doc = html.soup(UNCLOSED)
    table, headers = html.table_by_headers(doc, "Date", "Homework")
    return headers, html.rows(table)[0]


def test_cells_are_found_in_document_order_despite_nesting():
    headers, cells = _row()
    assert headers == ["date", "slides", "homework"]
    assert [html.own_text(c) for c in cells] == ["Sep 9", "Intro", "Assignment 1 (pdf) Assignment 0 due"]


def test_own_links_attributes_a_link_to_its_nearest_cell_and_absolutises():
    _, cells = _row()
    assert html.own_links(cells[1], "https://site/~c/") == [Link("Intro", "https://site/~c/slides/L1.pdf")]
    assert html.own_links(cells[2], "https://site/~c/") == [Link("Assignment 1 (pdf)", "https://x/a1.pdf")]


def test_own_text_skips_comments():
    doc = html.soup(b"<table><tr><td>A<!-- hidden --> B</td></tr></table>")
    cell = doc.find("td")
    assert html.own_text(cell) == "A B"


def test_table_by_headers_returns_none_when_missing():
    doc = html.soup(b"<table><tr><th>Name</th></tr></table>")
    assert html.table_by_headers(doc, "Date") is None


def test_column_finds_a_header_by_substring():
    assert html.column(["class #", "date", "assessments"], "class") == 0
    assert html.column(["class #", "date"], "topic") is None
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_html.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/html.py
"""BeautifulSoup helpers that survive sloppy markup.

CPSC 340's schedule never closes its slide cells, so under html.parser every
later cell in the row nests inside the slide cell. `own_text` and `own_links`
attribute a string or anchor to the *nearest* enclosing cell, which gives the
right answer for well-formed and unclosed tables alike.
"""

from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, Tag

from .model import Link

CELL = ["td", "th"]


def soup(content: bytes) -> BeautifulSoup:
    """Bytes in, so BeautifulSoup honours the page's own charset declaration
    (CPSC 424 is Latin-1 with no charset header)."""
    return BeautifulSoup(content, "html.parser")


def _collapse(text: str) -> str:
    return " ".join(text.split())


def own_text(cell: Tag) -> str:
    parts = []
    for string in cell.find_all(string=True):
        if isinstance(string, Comment):
            continue
        if string.find_parent(CELL) is not cell:
            continue
        parts.append(str(string))
    return _collapse(" ".join(parts))


def own_links(cell: Tag, base_url: str) -> list[Link]:
    out = []
    for anchor in cell.find_all("a", href=True):
        if anchor.find_parent(CELL) is not cell:
            continue
        out.append(Link(_collapse(anchor.get_text(" ", strip=True)), urljoin(base_url, anchor["href"])))
    return out


def table_by_headers(doc: BeautifulSoup, *required: str) -> tuple[Tag, list[str]] | None:
    """The first table whose header row mentions every `required` word.
    Returns the table and its lowercased header texts, in column order."""
    for table in doc.find_all("table"):
        first = table.find("tr")
        if first is None:
            continue
        headers = [own_text(c).lower() for c in first.find_all(CELL)]
        if all(any(word.lower() in h for h in headers) for word in required):
            return table, headers
    return None


def rows(table: Tag) -> list[list[Tag]]:
    """Data rows as cells in document order, header row skipped."""
    out = []
    for tr in table.find_all("tr")[1:]:
        cells = tr.find_all(CELL)
        if cells:
            out.append(cells)
    return out


def column(headers: list[str], name: str) -> int | None:
    for index, header in enumerate(headers):
        if name.lower() in header:
            return index
    return None
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_html.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/html.py tests/sites/test_html.py
git commit -m "feat(sites): add nesting-safe table and link helpers"
```

---

### Task 4: Fetcher

**Files:**
- Create: `src/ubc_mcp/sites/fetch.py`
- Test: `tests/sites/test_fetch.py`

**Interfaces:**
- Produces: `SiteFetcher(client=None)` with `async get(url) -> bytes`, `async aclose()`. Raises `ServiceUnreachable` (from `ubc_mcp.auth.errors`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_fetch.py
import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.sites.fetch import SiteFetcher


def _fetcher(handler):
    return SiteFetcher(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_get_returns_the_raw_bytes():
    latin1 = "caf\xe9".encode("latin-1")
    fetcher = _fetcher(lambda req: httpx.Response(200, content=latin1))
    assert await fetcher.get("https://site/") == latin1


async def test_get_sends_no_cookies():
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie")
        return httpx.Response(200, content=b"ok")

    await _fetcher(handler).get("https://site/")
    assert seen["cookie"] is None


async def test_non_2xx_is_service_unreachable_with_status():
    fetcher = _fetcher(lambda req: httpx.Response(503, content=b""))
    with pytest.raises(ServiceUnreachable, match="503"):
        await fetcher.get("https://site/")


async def test_network_error_is_service_unreachable():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(ServiceUnreachable):
        await _fetcher(handler).get("https://site/")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_fetch.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/fetch.py
"""HTTP GET for public course pages. No cookies, no session, no browser."""

import httpx

from ..auth.errors import ServiceUnreachable

REQUEST_TIMEOUT = 15.0
USER_AGENT = "ubc-mcp course-site reader"


class SiteFetcher:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            )
        return self._client

    async def get(self, url: str) -> bytes:
        """Raw bytes, so the parser can let BeautifulSoup pick the charset."""
        try:
            response = await self._http().get(url)
        except httpx.HTTPError as exc:
            raise ServiceUnreachable(
                f"Could not fetch {url}: {exc.__class__.__name__}."
            ) from exc
        if not 200 <= response.status_code < 300:
            raise ServiceUnreachable(f"{url} returned HTTP {response.status_code}.")
        return response.content

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_fetch.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/fetch.py tests/sites/test_fetch.py
git commit -m "feat(sites): add the cookie-free page fetcher"
```

---

### Task 5: CPSC 340 parser

**Files:**
- Create: `src/ubc_mcp/sites/cs340.py`
- Test: `tests/sites/test_cs340.py`
- Uses fixture: `tests/sites/fixtures/cs340_index.html` (already committed)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `COURSE = "CPSC 340"`, `HOME`, `PAGES`, `parse(pages: dict[str, bytes], term: Term) -> list[SiteItem]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_cs340.py
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from ubc_mcp.sites import cs340
from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.errors import SiteLayoutChanged
from ubc_mcp.sites.model import Link

FIXTURES = Path(__file__).parent / "fixtures"
TERM = Term(2026, "W", 1)


@pytest.fixture(scope="module")
def items():
    return cs340.parse({cs340.HOME: (FIXTURES / "cs340_index.html").read_bytes()}, TERM)


def _find(items, kind, title):
    return [i for i in items if i.kind == kind and i.title == title]


def test_counts_by_kind(items):
    counts = Counter(i.kind for i in items)
    assert counts["lecture"] == 35
    assert counts["release"] == 6
    assert counts["due"] == 4
    assert counts["exam"] == 1
    assert counts["note"] >= 8


def test_assignment_1_release_carries_both_links(items):
    (release,) = _find(items, "release", "Assignment 1")
    assert release.date == date(2026, 9, 9)
    assert release.links == (
        Link("Assignment 1 (pdf)", "https://www.students.cs.ubc.ca/~cs-340/homework/a1.pdf"),
        Link("Assignment 1 (tex/code/data)", "https://www.students.cs.ubc.ca/~cs-340/homework/a1_code_data.zip"),
    )


def test_assignment_1_due_is_paired_with_its_release_links(items):
    (due,) = _find(items, "due", "Assignment 1")
    (release,) = _find(items, "release", "Assignment 1")
    assert due.date == date(2026, 9, 21)
    assert due.links == release.links


def test_lecture_has_slides_first_then_readings(items):
    (lecture,) = _find(items, "lecture", "Motivation and Syllabus")
    assert lecture.date == date(2026, 9, 9)
    assert lecture.links[0] == Link("Motivation and Syllabus", "https://www.students.cs.ubc.ca/~cs-340/slides/L1.pdf")
    assert any(l.text == "What is Machine Learning?" for l in lecture.links[1:])
    assert all("homework/" not in l.url for l in lecture.links)


def test_no_class_rows_are_notes_not_lectures(items):
    (holiday,) = _find(items, "note", "No Class: Thanksgiving")
    assert holiday.date == date(2026, 10, 12)


def test_final_tbd_is_an_undated_exam(items):
    (final,) = _find(items, "exam", "Final")
    assert final.date is None
    assert final.detail == "TBD"


def test_missing_table_raises_layout_changed():
    with pytest.raises(SiteLayoutChanged, match="CPSC 340"):
        cs340.parse({cs340.HOME: b"<html><body><h1>CPSC 340</h1></body></html>"}, TERM)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_cs340.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/cs340.py
"""CPSC 340: one page, one schedule table.

Columns: Date | Slides | Related Readings and Links | Homework and Notes.
Releases are links ("Assignment 2 (pdf)"); deadlines are bare text
("Assignment 1 due") in the same column on a later row. Dates carry no year.
The slide cells are never closed, hence the `own_*` helpers.
"""

import re
from dataclasses import replace

from . import dates, html
from .dates import Term
from .errors import SiteLayoutChanged
from .model import SiteItem

COURSE = "CPSC 340"
HOME = "https://www.students.cs.ubc.ca/~cs-340/"
PAGES = (HOME,)

ASSIGNMENT = re.compile(r"Assignment\s+(\d+)", re.I)
DUE = re.compile(r"Assignment\s+(\d+)\s+due", re.I)
EXAM = re.compile(r"\b(midterm|final)\b", re.I)
NO_CLASS = re.compile(r"^no class", re.I)


def parse(pages: dict[str, bytes], term: Term) -> list[SiteItem]:
    doc = html.soup(pages[HOME])
    found = html.table_by_headers(doc, "Date", "Homework")
    if found is None:
        raise SiteLayoutChanged(COURSE, HOME, "the schedule table")
    table, _ = found

    items: list[SiteItem] = []
    release_links: dict[str, tuple] = {}
    for cells in html.rows(table):
        if len(cells) < 4:
            continue
        date_cell, slides_cell, readings_cell, homework_cell = cells[:4]
        date_text = html.own_text(date_cell)
        when = dates.parse_month_day(date_text, term)
        slides_text = html.own_text(slides_cell)
        slides_links = html.own_links(slides_cell, HOME)

        if when is None:
            # "Final | TBD": a row whose date cell is a name, not a date.
            if date_text:
                items.append(SiteItem(COURSE, "exam", date_text, None, detail=slides_text or None))
            continue

        if slides_links:
            links = tuple(slides_links + html.own_links(readings_cell, HOME))
            items.append(SiteItem(COURSE, "lecture", slides_links[0].text, when, links=links))
        elif slides_text and EXAM.search(slides_text) and not NO_CLASS.match(slides_text):
            items.append(SiteItem(COURSE, "exam", slides_text, when))
        elif slides_text:
            items.append(SiteItem(COURSE, "note", slides_text, when))

        homework_text = html.own_text(homework_cell)
        for match in DUE.finditer(homework_text):
            items.append(SiteItem(COURSE, "due", f"Assignment {match.group(1)}", when))

        by_assignment: dict[str, list] = {}
        for link in html.own_links(homework_cell, HOME):
            match = ASSIGNMENT.match(link.text)
            if match:
                by_assignment.setdefault(match.group(1), []).append(link)
            else:
                items.append(SiteItem(COURSE, "note", link.text, when, links=(link,)))
        for number, links in by_assignment.items():
            title = f"Assignment {number}"
            release_links[title] = tuple(links)
            items.append(SiteItem(COURSE, "release", title, when, links=tuple(links)))

    # A deadline row has no link of its own; hand it the release's, so
    # "what's due" can return the PDF.
    return [
        replace(item, links=release_links.get(item.title, ())) if item.kind == "due" else item
        for item in items
    ]
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_cs340.py -v`
Expected: all passed. If `test_counts_by_kind` fails only on the numbers, print `Counter(i.kind for i in items)` and the lecture/note titles, confirm against the fixture by eye (40 data rows: 4 "No Class" notes, 1 Final row, 35 dated rows with a slides link), and correct the assertion — the fixture is the ground truth.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/cs340.py tests/sites/test_cs340.py
git commit -m "feat(sites): parse the CPSC 340 schedule table"
```

---

### Task 6: CPSC 424 parser

**Files:**
- Create: `src/ubc_mcp/sites/cs424.py`
- Test: `tests/sites/test_cs424.py`
- Uses fixtures: `cs424_index.html`, `cs424_assn_index.html`, `cs424_slide_index.html`

**Interfaces:**
- Produces: `COURSE = "CPSC 424"`, `HOME`, `ASSIGNMENTS`, `SLIDES`, `PAGES`, `parse(pages, term)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_cs424.py
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from ubc_mcp.sites import cs424
from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.errors import SiteLayoutChanged
from ubc_mcp.sites.model import Link

FIXTURES = Path(__file__).parent / "fixtures"
TERM = Term(2026, "W", 1)


def _pages():
    return {
        cs424.HOME: (FIXTURES / "cs424_index.html").read_bytes(),
        cs424.ASSIGNMENTS: (FIXTURES / "cs424_assn_index.html").read_bytes(),
        cs424.SLIDES: (FIXTURES / "cs424_slide_index.html").read_bytes(),
    }


@pytest.fixture(scope="module")
def items():
    return cs424.parse(_pages(), TERM)


def _find(items, kind, title):
    return [i for i in items if i.kind == kind and i.title == title]


def test_counts_by_kind(items):
    counts = Counter(i.kind for i in items)
    assert counts["due"] == 7
    assert counts["exam"] == 2
    assert counts["lecture"] == 3
    assert counts["release"] == 0


def test_assignment_1_has_its_pdf_and_date(items):
    (a1,) = _find(items, "due", "Assignment 1")
    assert a1.date == date(2026, 9, 25)
    assert a1.links == (Link("Assignment 1", "https://www.students.cs.ubc.ca/~cs-424/Assignments/A1/A1_2026.pdf"),)


def test_assignment_2_unpadded_day_and_no_link(items):
    (a2,) = _find(items, "due", "Assignment 2")
    assert a2.date == date(2026, 10, 2)
    assert a2.links == ()


def test_commented_out_old_years_are_ignored(items):
    assert all(i.date is None or i.date.year == 2026 for i in items if i.kind == "due")


def test_midterms_come_from_the_administrative_table(items):
    (m1,) = _find(items, "exam", "Midterm 1")
    (m2,) = _find(items, "exam", "Midterm 2")
    assert (m1.date, m2.date) == (date(2026, 10, 6), date(2026, 11, 3))
    assert m1.detail == "(Tentative)"


def test_slides_are_undated_lectures(items):
    (intro,) = _find(items, "lecture", "Slides 01: Intro")
    assert intro.date is None
    assert intro.links == (Link("Intro", "https://www.students.cs.ubc.ca/~cs-424/Slides/1_Intro.pdf"),)


def test_missing_assignment_list_raises_layout_changed():
    pages = _pages()
    pages[cs424.ASSIGNMENTS] = b"<html><body><h1>Assignments</h1></body></html>"
    with pytest.raises(SiteLayoutChanged, match="CPSC 424"):
        cs424.parse(pages, TERM)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_cs424.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/cs424.py
"""CPSC 424: a hub page with the coursework on sub-pages.

Deadlines: `assn_index.html`, one <li> per assignment, "(due 2026-10-2)".
Midterms: the Administrative table on the home page, as prose.
Slides: `slide_index.html`, undated "Slides 01 : Intro" links.
Last year's entries are HTML comments, which BeautifulSoup keeps out of both
`get_text` and `find_all("a")`.
"""

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import dates
from .dates import Term
from .errors import SiteLayoutChanged
from .html import soup
from .model import Link, SiteItem

COURSE = "CPSC 424"
HOME = "https://www.students.cs.ubc.ca/~cs-424/"
ASSIGNMENTS = HOME + "assn_index.html"
SLIDES = HOME + "slide_index.html"
PAGES = (HOME, ASSIGNMENTS, SLIDES)

ASSIGNMENT = re.compile(r"Assignment\s+(\d+)", re.I)
DUE = re.compile(r"\(\s*due\s+(\d{4}-\d{1,2}-\d{1,2})\s*\)", re.I)
MIDTERMS_LABEL = re.compile(r"^\s*Midterms?\s*$", re.I)
SLIDE_LABEL = re.compile(r"Slides\s+(\d+)", re.I)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def parse(pages: dict[str, bytes], term: Term) -> list[SiteItem]:
    items = _assignments(soup(pages[ASSIGNMENTS]))
    items += _midterms(soup(pages[HOME]))
    items += _slides(soup(pages[SLIDES]))
    return items


def _assignments(doc: BeautifulSoup) -> list[SiteItem]:
    entries = [li for li in doc.find_all("li") if ASSIGNMENT.search(li.get_text(" ", strip=True))]
    if not entries:
        raise SiteLayoutChanged(COURSE, ASSIGNMENTS, "the assignment list")
    out = []
    for li in entries:
        text = _collapse(li.get_text(" ", strip=True))
        title = f"Assignment {ASSIGNMENT.search(text).group(1)}"
        due = DUE.search(text)
        when = dates.parse_iso(due.group(1)) if due else None
        links = tuple(
            Link(_collapse(a.get_text(" ", strip=True)), urljoin(ASSIGNMENTS, a["href"]))
            for a in li.find_all("a", href=True)
            if ASSIGNMENT.match(a.get_text(" ", strip=True))
        )
        out.append(SiteItem(COURSE, "due", title, when, links=links))
    return out


def _midterms(doc: BeautifulSoup) -> list[SiteItem]:
    label = doc.find(["td", "th"], string=MIDTERMS_LABEL)
    value = label.find_next_sibling("td") if label is not None else None
    if value is None:
        return []
    text = _collapse(value.get_text(" ", strip=True))
    detail = "(Tentative)" if "tentative" in text.lower() else None
    return [
        SiteItem(COURSE, "exam", f"Midterm {n}", when, detail=detail)
        for n, when in enumerate(dates.find_long_dates(text), start=1)
    ]


def _slides(doc: BeautifulSoup) -> list[SiteItem]:
    out = []
    for anchor in doc.find_all("a", href=True):
        label = anchor.find_previous(string=SLIDE_LABEL)
        if label is None or "slides/" not in anchor["href"].lower():
            continue
        number = SLIDE_LABEL.search(label).group(1)
        text = _collapse(anchor.get_text(" ", strip=True))
        link = Link(text, urljoin(SLIDES, anchor["href"]))
        out.append(SiteItem(COURSE, "lecture", f"Slides {number}: {text}", None, links=(link,)))
    return out
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_cs424.py -v`
Expected: all passed. If `_slides` returns nothing, open the fixture and check whether the label string is inside the same element as the anchor (adjust `SLIDE_LABEL` / the `find_previous` search); the fixture is the ground truth.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/cs424.py tests/sites/test_cs424.py
git commit -m "feat(sites): parse the CPSC 424 assignments, midterms and slides"
```

---

### Task 7: STAT 302 parser

**Files:**
- Create: `src/ubc_mcp/sites/stat302.py`
- Test: `tests/sites/test_stat302.py`
- Uses fixtures: `stat302_schedule.html`, `stat302_modules.html`

**Interfaces:**
- Produces: `COURSE = "STAT 302"`, `HOME`, `SCHEDULE`, `MODULES`, `PAGES`, `parse(pages, term)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_stat302.py
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from ubc_mcp.sites import stat302
from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.errors import SiteLayoutChanged

FIXTURES = Path(__file__).parent / "fixtures"
TERM = Term(2026, "W", 1)


def _pages():
    return {
        stat302.SCHEDULE: (FIXTURES / "stat302_schedule.html").read_bytes(),
        stat302.MODULES: (FIXTURES / "stat302_modules.html").read_bytes(),
    }


@pytest.fixture(scope="module")
def items():
    return stat302.parse(_pages(), TERM)


def _find(items, kind, title):
    return [i for i in items if i.kind == kind and i.title == title]


def test_counts_by_kind(items):
    counts = Counter(i.kind for i in items)
    assert counts["lecture"] == 22
    assert counts["due"] == 7
    assert counts["exam"] == 2


def test_checkpoint_has_date_and_coverage_detail(items):
    (cp1,) = _find(items, "due", "Checkpoint 1")
    assert cp1.date == date(2026, 9, 25)
    assert cp1.detail == "on 1.2 - 1.4"


def test_midterm_is_an_exam_with_coverage(items):
    (m1,) = _find(items, "exam", "Midterm 1")
    assert m1.date == date(2026, 10, 16)
    assert m1.detail == "1.1 - 2.4.0"


def test_holiday_rows_are_skipped(items):
    assert not [i for i in items if i.date == date(2026, 10, 12)]


def test_lecture_carries_chapter_and_slides_for_its_number(items):
    (l1,) = _find(items, "lecture", "Course Intro, Set Theory")
    assert l1.date == date(2026, 9, 11)
    assert l1.detail == "Chapter 1.1"
    assert [l.text for l in l1.links] == ["HTML", "PDF BLANK", "PDF ANNOTATED"]
    assert l1.links[0].url == "https://ubc-stat.github.io/stat-302/slides/lecture01.html"


def test_lecture_without_slides_yet_has_no_links(items):
    (l5,) = _find(items, "lecture", "Conditional Probability, Independence")
    assert l5.links == ()


def test_missing_table_raises_layout_changed():
    pages = _pages()
    pages[stat302.SCHEDULE] = b"<html><body><h1>Schedule</h1></body></html>"
    with pytest.raises(SiteLayoutChanged, match="STAT 302"):
        stat302.parse(pages, TERM)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_stat302.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/stat302.py
"""STAT 302: a Quarto site with a schedule table and a slides list.

Schedule columns: Class # | Date | Topic | Chapter | Assessments. Checkpoints
and midterms both live in Assessments. Holiday rows have a date and nothing
else. `modules.html` lists slides by lecture number, which is the class number.
"""

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import dates, html
from .dates import Term
from .errors import SiteLayoutChanged
from .model import Link, SiteItem

COURSE = "STAT 302"
HOME = "https://ubc-stat.github.io/stat-302/"
SCHEDULE = HOME + "pages/schedule.html"
MODULES = HOME + "pages/modules.html"
PAGES = (SCHEDULE, MODULES)

EXAM = re.compile(r"\b(midterm|final)\b", re.I)
LECTURE = re.compile(r"Lecture\s+(\d+)", re.I)
TITLE_WITH_DETAIL = re.compile(r"^(.*?)\s*\((.*)\)\s*$")


def parse(pages: dict[str, bytes], term: Term) -> list[SiteItem]:
    slides = _slides_by_lecture(html.soup(pages[MODULES]))
    doc = html.soup(pages[SCHEDULE])
    found = html.table_by_headers(doc, "Date", "Assessments")
    if found is None:
        raise SiteLayoutChanged(COURSE, SCHEDULE, "the schedule table")
    table, headers = found
    columns = {name: html.column(headers, name) for name in ("class", "date", "topic", "chapter", "assessments")}
    if columns["date"] is None or columns["assessments"] is None:
        raise SiteLayoutChanged(COURSE, SCHEDULE, "the Date and Assessments columns")

    items: list[SiteItem] = []
    for cells in html.rows(table):
        def cell(name: str) -> str:
            index = columns[name]
            return html.own_text(cells[index]) if index is not None and index < len(cells) else ""

        when = dates.parse_month_day(cell("date"), term)
        if when is None:
            continue
        topic, chapter, assessment = cell("topic"), cell("chapter"), cell("assessments")
        if topic:
            items.append(SiteItem(
                COURSE, "lecture", topic, when,
                links=tuple(slides.get(cell("class"), ())),
                detail=f"Chapter {chapter}" if chapter else None,
            ))
        if assessment:
            match = TITLE_WITH_DETAIL.match(assessment)
            title, detail = (match.group(1), match.group(2)) if match else (assessment, None)
            kind = "exam" if EXAM.search(title) else "due"
            items.append(SiteItem(COURSE, kind, title, when, detail=detail))
    return items


def _slides_by_lecture(doc: BeautifulSoup) -> dict[str, list[Link]]:
    out: dict[str, list[Link]] = {}
    for li in doc.find_all("li"):
        match = LECTURE.search(li.get_text(" ", strip=True))
        if match is None:
            continue
        out[match.group(1)] = [
            Link(" ".join(a.get_text(" ", strip=True).split()), urljoin(MODULES, a["href"]))
            for a in li.find_all("a", href=True)
        ]
    return out
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_stat302.py -v`
Expected: all passed. If the lecture count differs, list the lecture titles: the fixture has 24 numbered classes, of which two (Oct 16 and Nov 20) have an empty topic because they are midterms — so 22 lectures. Correct the assertion only if the fixture disagrees.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/stat302.py tests/sites/test_stat302.py
git commit -m "feat(sites): parse the STAT 302 schedule and slides"
```

---

### Task 8: Registry and course keys

**Files:**
- Create: `src/ubc_mcp/sites/registry.py`
- Test: `tests/sites/test_registry.py`

**Interfaces:**
- Consumes: the three parser modules' `COURSE`, `HOME`, `PAGES`, `parse`.
- Produces: `CourseSite(course, home, pages, parse)`, `SITES: dict[str, CourseSite]`, `course_key(text) -> str | None`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_registry.py
import pytest

from ubc_mcp.sites.registry import SITES, course_key


@pytest.mark.parametrize("text,expected", [
    ("CPSC_V 340/540 101/102 2026W1", "CPSC 340"),
    ("CPSC_V 424 101 2026W1", "CPSC 424"),
    ("STAT_V 302 101 2026W1", "STAT 302"),
    ("cpsc340", "CPSC 340"),
    ("CPSC 340", "CPSC 340"),
    ("cpsc-340", "CPSC 340"),
    ("stat 302 probability", "STAT 302"),
    ("[Former Version] Academic Integrity Foundations (2025)", None),
    ("WS LIBRARY CITATION TUTORIAL UBC-V", None),
    ("WS.SAP", None),
    ("", None),
])
def test_course_key_normalises_every_spelling(text, expected):
    assert course_key(text) == expected


def test_registry_has_the_three_sites_keyed_by_course():
    assert set(SITES) == {"CPSC 340", "CPSC 424", "STAT 302"}
    for key, site in SITES.items():
        assert site.course == key
        assert site.pages and all(p.startswith("https://") for p in site.pages)
        assert callable(site.parse)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_registry.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/registry.py
"""Which courses have a site parser, and how a course is spelled.

Adding a course is a parser module plus one record here.
"""

import re
from dataclasses import dataclass
from typing import Callable

from . import cs340, cs424, stat302
from .dates import Term
from .model import SiteItem

Parser = Callable[[dict[str, bytes], Term], list[SiteItem]]

# "CPSC_V 340/540 101/102 2026W1": subject before _V, first number after it.
CANVAS_CODE = re.compile(r"^([A-Z]{2,5})_V\s+(\d{3})")
# "cpsc340", "CPSC 340", "cpsc-340", "stat 302 probability"
LOOSE = re.compile(r"^\s*([A-Za-z]{2,5})[\s_-]*(\d{3})(?!\d)")


@dataclass(frozen=True)
class CourseSite:
    course: str
    home: str
    pages: tuple[str, ...]
    parse: Parser


def course_key(text: str) -> str | None:
    match = CANVAS_CODE.match(text or "") or LOOSE.match(text or "")
    if match is None:
        return None
    return f"{match.group(1).upper()} {match.group(2)}"


SITES: dict[str, CourseSite] = {
    site.course: site
    for site in (
        CourseSite(cs340.COURSE, cs340.HOME, cs340.PAGES, cs340.parse),
        CourseSite(cs424.COURSE, cs424.HOME, cs424.PAGES, cs424.parse),
        CourseSite(stat302.COURSE, stat302.HOME, stat302.PAGES, stat302.parse),
    )
}
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_registry.py -v`
Expected: all passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/registry.py tests/sites/test_registry.py
git commit -m "feat(sites): register the three course sites and normalise course keys"
```

---

### Task 9: Site tool bodies

**Files:**
- Create: `src/ubc_mcp/sites/tools.py`
- Test: `tests/sites/test_tools.py`

**Interfaces:**
- Consumes: `SITES`, `course_key`, `Term`, `KINDS`, `SiteItem`, errors.
- Produces: `async schedule(fetcher, course, *, kind=None, term=None, today=None) -> list[dict]`; `async deadlines(fetcher, enrolled: list[tuple[str, Term]], *, days, today) -> tuple[list[dict], list[str]]`; `site_row(item) -> dict`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/sites/test_tools.py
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


@pytest.fixture
def fake_sites(monkeypatch):
    def make(course, url, parse=None):
        return CourseSite(course, url, (url,), parse or (lambda pages, term: _items(course)))

    sites = {
        "CPSC 340": make("CPSC 340", "https://a/"),
        "CPSC 424": make("CPSC 424", "https://b/"),
        "STAT 302": make("STAT 302", "https://c/"),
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

    fake_sites["CPSC 340"] = CourseSite("CPSC 340", "https://a/", ("https://a/",), parse)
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
    fake_sites["CPSC 424"] = CourseSite(
        "CPSC 424", "https://b/", ("https://b/",),
        lambda pages, term: (_ for _ in ()).throw(SiteLayoutChanged("CPSC 424", "https://b/", "the list")),
    )
    fetcher = FakeFetcher({"https://a/": b"", "https://b/": b"", "https://c/": ServiceUnreachable("https://c/ returned HTTP 503.")})
    rows, unavailable = await tools.deadlines(
        fetcher, [("CPSC 340", TERM), ("CPSC 424", TERM), ("STAT 302", TERM)], days=14, today=TODAY
    )
    assert [r["course"] for r in rows] == ["CPSC 340"]
    assert unavailable == [
        "CPSC 424: The CPSC 424 site's layout has changed: the list not found at https://b/.",
        "STAT 302: https://c/ returned HTTP 503.",
    ]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_tools.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

```python
# src/ubc_mcp/sites/tools.py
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
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/sites/test_tools.py -v`
Expected: all passed

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/sites/tools.py tests/sites/test_tools.py
git commit -m "feat(sites): add the schedule and deadlines tool bodies"
```

---

### Task 10: Cross-source digest

**Files:**
- Create: `src/ubc_mcp/digest.py`
- Modify: `src/ubc_mcp/canvas/tools.py` — `whats_due` gains `listing: list[dict] | None = None`
- Test: `tests/test_digest.py`

**Interfaces:**
- Consumes: `canvas.tools.courses`, `canvas.tools.whats_due`, `sites.tools.deadlines`, `course_key`, `Term`.
- Produces: `async whats_due(canvas_client, fetcher, *, days=14, full=False, today=None) -> dict` with keys `items`, `unavailable`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_digest.py
from datetime import UTC, date, datetime, timedelta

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
            "id": 9, "name": "WebWork 2", "due_at": _iso(3), "points_possible": 5.0,
            "html_url": "https://canvas.ubc.ca/ww2", "submission": {"submitted_at": None},
        }],
        "/api/v1/courses/3/assignments": [],
    })


def _install_sites(monkeypatch, today):
    seen = {}

    def parse_340(pages, term):
        seen["term"] = term
        return [SiteItem("CPSC 340", "due", "Assignment 1", today + timedelta(days=3), links=(Link("A1", "https://x/a1.pdf"),))]

    sites = {
        "CPSC 340": CourseSite("CPSC 340", "https://a/", ("https://a/",), parse_340),
        "STAT 302": CourseSite("STAT 302", "https://c/", ("https://c/",), lambda p, t: []),
    }
    monkeypatch.setattr(registry, "SITES", sites)
    monkeypatch.setattr(site_tools, "SITES", sites)
    return seen


async def test_whats_due_interleaves_canvas_and_site_rows_by_date(monkeypatch):
    today = datetime.now(digest.VANCOUVER).date()
    _install_sites(monkeypatch, today)
    got = await digest.whats_due(_canvas(), FakeFetcher({"https://a/": b"", "https://c/": b""}), days=14)
    assert [(r["source"], r["assignment"]) for r in got["items"]] == [
        ("canvas", "WebWork 2"), ("site", "Assignment 1"),
    ]
    assert got["unavailable"] == []
    canvas_row = got["items"][0]
    assert canvas_row["kind"] == "assignment" and canvas_row["submitted"] is False
    assert canvas_row["course"] == "STAT_V 302 101 2026W1"


async def test_whats_due_sorts_a_bare_date_as_end_of_that_day(monkeypatch):
    """Canvas 06:59Z on day N is 23:59 Vancouver on day N-1, so it sorts before
    a site deadline dated N-1 only by a minute — never a whole day apart."""
    today = datetime.now(digest.VANCOUVER).date()
    _install_sites(monkeypatch, today)
    rows = [
        {"source": "site", "due_at": "2026-10-05"},
        {"source": "canvas", "due_at": "2026-10-06T06:59:00Z"},
        {"source": "canvas", "due_at": "2026-10-05T18:00:00Z"},
    ]
    rows.sort(key=digest.sort_key)
    assert [r["due_at"] for r in rows] == ["2026-10-05T18:00:00Z", "2026-10-05", "2026-10-06T06:59:00Z"]


async def test_whats_due_only_lists_canvas_courses_once_and_passes_the_term(monkeypatch):
    today = datetime.now(digest.VANCOUVER).date()
    seen = _install_sites(monkeypatch, today)
    canvas = _canvas()
    await digest.whats_due(canvas, FakeFetcher({"https://a/": b"", "https://c/": b""}))
    assert canvas.calls.count("/api/v1/courses") == 1
    assert seen["term"] == Term(2026, "W", 1)


async def test_whats_due_full_keeps_raw_canvas_rows(monkeypatch):
    today = datetime.now(digest.VANCOUVER).date()
    _install_sites(monkeypatch, today)
    got = await digest.whats_due(_canvas(), FakeFetcher({"https://a/": b"", "https://c/": b""}), full=True)
    canvas_rows = [r for r in got["items"] if r["source"] == "canvas"]
    assert "raw" in canvas_rows[0]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_digest.py -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement**

In `src/ubc_mcp/canvas/tools.py`, change the signature and first lines of `whats_due`:

```python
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
```

Then create the digest:

```python
# src/ubc_mcp/digest.py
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
```

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/test_digest.py tests/canvas -v`
Expected: all passed (the Canvas whats_due tests still pass with the new optional argument)

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/digest.py src/ubc_mcp/canvas/tools.py tests/test_digest.py
git commit -m "feat: merge Canvas and course-site deadlines into one what's-due digest"
```

---

### Task 11: Register the tools, retire `ubc_canvas_whats_due`

**Files:**
- Modify: `src/ubc_mcp/server.py` — imports; replace the `ubc_canvas_whats_due` tool with `ubc_whats_due`; add `ubc_course_schedule`
- Modify: `tests/canvas/test_server_canvas.py:158-166` — registration test
- Test: `tests/sites/test_server_sites.py`

**Interfaces:**
- Consumes: `digest.whats_due`, `site_tools.schedule`, `SiteFetcher`, `SiteError`, `Term`.

- [ ] **Step 1: Write the failing tests**

Update the registration assertion in `tests/canvas/test_server_canvas.py` so the expected set drops `"ubc_canvas_whats_due"` (leave the other five Canvas names as they are).

```python
# tests/sites/test_server_sites.py
from datetime import date

from ubc_mcp import server
from ubc_mcp.sites import tools as site_tools


async def test_site_tools_are_registered_and_the_old_digest_is_gone():
    names = {tool.name for tool in await server.server.list_tools()}
    assert {"ubc_course_schedule", "ubc_whats_due"} <= names
    assert "ubc_canvas_whats_due" not in names


async def test_course_schedule_tool_returns_a_sentence_for_an_unknown_course():
    got = await server.ubc_course_schedule("MATH 200")
    assert isinstance(got, str)
    assert "MATH 200" in got and "CPSC 340" in got


async def test_course_schedule_tool_returns_a_sentence_for_a_bad_term():
    got = await server.ubc_course_schedule("CPSC 340", term="autumn")
    assert isinstance(got, str)
    assert "2026W1" in got


async def test_course_schedule_tool_passes_kind_and_term_through(monkeypatch):
    seen = {}

    async def fake_schedule(fetcher, course, *, kind=None, term=None, today=None):
        seen.update(course=course, kind=kind, term=term)
        return [{"title": "ok"}]

    monkeypatch.setattr(site_tools, "schedule", fake_schedule)
    got = await server.ubc_course_schedule("cpsc340", kind="due", term="2026W1")
    assert got == [{"title": "ok"}]
    assert seen["course"] == "cpsc340" and seen["kind"] == "due"
    assert seen["term"].code == "2026W1"


async def test_whats_due_tool_description_mentions_course_sites():
    tools = {tool.name: tool for tool in await server.server.list_tools()}
    description = (tools["ubc_whats_due"].description or "").lower()
    assert "canvas" in description and "course website" in description
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/sites/test_server_sites.py tests/canvas/test_server_canvas.py -v`
Expected: FAIL — `ubc_course_schedule` missing, `ubc_canvas_whats_due` still registered

- [ ] **Step 3: Implement**

In `src/ubc_mcp/server.py`, add imports after the Canvas ones:

```python
from . import digest
from .sites import tools as site_tools
from .sites.dates import Term
from .sites.errors import SiteError
from .sites.fetch import SiteFetcher
```

Delete the whole `ubc_canvas_whats_due` function and put these two in its place:

```python
@server.tool(name="ubc_whats_due")
async def ubc_whats_due(
    days: int = 14, full: bool = False, ctx: Context | None = None
) -> dict | str:
    """Work due in the next `days` across every active course, from two
    sources: unsubmitted Canvas assignments, plus deadlines and exams read from
    the course websites of courses that keep coursework off Canvas (CPSC 340,
    CPSC 424, STAT 302). One list sorted by date; each row says its `source`.
    Site rows give a date but no time and cannot know whether you submitted.
    `unavailable` names any course website that could not be read — check it
    before concluding nothing is due for that course.
    """
    fetcher = SiteFetcher()
    try:
        return await with_canvas(
            ctx, lambda c: digest.whats_due(c, fetcher, days=days, full=full)
        )
    except (UbcAuthError, SiteError) as exc:
        return str(exc)
    finally:
        await fetcher.aclose()


@server.tool(name="ubc_course_schedule")
async def ubc_course_schedule(
    course: str, kind: str | None = None, term: str | None = None
) -> list[dict] | str:
    """Everything a course's public website says about the term, sorted by
    date: lectures with slides and readings, assignment releases and
    deadlines, exams, and notes. For courses that keep coursework off Canvas
    (CPSC 340, CPSC 424, STAT 302). No sign-in needed. `course` accepts
    "CPSC 340" or "cpsc340"; `kind` filters to one of lecture, release, due,
    exam, note; `term` like "2026W1" defaults to the current term.
    """
    fetcher = SiteFetcher()
    try:
        parsed_term = Term.from_code(term) if term else None
    except ValueError:
        return f"Unknown term '{term}'. Use a code like 2026W1."
    try:
        return await site_tools.schedule(fetcher, course, kind=kind, term=parsed_term)
    except (SiteError, UbcAuthError) as exc:
        return str(exc)
    finally:
        await fetcher.aclose()
```

- [ ] **Step 4: Run the whole suite**

Run: `uv run pytest -q`
Expected: all passed, nothing skipped except the live tests

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/server.py tests/sites/test_server_sites.py tests/canvas/test_server_canvas.py
git commit -m "feat: register ubc_course_schedule and the cross-source ubc_whats_due"
```

---

### Task 12: Live test, README, and a real run

**Files:**
- Create: `tests/sites/test_live_sites.py`
- Modify: `README.md` — Canvas table row for `ubc_canvas_whats_due`; new "Course websites" section; Development section's live-test list

- [ ] **Step 1: Write the live test**

```python
# tests/sites/test_live_sites.py
"""Fetches the real course sites. Needs the network and nothing else — no
CWL, no Duo — but shares the UBC_LIVE_TESTS gate so it never runs in CI."""

import os
from datetime import date

import pytest

from ubc_mcp.sites.dates import Term
from ubc_mcp.sites.fetch import SiteFetcher
from ubc_mcp.sites.registry import SITES
from ubc_mcp.sites.tools import fetch_site

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("UBC_LIVE_TESTS"), reason="set UBC_LIVE_TESTS=1"),
]


@pytest.mark.parametrize("key", sorted(SITES))
async def test_each_site_still_parses_to_at_least_one_deadline(key):
    site = SITES[key]
    fetcher = SiteFetcher()
    try:
        items = site.parse(await fetch_site(fetcher, site), Term.current(date.today()))
    finally:
        await fetcher.aclose()
    kinds = {item.kind for item in items}
    assert kinds & {"due", "exam"}, f"{key}: no deadlines or exams parsed"
```

- [ ] **Step 2: Run it against the real sites**

Run: `UBC_LIVE_TESTS=1 uv run pytest tests/sites/test_live_sites.py -v`
Expected: 3 passed

- [ ] **Step 3: Update the README**

In the Canvas tool table, delete the `ubc_canvas_whats_due` row. After the Canvas section's last paragraph, add:

```markdown
## Course websites

Some courses keep their coursework off Canvas, on the instructor's own
website. For those, Canvas says nothing is due — which reads as "nothing is
due". These tools read the sites directly. They are public pages, so no
sign-in is involved.

| Tool | What it does |
|---|---|
| `ubc_whats_due(days=14)` | Everything due soon: unsubmitted Canvas work **and** course-site deadlines and exams, one list sorted by date |
| `ubc_course_schedule(course, kind=None, term=None)` | A course site's whole term: lectures with slides and readings, assignment releases and deadlines, exams, notes |

Sites read today: CPSC 340, CPSC 424, STAT 302. Each has its own parser in
`src/ubc_mcp/sites/`, written against the page as captured on 2026-09-13
(`tests/sites/fixtures/`). Three sites, three layouts, one output shape — so
adding a course is one parser module and one registry entry.

**Site rows give a date, not a time, and cannot know whether you submitted.**
`ubc_whats_due` marks each row with its `source` and returns an `unavailable`
list naming any site it could not read. Check that list before concluding a
course has nothing due.

**Parsers rot.** When an instructor restructures a page, that course's parser
raises rather than returning an empty list, and `ubc_whats_due` reports it
under `unavailable`. `UBC_LIVE_TESTS=1 uv run pytest tests/sites/test_live_sites.py`
checks all three against the real pages; it needs the network and nothing else.
```

In "Development", add to the command list:

```bash
UBC_LIVE_TESTS=1 uv run pytest tests/sites/test_live_sites.py -v        # real course sites, no sign-in
```

and after "Canvas design:" add:

```
Course sites design: `docs/superpowers/specs/2026-09-13-course-sites-design.md`
```

- [ ] **Step 4: Prove the tools work through the real MCP server**

Write `_dev/smoke_sites.py`:

```python
"""Call the two new tools through the real server over stdio, as a client would."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> None:
    params = StdioServerParameters(command="uv", args=["run", "ubc-mcp"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = sorted(t.name for t in (await session.list_tools()).tools)
            print("tools:", names)
            for course in ("CPSC 340", "cpsc424", "STAT 302"):
                result = await session.call_tool("ubc_course_schedule", {"course": course, "kind": "due"})
                print(f"\n== {course} due ==")
                print(result.content[0].text[:1500])
            result = await session.call_tool("ubc_whats_due", {"days": 30})
            print("\n== whats_due 30 ==")
            print(result.content[0].text[:3000])


if __name__ == "__main__":
    asyncio.run(main())
```

Run: `uv run python _dev/smoke_sites.py`
Expected: the tool list contains `ubc_course_schedule` and `ubc_whats_due` and not `ubc_canvas_whats_due`; each course prints real deadlines; `whats_due` prints Canvas and site rows with `unavailable: []`. (`ubc_whats_due` needs a valid Canvas session; if it returns a sign-in sentence, run `ubc_login` first.)

- [ ] **Step 5: Commit**

```bash
git add tests/sites/test_live_sites.py README.md _dev/smoke_sites.py
git commit -m "docs: describe the course-site tools; add live and smoke checks"
```
