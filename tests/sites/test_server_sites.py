from ubc_mcp import server
from ubc_mcp.sites import tools as site_tools


async def test_site_tools_are_registered_and_the_old_digest_is_gone():
    names = {tool.name for tool in await server.server.list_tools()}
    assert {"ubc_course_schedule", "ubc_whats_due"} <= names
    assert "ubc_canvas_whats_due" not in names


async def test_course_schedule_tool_returns_a_sentence_for_an_unknown_course():
    got = await server.ubc_course_schedule("MATH 200")
    assert isinstance(got, str)
    assert "MATH 200" in got and "CPSC 340" in got


async def test_course_schedule_tool_returns_a_sentence_for_a_bad_term():
    got = await server.ubc_course_schedule("CPSC 340", term="autumn")
    assert isinstance(got, str)
    assert "2026W1" in got


async def test_course_schedule_tool_passes_kind_and_term_through(monkeypatch):
    seen = {}

    async def fake_schedule(fetcher, course, *, kind=None, term=None, today=None):
        seen.update(course=course, kind=kind, term=term)
        return [{"title": "ok"}]

    monkeypatch.setattr(site_tools, "schedule", fake_schedule)
    got = await server.ubc_course_schedule("cpsc340", kind="due", term="2026W1")
    assert got == [{"title": "ok"}]
    assert seen["course"] == "cpsc340" and seen["kind"] == "due"
    assert seen["term"].code == "2026W1"


async def test_whats_due_tool_description_mentions_course_sites():
    tools = {tool.name: tool for tool in await server.server.list_tools()}
    description = (tools["ubc_whats_due"].description or "").lower()
    assert "canvas" in description and "course website" in description
