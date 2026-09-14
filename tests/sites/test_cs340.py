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
