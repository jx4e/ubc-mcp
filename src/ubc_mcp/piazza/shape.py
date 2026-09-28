"""Turn Piazza objects into the handful of fields a person asked for.

Pure functions, no I/O. Piazza objects carry author ids, edit logs and view
statistics alongside the text; none of the ids survive shaping, because a
post anonymous to classmates should stay anonymous here too.

A post's `history` lists its versions newest first, so the current text is
always `history[0]`.
"""

from typing import Any, Callable

from ..canvas.shape import strip_html


def post_url(nid: str, number: int | None) -> str:
    return f"https://piazza.com/class/{nid}/post/{number}"


def network(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "course": raw.get("course_number"),
        "name": raw.get("name"),
        "term": raw.get("term"),
    }


def feed_item(raw: dict, nid: str) -> dict:
    return {
        "number": raw.get("nr"),
        "subject": raw.get("subject"),
        "type": raw.get("type"),
        "updated": raw.get("updated"),
        "unread": bool(raw.get("is_new")),
        "pinned": bool(raw.get("pin")),
        "tags": raw.get("tags") or [],
        "folders": raw.get("folders") or [],
        "snippet": strip_html(raw.get("content_snipet")),
        "url": post_url(nid, raw.get("nr")),
    }


def search_hit(raw: dict, nid: str) -> dict:
    shaped = feed_item(raw, nid)
    shaped["snippet"] = strip_html(raw.get("highlighted_snipet") or raw.get("content_snipet"))
    return shaped


def _latest(entry: dict) -> dict:
    history = entry.get("history") or [{}]
    return history[0]


def _answer(children: list[dict], kind: str) -> str | None:
    for child in children:
        if child.get("type") == kind:
            return strip_html(_latest(child).get("content"))
    return None


def _followup(child: dict) -> dict:
    # Follow-ups and their replies keep their text in `subject`, not history.
    return {
        "text": strip_html(child.get("subject")),
        "created": child.get("created"),
        "replies": [
            strip_html(reply.get("subject"))
            for reply in child.get("children") or []
            if reply.get("type") == "feedback"
        ],
    }


def post(raw: dict, nid: str) -> dict:
    latest = _latest(raw)
    children = raw.get("children") or []
    return {
        "number": raw.get("nr"),
        "subject": latest.get("subject"),
        "type": raw.get("type"),
        "created": raw.get("created"),
        "tags": raw.get("tags") or [],
        "folders": raw.get("folders") or [],
        "body": strip_html(latest.get("content")),
        "instructor_answer": _answer(children, "i_answer"),
        "student_answer": _answer(children, "s_answer"),
        "followups": [_followup(c) for c in children if c.get("type") == "followup"],
        "url": post_url(nid, raw.get("nr")),
    }


def apply(fn: Callable[[dict], dict], raw: dict, *, full: bool) -> dict[str, Any]:
    """Shape `raw`, or hand it back untouched when the caller asked for
    everything."""
    return raw if full else fn(raw)
