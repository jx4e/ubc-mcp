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
