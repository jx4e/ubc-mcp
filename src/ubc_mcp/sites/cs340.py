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
