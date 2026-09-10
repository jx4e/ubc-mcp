from datetime import UTC, datetime, timedelta

from ubc_mcp.canvas import tools


class FakeClient:
    def __init__(self, pages: dict):
        self._pages = pages
        self.calls: list[tuple[str, dict]] = []

    async def paginate(self, path, **params):
        self.calls.append((path, params))
        value = self._pages[path]
        if isinstance(value, Exception):
            raise value
        return value


async def test_announcements_for_one_course_uses_its_context_code():
    client = FakeClient({"/api/v1/announcements": [
        {"id": 1, "title": "Room change", "posted_at": "2026-09-08T17:00:00Z",
         "user_name": "Prof Ada", "message": "<p>Hebb <b>100</b></p>",
         "context_code": "course_7"},
    ]})
    got = await tools.announcements(client, 7)
    assert got[0]["message"] == "Hebb 100"
    assert got[0]["course_id"] == 7
    _, params = client.calls[0]
    assert params["context_codes[]"] == ["course_7"]


async def test_announcements_across_all_courses_sends_one_context_code_each():
    client = FakeClient({
        "/api/v1/courses": [
            {"id": 7, "name": "S", "course_code": "CPSC 213", "term": {}},
            {"id": 8, "name": "A", "course_code": "CPSC 320", "term": {}}],
        "/api/v1/announcements": [],
    })
    await tools.announcements(client)
    _, params = client.calls[-1]
    assert params["context_codes[]"] == ["course_7", "course_8"]


async def test_announcements_sends_a_start_date_from_since_days():
    client = FakeClient({"/api/v1/announcements": []})
    await tools.announcements(client, 7, since_days=30)
    _, params = client.calls[0]
    sent = datetime.fromisoformat(params["start_date"].replace("Z", "+00:00"))
    expected = datetime.now(UTC) - timedelta(days=30)
    assert abs((sent - expected).total_seconds()) < 120


async def test_announcements_sends_an_end_date_after_start_date():
    """Canvas's documented default end_date is start_date + 28 days; for a
    60-day window that ends 32 days in the past, silently dropping the
    newest announcements. end_date must always be sent explicitly."""
    client = FakeClient({"/api/v1/announcements": []})
    await tools.announcements(client, 7, since_days=60)
    _, params = client.calls[0]
    assert "end_date" in params
    start = datetime.fromisoformat(params["start_date"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(params["end_date"].replace("Z", "+00:00"))
    assert end > start


async def test_announcements_returns_nothing_when_there_are_no_courses():
    """No courses means no context codes; Canvas rejects the call without
    them, so do not make it."""
    client = FakeClient({"/api/v1/courses": []})
    assert await tools.announcements(client) == []


async def test_modules_lists_items():
    client = FakeClient({"/api/v1/courses/7/modules": [
        {"id": 3, "name": "Week 2", "state": "started",
         "items": [{"title": "Slides", "type": "File"}]},
    ]})
    got = await tools.modules(client, 7)
    assert got == [{"id": 3, "name": "Week 2", "state": "started",
                    "items": [{"title": "Slides", "type": "File"}]}]
    _, params = client.calls[0]
    assert params["include[]"] == "items"


async def test_modules_full_returns_untrimmed():
    raw = {"id": 3, "name": "Week 2", "position": 2, "items": []}
    client = FakeClient({"/api/v1/courses/7/modules": [raw]})
    assert await tools.modules(client, 7, full=True) == [raw]
