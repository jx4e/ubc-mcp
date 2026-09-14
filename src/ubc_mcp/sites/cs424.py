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
        if "slides/" not in anchor["href"].lower():
            continue
        label = anchor.find_previous(string=SLIDE_LABEL)
        if label is None:
            continue
        number = SLIDE_LABEL.search(label).group(1)
        text = _collapse(anchor.get_text(" ", strip=True))
        link = Link(text, urljoin(SLIDES, anchor["href"]))
        out.append(SiteItem(COURSE, "lecture", f"Slides {number}: {text}", None, links=(link,)))
    return out
