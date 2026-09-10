import pytest

from ubc_mcp.auth.errors import ServiceUnreachable, SessionExpired
from ubc_mcp.canvas import tools


class FakeClient:
    """Records calls and replays canned pages, keyed by path."""

    def __init__(self, pages: dict):
        self._pages = pages
        self.calls: list[tuple[str, dict]] = []

    async def paginate(self, path, **params):
        self.calls.append((path, params))
        if path not in self._pages:
            raise AssertionError(f"unexpected path {path}")
        value = self._pages[path]
        if isinstance(value, Exception):
            raise value
        return value

    async def get(self, path, **params):
        self.calls.append((path, params))
        return self._pages[path]


async def test_courses_returns_trimmed_courses():
    client = FakeClient({"/api/v1/courses": [
        {"id": 1, "name": "Systems", "course_code": "CPSC 213",
         "term": {"name": "2026W1"}, "uuid": "hidden"},
    ]})
    got = await tools.courses(client)
    assert got == [{"id": 1, "course_code": "CPSC 213",
                    "name": "Systems", "term": "2026W1"}]


async def test_courses_asks_canvas_for_active_enrolments_and_the_term():
    client = FakeClient({"/api/v1/courses": []})
    await tools.courses(client)
    path, params = client.calls[0]
    assert path == "/api/v1/courses"
    assert params["enrollment_state"] == "active"
    assert params["include[]"] == "term"


async def test_courses_active_only_false_drops_the_filter():
    client = FakeClient({"/api/v1/courses": []})
    await tools.courses(client, active_only=False)
    _, params = client.calls[0]
    assert "enrollment_state" not in params


async def test_courses_full_returns_untrimmed():
    raw = {"id": 1, "name": "N", "course_code": "C", "uuid": "kept"}
    client = FakeClient({"/api/v1/courses": [raw]})
    got = await tools.courses(client, full=True)
    assert got == [raw]


async def test_assignments_includes_the_submission_so_submitted_is_known():
    client = FakeClient({"/api/v1/courses/7/assignments": [
        {"id": 9, "name": "Lab 1", "due_at": "2026-09-20T06:59:00Z",
         "points_possible": 10.0, "html_url": "u",
         "submission": {"submitted_at": "2026-09-19T00:00:00Z", "score": 8.0}},
    ]})
    got = await tools.assignments(client, 7)
    assert got[0]["submitted"] is True
    assert got[0]["score"] == 8.0
    _, params = client.calls[0]
    assert params["include[]"] == "submission"


async def test_grades_for_one_course_reads_the_self_enrolment():
    client = FakeClient({"/api/v1/courses/7/enrollments": [
        {"course_id": 7, "grades": {"current_score": 91.0, "current_grade": "A"}},
    ]})
    got = await tools.grades(client, 7)
    assert got == [{"course_id": 7, "current_score": 91.0, "current_grade": "A"}]
    _, params = client.calls[0]
    assert params["user_id"] == "self"


async def test_grades_across_all_courses_resolves_the_course_list_first():
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}},
        ],
        "/api/v1/courses/7/enrollments": [
            {"course_id": 7, "grades": {"current_score": 91.0, "current_grade": "A"}}],
        "/api/v1/courses/8/enrollments": [
            {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}],
    })
    got = await tools.grades(client)
    by_course = {g["course_id"]: g for g in got}
    assert by_course[7]["current_score"] == 91.0
    assert by_course[8]["current_grade"] == "B+"


async def test_grades_names_the_course_so_a_score_is_identifiable():
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}}],
        "/api/v1/courses/7/enrollments": [
            {"course_id": 7, "grades": {"current_score": 91.0, "current_grade": "A"}}],
    })
    got = await tools.grades(client)
    assert got[0]["course"] == "CPSC 213"


async def test_grades_survives_one_course_failing():
    """A single broken course must not lose the others."""
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": RuntimeError("canvas hiccup"),
        "/api/v1/courses/8/enrollments": [
            {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}],
    })
    got = await tools.grades(client)
    assert [g["course_id"] for g in got] == [8]


async def test_grades_pairs_each_row_with_its_own_course_across_multiple_courses():
    """A broken id->code mapping (e.g. always using the first course) must
    not pass: this checks both courses' names in the same assertion."""
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": [
            {"course_id": 7, "grades": {"current_score": 91.0, "current_grade": "A"}}],
        "/api/v1/courses/8/enrollments": [
            {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}],
    })
    got = await tools.grades(client)
    by_course = {g["course_id"]: g for g in got}
    assert by_course[7]["course"] == "CPSC 213"
    assert by_course[8]["course"] == "CPSC 320"


async def test_assignments_full_returns_untrimmed():
    raw = {"id": 9, "name": "Lab 1", "due_at": "2026-09-20T06:59:00Z",
           "points_possible": 10.0, "html_url": "u",
           "submission": {"submitted_at": "2026-09-19T00:00:00Z", "score": 8.0}}
    client = FakeClient({"/api/v1/courses/7/assignments": [raw]})
    got = await tools.assignments(client, 7, full=True)
    assert got == [raw]


async def test_grades_raises_when_every_course_fails():
    """A full outage must surface as an error, not a plausible-looking []."""
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": ServiceUnreachable("down"),
        "/api/v1/courses/8/enrollments": ServiceUnreachable("down"),
    })
    with pytest.raises(ServiceUnreachable):
        await tools.grades(client)


async def test_grades_propagates_session_expired_even_with_a_surviving_course():
    """SessionExpired must reach `with_canvas`'s retry machinery rather than
    being silently absorbed as a partial failure."""
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": SessionExpired("dead"),
        "/api/v1/courses/8/enrollments": [
            {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}],
    })
    with pytest.raises(SessionExpired):
        await tools.grades(client)


async def test_grades_survives_one_course_failing_with_service_unreachable():
    """The realistic trigger is rate limiting (Canvas 403 -> ServiceUnreachable),
    not session expiry; a partial failure there must still return the rest."""
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": ServiceUnreachable("down"),
        "/api/v1/courses/8/enrollments": [
            {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}],
    })
    got = await tools.grades(client)
    assert [g["course_id"] for g in got] == [8]


async def test_grades_full_returns_untrimmed_and_skips_course_name():
    """full=True must reach the fan-out path too, and must not inject the
    synthetic `course` key into what is supposed to be the raw object."""
    raw_7 = {"course_id": 7, "grades": {"current_score": 91.0, "current_grade": "A"}}
    raw_8 = {"course_id": 8, "grades": {"current_score": 78.0, "current_grade": "B+"}}
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "Systems", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "Algorithms", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/courses/7/enrollments": [raw_7],
        "/api/v1/courses/8/enrollments": [raw_8],
    })
    got = await tools.grades(client, full=True)
    assert raw_7 in got
    assert raw_8 in got
    assert all("course" not in row for row in got)
