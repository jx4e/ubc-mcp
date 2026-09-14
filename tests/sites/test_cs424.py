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
