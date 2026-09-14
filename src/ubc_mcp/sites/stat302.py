"""STAT 302: a Quarto site with a schedule table and a slides list.

Schedule columns: Class # | Date | Topic | Chapter | Assessments. Checkpoints
and midterms both live in Assessments. Holiday rows have a date and nothing
else. `modules.html` lists slides by lecture number, which is the class number.
"""

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import dates, html
from .dates import Term
from .errors import SiteLayoutChanged
from .model import Link, SiteItem

COURSE = "STAT 302"
HOME = "https://ubc-stat.github.io/stat-302/"
SCHEDULE = HOME + "pages/schedule.html"
MODULES = HOME + "pages/modules.html"
PAGES = (SCHEDULE, MODULES)

EXAM = re.compile(r"\b(midterm|final)\b", re.I)
LECTURE = re.compile(r"Lecture\s+(\d+)", re.I)
TITLE_WITH_DETAIL = re.compile(r"^(.*?)\s*\((.*)\)\s*$")
COLUMNS = ("class", "date", "topic", "chapter", "assessments")


def parse(pages: dict[str, bytes], term: Term) -> list[SiteItem]:
    slides = _slides_by_lecture(html.soup(pages[MODULES]))
    doc = html.soup(pages[SCHEDULE])
    found = html.table_by_headers(doc, "Date", "Assessments")
    if found is None:
        raise SiteLayoutChanged(COURSE, SCHEDULE, "the schedule table")
    table, headers = found
    columns = {name: html.column(headers, name) for name in COLUMNS}

    items: list[SiteItem] = []
    for cells in html.rows(table):
        def cell(name: str) -> str:
            index = columns[name]
            if index is None or index >= len(cells):
                return ""
            return html.own_text(cells[index])

        when = dates.parse_month_day(cell("date"), term)
        if when is None:
            continue
        topic, chapter, assessment = cell("topic"), cell("chapter"), cell("assessments")
        if topic:
            items.append(SiteItem(
                COURSE, "lecture", topic, when,
                links=tuple(slides.get(cell("class"), ())),
                detail=f"Chapter {chapter}" if chapter else None,
            ))
        if assessment:
            match = TITLE_WITH_DETAIL.match(assessment)
            title, detail = (match.group(1), match.group(2)) if match else (assessment, None)
            kind = "exam" if EXAM.search(title) else "due"
            items.append(SiteItem(COURSE, kind, title, when, detail=detail))
    return items


def _slides_by_lecture(doc: BeautifulSoup) -> dict[str, list[Link]]:
    out: dict[str, list[Link]] = {}
    for li in doc.find_all("li"):
        match = LECTURE.search(li.get_text(" ", strip=True))
        if match is None:
            continue
        out[match.group(1)] = [
            Link(" ".join(a.get_text(" ", strip=True).split()), urljoin(MODULES, a["href"]))
            for a in li.find_all("a", href=True)
        ]
    return out
