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
