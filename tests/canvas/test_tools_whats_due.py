from datetime import UTC, datetime, timedelta

import pytest

from ubc_mcp.auth.errors import ServiceUnreachable, SessionExpired
from ubc_mcp.canvas import tools


def _iso(days_from_now: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days_from_now)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _assignment(name, due_in_days, submitted=False):
    return {
        "id": abs(hash(name)) % 10_000,
        "name": name,
        "due_at": _iso(due_in_days) if due_in_days is not None else None,
        "points_possible": 10.0,
        "html_url": f"https://canvas.ubc.ca/{name}",
        "submission": {"submitted_at": _iso(-1) if submitted else None, "score": None},
    }


class FakeClient:
    def __init__(self, pages: dict):
        self._pages = pages
        self.calls: list[str] = []

    async def paginate(self, path, **params):
        self.calls.append(path)
        value = self._pages[path]
        if isinstance(value, Exception):
            raise value
        return value


def _client(**per_course):
    pages = {"/api/v1/courses": [
        {"id": cid, "name": f"Course {cid}", "course_code": code, "term": {}}
        for code, cid in [("CPSC 213", 7), ("CPSC 320", 8)]
    ]}
    for cid, items in per_course.items():
        pages[f"/api/v1/courses/{cid.lstrip('c')}/assignments"] = items
    return FakeClient(pages)


async def test_whats_due_sorts_by_due_date_across_courses():
    client = _client(
        c7=[_assignment("Lab 3", 5)],
        c8=[_assignment("Problem set 2", 1)],
    )
    got = await tools.whats_due(client)
    assert [row["assignment"] for row in got] == ["Problem set 2", "Lab 3"]


async def test_whats_due_names_the_course_for_each_item():
    client = _client(c7=[_assignment("Lab 3", 2)], c8=[])
    got = await tools.whats_due(client)
    assert got[0]["course"] == "CPSC 213"


async def test_whats_due_excludes_submitted_work():
    client = _client(
        c7=[_assignment("Done already", 3, submitted=True), _assignment("Still due", 4)],
        c8=[],
    )
    got = await tools.whats_due(client)
    assert [row["assignment"] for row in got] == ["Still due"]


async def test_whats_due_excludes_work_beyond_the_window():
    client = _client(c7=[_assignment("Far future", 40), _assignment("Soon", 2)], c8=[])
    got = await tools.whats_due(client, days=14)
    assert [row["assignment"] for row in got] == ["Soon"]


async def test_whats_due_excludes_overdue_work():
    """Past deadlines are history, not a to-do list."""
    client = _client(c7=[_assignment("Last week", -6), _assignment("Soon", 2)], c8=[])
    got = await tools.whats_due(client)
    assert [row["assignment"] for row in got] == ["Soon"]


async def test_whats_due_excludes_assignments_with_no_due_date():
    client = _client(c7=[_assignment("Undated", None), _assignment("Soon", 2)], c8=[])
    got = await tools.whats_due(client)
    assert [row["assignment"] for row in got] == ["Soon"]


async def test_whats_due_survives_one_course_failing():
    pages = {"/api/v1/courses": [
        {"id": 7, "name": "S", "course_code": "CPSC 213", "term": {}},
        {"id": 8, "name": "A", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/assignments": RuntimeError("canvas hiccup"),
        "/api/v1/courses/8/assignments": [_assignment("Survivor", 3)],
    }
    got = await tools.whats_due(FakeClient(pages))
    assert [row["assignment"] for row in got] == ["Survivor"]


async def test_whats_due_returns_empty_with_no_courses():
    assert await tools.whats_due(FakeClient({"/api/v1/courses": []})) == []


async def test_whats_due_raises_when_every_course_fails():
    """A full outage -- the realistic trigger being Canvas rate-limiting
    every one of up to 8 concurrent requests -- must surface as an error,
    not a plausible-looking empty list that reads as 'nothing is due'."""
    pages = {"/api/v1/courses": [
        {"id": 7, "name": "S", "course_code": "CPSC 213", "term": {}},
        {"id": 8, "name": "A", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/assignments": ServiceUnreachable("down"),
        "/api/v1/courses/8/assignments": ServiceUnreachable("down"),
    }
    with pytest.raises(ServiceUnreachable):
        await tools.whats_due(FakeClient(pages))


async def test_whats_due_propagates_session_expired_even_with_a_surviving_course():
    """SessionExpired must reach `with_canvas`'s retry machinery rather than
    being silently absorbed as a partial failure."""
    pages = {"/api/v1/courses": [
        {"id": 7, "name": "S", "course_code": "CPSC 213", "term": {}},
        {"id": 8, "name": "A", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/assignments": SessionExpired("dead"),
        "/api/v1/courses/8/assignments": [_assignment("Survivor", 3)],
    }
    with pytest.raises(SessionExpired):
        await tools.whats_due(FakeClient(pages))


async def test_whats_due_survives_one_course_failing_with_service_unreachable():
    pages = {"/api/v1/courses": [
        {"id": 7, "name": "S", "course_code": "CPSC 213", "term": {}},
        {"id": 8, "name": "A", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/assignments": ServiceUnreachable("down"),
        "/api/v1/courses/8/assignments": [_assignment("Survivor", 3)],
    }
    got = await tools.whats_due(FakeClient(pages))
    assert [row["assignment"] for row in got] == ["Survivor"]


async def test_whats_due_full_excludes_submitted_work_from_raw_objects():
    """full=True items are raw Canvas objects with no `submitted` key, so
    submission state must be re-derived from the raw `submission` sub-object.
    If that re-derivation regressed, this tool would list work already
    handed in -- exactly the failure it exists to prevent."""
    client = _client(
        c7=[
            _assignment("Done already", 3, submitted=True),
            _assignment("Still due", 4),
        ],
        c8=[],
    )
    got = await tools.whats_due(client, full=True)
    assert [row["assignment"] for row in got] == ["Still due"]
    assert got[0]["url"] == "https://canvas.ubc.ca/Still due"


async def test_whats_due_full_rows_carry_the_raw_assignment_and_trimmed_rows_do_not():
    """full=True must be observable, not a no-op that re-derives the same
    five keys: prove it via a field (`description`) the digest always
    drops, present only when `full=True`."""
    raw = _assignment("Still due", 4)
    raw["description"] = "<p>lots of html</p>"
    client = _client(c7=[raw], c8=[])

    got_full = await tools.whats_due(client, full=True)
    assert got_full[0]["raw"]["description"] == "<p>lots of html</p>"

    got_trimmed = await tools.whats_due(client)
    assert "raw" not in got_trimmed[0]


async def test_whats_due_drops_an_assignment_with_a_non_string_due_date():
    """A malformed due_at (e.g. an int from a proxied/broken response) must
    drop that one row, not crash the whole digest."""
    client = _client(
        c7=[_assignment("Bad date", 3), _assignment("Soon", 2)],
        c8=[],
    )
    client._pages["/api/v1/courses/7/assignments"][0]["due_at"] = 12345
    got = await tools.whats_due(client)
    assert [row["assignment"] for row in got] == ["Soon"]
