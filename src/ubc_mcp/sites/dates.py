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
    """The date a yearless month-day means in this term.

    Start from the term's opening year. A date more than a month before the
    term opens must be the following year (a W1 page's "Jan 5"); a date more
    than ~7 months after it must be the year before (a W2 page's "Dec 20",
    the December just before a January start).
    """
    start = term.start()
    candidate = date(start.year, month, day)
    if candidate < start - timedelta(days=31):
        return date(start.year + 1, month, day)
    if candidate > start + timedelta(days=200):
        return date(start.year - 1, month, day)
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
