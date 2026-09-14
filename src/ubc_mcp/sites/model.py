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
