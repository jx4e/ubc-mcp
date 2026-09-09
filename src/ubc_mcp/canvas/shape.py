"""Turn Canvas objects into the handful of fields a person actually asked for.

Pure functions, no I/O, standard library and BeautifulSoup only. Canvas objects
carry 30+ fields including HTML bodies; returning them whole would crowd a
conversation out of its own context window.

Canvas omits keys rather than nulling them, so every reader here uses `.get`.
"""

import re
from typing import Any, Callable

from bs4 import BeautifulSoup


def strip_html(value: str | None) -> str:
    """Plain text from a Canvas HTML body, with whitespace collapsed."""
    if not value:
        return ""
    text = BeautifulSoup(value, "html.parser").get_text(separator=" ")
    text = " ".join(text.split())
    # Remove spaces before punctuation
    text = re.sub(r'\s+([.,!?;:])', r'\1', text)
    return text


def _course_id_from_context(context_code: str | None) -> int | None:
    """Canvas addresses announcements by context code, e.g. `course_12345`."""
    if not context_code or not context_code.startswith("course_"):
        return None
    tail = context_code.removeprefix("course_")
    return int(tail) if tail.isdigit() else None


def course(raw: dict) -> dict:
    term = raw.get("term") or {}
    return {
        "id": raw.get("id"),
        "course_code": raw.get("course_code"),
        "name": raw.get("name"),
        "term": term.get("name"),
    }


def assignment(raw: dict) -> dict:
    submission = raw.get("submission") or {}
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "due_at": raw.get("due_at"),
        "points_possible": raw.get("points_possible"),
        "submitted": bool(submission.get("submitted_at")),
        "score": submission.get("score"),
        "url": raw.get("html_url"),
    }


def course_grade(raw: dict) -> dict:
    """From a Canvas enrollment. `current_score` is coursework so far, not a
    final standing — UBC's official grades live in Workday."""
    grades = raw.get("grades") or {}
    return {
        "course_id": raw.get("course_id"),
        "current_score": grades.get("current_score"),
        "current_grade": grades.get("current_grade"),
    }


def announcement(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "title": raw.get("title"),
        "posted_at": raw.get("posted_at"),
        "author": raw.get("user_name"),
        "message": strip_html(raw.get("message")),
        "course_id": _course_id_from_context(raw.get("context_code")),
    }


def module(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "state": raw.get("state"),
        "items": [
            {"title": item.get("title"), "type": item.get("type")}
            for item in raw.get("items") or []
        ],
    }


def apply(fn: Callable[[dict], dict], raw: dict, *, full: bool) -> dict[str, Any]:
    """Shape `raw`, or hand it back untouched when the caller asked for
    everything."""
    return raw if full else fn(raw)
