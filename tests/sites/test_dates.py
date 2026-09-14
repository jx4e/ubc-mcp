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
