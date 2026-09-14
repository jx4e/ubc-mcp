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
