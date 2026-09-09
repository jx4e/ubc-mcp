# Canvas Service Module — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `ubc_mcp.canvas` — six read-only MCP tools answering course, deadline, grade and content questions from Canvas over the existing CWL session.

**Architecture:** `CanvasClient` wraps `httpx` with the session's cookies, follows Canvas's `Link`-header pagination, and translates 401 into `SessionExpired`. `shape.py` holds pure `dict -> dict` trimming with no I/O. `tools.py` holds the six tool bodies as plain async functions taking an injected client, so they test without MCP or a network. `server.py` registers them and owns re-authentication.

**Tech Stack:** Python 3.12+, httpx, BeautifulSoup (HTML stripping only), pytest + pytest-asyncio, mcp 2.1.1 (`MCPServer`).

**Spec:** `docs/superpowers/specs/2026-09-09-canvas-module-design.md`

## Global Constraints

- **Read-only.** `CanvasClient` exposes only `get` and `paginate`. No POST/PUT/DELETE path may exist anywhere in `ubc_mcp/canvas/`. Canvas would also need `_csrf_token` echoed as `X-CSRF-Token` for writes; that machinery must stay absent.
- **No browser after login.** Nothing in `ubc_mcp/canvas/` may import Playwright.
- **`shape.py` does no I/O.** Standard library and BeautifulSoup only. No httpx, no client, no async.
- **Every tool takes `full: bool = False`.** `True` returns the untouched Canvas object.
- **No cookies, `storage_state`, or session material in any tool return value.**
- **Cookies attach via `build_request` + `Cookies.set_cookie_header`**, matching `flow.py:probe_session`. Per-request `cookies=` is deprecated in httpx 0.28 and emits a warning that breaks the pristine-output requirement.
- **Test output must be pristine** — no warnings, no noise.
- Python 3.12+, async throughout. Commands are `uv run pytest ...`.

## Verified API reference

Confirmed by introspection against the installed httpx 0.28.1 — use exactly this:

```python
# httpx parses Canvas's Link header for us:
resp.links                      # {'next': {'url': '...', 'rel': 'next'}, 'first': {...}}
resp.links.get("next", {}).get("url")   # -> str | None ; None when no next page
```

Confirmed by live discovery (`_dev/FINDINGS.md`): `https://canvas.ubc.ca/api/v1/users/self`
returns `200 application/json` with the CWL session cookies and `401 application/json`
without them.

---

### Task 1: CanvasClient

**Files:**
- Create: `src/ubc_mcp/canvas/__init__.py` (empty)
- Create: `src/ubc_mcp/canvas/client.py`
- Test: `tests/canvas/__init__.py` (empty), `tests/canvas/test_client.py`

**Interfaces:**
- Consumes: `Session` (`ubc_mcp.auth.session`), `SessionExpired` / `ServiceUnreachable` (`ubc_mcp.auth.errors`).
- Produces: `CanvasClient(session, base_url="https://canvas.ubc.ca", client=None)` with `async get(path, **params) -> dict | list` and `async paginate(path, *, max_pages=20, **params) -> list[dict]`.

> **Pagination is the point of this task.** Canvas returns 10 items per page by
> default. A client that ignores the `Link` header returns your first 10
> assignments and looks perfectly healthy — the failure surfaces as a missed
> deadline, not an error. Write those tests first and take them seriously.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/__init__.py` (empty) and `tests/canvas/test_client.py`:

```python
from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable, SessionExpired
from ubc_mcp.auth.session import Session
from ubc_mcp.canvas.client import CanvasClient


def _session(cookies=None):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state={"cookies": cookies or [], "origins": []},
        created_at=datetime.now(UTC),
    )


def _cookie(name, value, domain="canvas.ubc.ca"):
    return {"name": name, "value": value, "domain": domain, "path": "/", "expires": -1}


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_get_returns_parsed_json():
    async with _client(lambda r: httpx.Response(200, json={"id": 7})) as c:
        got = await CanvasClient(_session(), client=c).get("/api/v1/users/self")
    assert got == {"id": 7}


async def test_get_sends_the_session_cookies():
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={})

    session = _session([_cookie("canvas_session", "CANVAS-VALUE")])
    async with _client(handler) as c:
        await CanvasClient(session, client=c).get("/api/v1/users/self")
    assert "canvas_session=CANVAS-VALUE" in seen["cookie"]


async def test_get_does_not_send_cookies_scoped_to_other_hosts():
    """The IdP and Duo cookies live in the same storage_state and must not
    follow a request to Canvas."""
    seen = {}

    def handler(request):
        seen["cookie"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={})

    session = _session([
        _cookie("canvas_session", "CANVAS-VALUE"),
        _cookie("shib_idp_session", "IDP-VALUE", domain="authentication.ubc.ca"),
    ])
    async with _client(handler) as c:
        await CanvasClient(session, client=c).get("/api/v1/users/self")
    assert "canvas_session=CANVAS-VALUE" in seen["cookie"]
    assert "IDP-VALUE" not in seen["cookie"]


async def test_401_raises_session_expired():
    async with _client(lambda r: httpx.Response(401, json={"errors": []})) as c:
        with pytest.raises(SessionExpired):
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")


async def test_500_raises_service_unreachable_with_the_status():
    async with _client(lambda r: httpx.Response(500, text="boom")) as c:
        with pytest.raises(ServiceUnreachable) as exc:
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")
    assert "500" in str(exc.value)


async def test_network_error_raises_service_unreachable():
    def handler(request):
        raise httpx.ConnectError("no route")

    async with _client(handler) as c:
        with pytest.raises(ServiceUnreachable):
            await CanvasClient(_session(), client=c).get("/api/v1/users/self")


async def test_paginate_follows_the_link_header_across_pages():
    """The bug this guards: returning page 1 and looking fine."""
    def handler(request):
        page = request.url.params.get("page")
        if page is None or page == "1":
            return httpx.Response(
                200, json=[{"id": 1}, {"id": 2}],
                headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=2>; rel="next"'},
            )
        return httpx.Response(200, json=[{"id": 3}])

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert [item["id"] for item in got] == [1, 2, 3]


async def test_paginate_stops_when_there_is_no_next_link():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(
            200, json=[{"id": 1}],
            headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=1>; rel="first"'},
        )

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert got == [{"id": 1}]
    assert calls["n"] == 1


async def test_paginate_caps_at_max_pages():
    """A server that always advertises a next page must not hang the tool."""
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(
            200, json=[{"id": calls["n"]}],
            headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=99>; rel="next"'},
        )

    async with _client(handler) as c:
        got = await CanvasClient(_session(), client=c).paginate("/api/v1/courses", max_pages=3)
    assert calls["n"] == 3
    assert len(got) == 3


async def test_paginate_asks_for_a_full_page():
    """Leaving per_page at Canvas's default of 10 turns every list into a
    pagination exercise."""
    seen = {}

    def handler(request):
        seen["per_page"] = request.url.params.get("per_page")
        return httpx.Response(200, json=[])

    async with _client(handler) as c:
        await CanvasClient(_session(), client=c).paginate("/api/v1/courses")
    assert seen["per_page"] == "100"


async def test_paginate_rejects_a_non_list_page():
    async with _client(lambda r: httpx.Response(200, json={"errors": ["nope"]})) as c:
        with pytest.raises(ServiceUnreachable):
            await CanvasClient(_session(), client=c).paginate("/api/v1/courses")


async def test_paginate_does_not_resend_params_to_the_next_url():
    """The next URL already carries the query Canvas wants; re-appending ours
    can double parameters or fight its cursor."""
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(
                200, json=[],
                headers={"Link": '<https://canvas.ubc.ca/api/v1/courses?page=2&per_page=100>; rel="next"'},
            )
        return httpx.Response(200, json=[])

    async with _client(handler) as c:
        await CanvasClient(_session(), client=c).paginate("/api/v1/courses", enrollment_state="active")
    assert "enrollment_state=active" in seen[0]
    assert seen[1] == "https://canvas.ubc.ca/api/v1/courses?page=2&per_page=100"
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_client.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.canvas'`

- [ ] **Step 3: Write `client.py`**

```python
"""HTTP access to Canvas, authenticated by the CWL session.

Read-only by construction: `get` and `paginate` are the only verbs, and no
write path exists anywhere in this package. Canvas additionally requires the
`_csrf_token` cookie echoed as an `X-CSRF-Token` header for non-GET requests,
and that machinery is deliberately absent.
"""

from typing import Any

import httpx

from ..auth.errors import ServiceUnreachable, SessionExpired
from ..auth.session import Session

DEFAULT_BASE_URL = "https://canvas.ubc.ca"
REQUEST_TIMEOUT = 20.0
PER_PAGE = 100


class CanvasClient:
    def __init__(
        self,
        session: Session,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT)
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self._base}{path}"

    async def _send(self, url: str, params: dict[str, Any]) -> httpx.Response:
        client = self._http()
        # Attach cookies via the jar rather than the deprecated per-request
        # `cookies=`; this is the same mechanism httpx itself uses internally,
        # and it applies per-domain scoping so the identity-provider and Duo
        # cookies in the same storage_state are not sent to Canvas.
        request = client.build_request("GET", url, params=params or None)
        self._session.cookies().set_cookie_header(request)
        try:
            response = await client.send(request, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise ServiceUnreachable(
                "Could not reach Canvas. Check your connection."
            ) from exc

        if response.status_code == 401:
            raise SessionExpired("The Canvas session is no longer valid.")
        if not 200 <= response.status_code < 300:
            raise ServiceUnreachable(
                f"Canvas returned {response.status_code} for {url}."
            )
        return response

    async def get(self, path: str, **params: Any) -> dict | list:
        response = await self._send(self._url(path), params)
        return response.json()

    async def paginate(
        self, path: str, *, max_pages: int = 20, **params: Any
    ) -> list[dict]:
        """Follow Canvas's Link-header pagination and return every item.

        Canvas serves 10 items per page unless asked otherwise and advertises
        more through `Link: <...>; rel="next"`. Ignoring that returns a
        plausible-looking first page, which is why this exists rather than
        callers using `get`.
        """
        params = {**params, "per_page": PER_PAGE}
        url = self._url(path)
        items: list[dict] = []

        for _ in range(max_pages):
            response = await self._send(url, params)
            page = response.json()
            if not isinstance(page, list):
                raise ServiceUnreachable(
                    f"Expected a list from {url}, got {type(page).__name__}."
                )
            items.extend(page)

            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                break
            # The next URL already carries Canvas's own query, cursor included.
            url, params = next_url, {}

        return items
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_client.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Run the full suite**

Run: `uv run pytest -q`
Expected: 117 prior tests plus these, all passing, 2 skipped.

- [ ] **Step 6: Commit**

```bash
git add src/ubc_mcp/canvas tests/canvas
git commit -m "feat: add CanvasClient with Link-header pagination"
```

---

### Task 2: Response shaping

**Files:**
- Create: `src/ubc_mcp/canvas/shape.py`
- Test: `tests/canvas/test_shape.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `strip_html(value) -> str`, `course(raw) -> dict`, `assignment(raw) -> dict`, `course_grade(raw) -> dict`, `announcement(raw) -> dict`, `module(raw) -> dict`, and `apply(fn, raw, *, full) -> dict`.

> `shape.py` must import nothing but the standard library and BeautifulSoup. It
> is the most drift-prone code in the module — Canvas renames fields — so it is
> deliberately the easiest thing to test.

**Fixture honesty:** the sample objects below are derived from Canvas's public
API documentation, not from this tenant. Task 7 replaces them with sanitized
real captures.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/test_shape.py`:

```python
from ubc_mcp.canvas import shape


def test_strip_html_removes_markup_and_collapses_space():
    html = "<p>Read <strong>chapter 4</strong>.</p>\n<p>Quiz Friday.</p>"
    assert shape.strip_html(html) == "Read chapter 4. Quiz Friday."


def test_strip_html_tolerates_none_and_empty():
    assert shape.strip_html(None) == ""
    assert shape.strip_html("") == ""


def test_strip_html_leaves_plain_text_alone():
    assert shape.strip_html("no markup here") == "no markup here"


def test_course_keeps_only_the_useful_fields():
    raw = {
        "id": 12345,
        "name": "Introduction to Computer Systems",
        "course_code": "CPSC_V 213",
        "term": {"id": 9, "name": "2026W1"},
        "workflow_state": "available",
        "uuid": "should-not-appear",
        "calendar": {"ics": "https://example/x.ics"},
    }
    assert shape.course(raw) == {
        "id": 12345,
        "course_code": "CPSC_V 213",
        "name": "Introduction to Computer Systems",
        "term": "2026W1",
    }


def test_course_tolerates_a_missing_term():
    """Canvas omits keys rather than nulling them."""
    got = shape.course({"id": 1, "name": "N", "course_code": "C"})
    assert got["term"] is None


def test_assignment_reports_submission_state_from_the_included_submission():
    raw = {
        "id": 55,
        "name": "Lab 3",
        "due_at": "2026-09-20T06:59:00Z",
        "points_possible": 10.0,
        "html_url": "https://canvas.ubc.ca/courses/1/assignments/55",
        "description": "<p>lots of html</p>",
        "submission": {"submitted_at": "2026-09-19T22:10:00Z", "score": 9.5},
    }
    assert shape.assignment(raw) == {
        "id": 55,
        "name": "Lab 3",
        "due_at": "2026-09-20T06:59:00Z",
        "points_possible": 10.0,
        "submitted": True,
        "score": 9.5,
        "url": "https://canvas.ubc.ca/courses/1/assignments/55",
    }


def test_assignment_is_unsubmitted_when_submission_is_absent():
    got = shape.assignment({"id": 1, "name": "A", "due_at": None})
    assert got["submitted"] is False
    assert got["score"] is None


def test_assignment_is_unsubmitted_when_submitted_at_is_null():
    got = shape.assignment(
        {"id": 1, "name": "A", "submission": {"submitted_at": None, "score": None}}
    )
    assert got["submitted"] is False


def test_course_grade_pulls_the_computed_score_out_of_the_enrollment():
    raw = {
        "course_id": 12345,
        "type": "StudentEnrollment",
        "grades": {
            "current_score": 87.4,
            "current_grade": "A-",
            "final_score": 74.1,
            "unposted_current_score": 88.0,
        },
    }
    assert shape.course_grade(raw) == {
        "course_id": 12345,
        "current_score": 87.4,
        "current_grade": "A-",
    }


def test_course_grade_tolerates_an_enrollment_with_no_grades_block():
    got = shape.course_grade({"course_id": 1})
    assert got == {"course_id": 1, "current_score": None, "current_grade": None}


def test_announcement_strips_html_from_the_message():
    raw = {
        "id": 3,
        "title": "Midterm room change",
        "posted_at": "2026-09-08T17:00:00Z",
        "user_name": "Prof Ada",
        "message": "<p>We are in <em>Hebb 100</em>.</p>",
        "context_code": "course_12345",
    }
    assert shape.announcement(raw) == {
        "id": 3,
        "title": "Midterm room change",
        "posted_at": "2026-09-08T17:00:00Z",
        "author": "Prof Ada",
        "message": "We are in Hebb 100.",
        "course_id": 12345,
    }


def test_announcement_survives_a_context_code_that_is_not_a_course():
    got = shape.announcement({"id": 1, "context_code": "group_9"})
    assert got["course_id"] is None


def test_module_lists_item_titles_and_types():
    raw = {
        "id": 8,
        "name": "Week 2 — Caching",
        "state": "started",
        "position": 2,
        "items": [
            {"title": "Lecture 4 slides", "type": "File", "id": 1},
            {"title": "Quiz 2", "type": "Quiz", "id": 2},
        ],
    }
    assert shape.module(raw) == {
        "id": 8,
        "name": "Week 2 — Caching",
        "state": "started",
        "items": [
            {"title": "Lecture 4 slides", "type": "File"},
            {"title": "Quiz 2", "type": "Quiz"},
        ],
    }


def test_module_tolerates_missing_items():
    assert shape.module({"id": 1, "name": "M"})["items"] == []


def test_apply_returns_the_untouched_object_when_full():
    raw = {"id": 1, "name": "N", "course_code": "C", "uuid": "kept-when-full"}
    assert shape.apply(shape.course, raw, full=True) == raw
    assert "uuid" not in shape.apply(shape.course, raw, full=False)
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_shape.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.canvas.shape'`

- [ ] **Step 3: Write `shape.py`**

```python
"""Turn Canvas objects into the handful of fields a person actually asked for.

Pure functions, no I/O, standard library and BeautifulSoup only. Canvas objects
carry 30+ fields including HTML bodies; returning them whole would crowd a
conversation out of its own context window.

Canvas omits keys rather than nulling them, so every reader here uses `.get`.
"""

from typing import Any, Callable

from bs4 import BeautifulSoup


def strip_html(value: str | None) -> str:
    """Plain text from a Canvas HTML body, with whitespace collapsed."""
    if not value:
        return ""
    text = BeautifulSoup(value, "html.parser").get_text(separator=" ")
    return " ".join(text.split())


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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_shape.py -v`
Expected: PASS, 15 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/canvas/shape.py tests/canvas/test_shape.py
git commit -m "feat: add pure Canvas response shaping"
```

---

### Task 3: Course, assignment and grade tools

**Files:**
- Create: `src/ubc_mcp/canvas/tools.py`
- Test: `tests/canvas/test_tools_courses.py`

**Interfaces:**
- Consumes: `CanvasClient` (Task 1), `shape` (Task 2).
- Produces: `async courses(client, *, active_only=True, full=False) -> list[dict]`, `async assignments(client, course_id, *, full=False) -> list[dict]`, `async grades(client, course_id=None, *, full=False) -> list[dict]`.

Tool bodies are plain async functions taking an injected client. They never
touch MCP, never construct a client, and never authenticate — Task 6 owns all
three. That is what keeps them testable with a fake.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/test_tools_courses.py`:

```python
import pytest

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
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_tools_courses.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.canvas.tools'`

- [ ] **Step 3: Write `tools.py`**

```python
"""The tool bodies, as plain async functions over an injected client.

Nothing here constructs a client, authenticates, or imports MCP — `server.py`
owns all three. That separation is what lets every one of these be tested
against a fake with no network and no MCP client in the loop.
"""

import asyncio
from typing import Any

from . import shape

FANOUT_LIMIT = 8


async def _gather_capped(coros: list) -> list:
    """Run coroutines with a concurrency cap, returning results and exceptions.

    A single failing course must not lose the others, so exceptions come back
    as values for the caller to filter.
    """
    semaphore = asyncio.Semaphore(FANOUT_LIMIT)

    async def guarded(coro):
        async with semaphore:
            return await coro

    return await asyncio.gather(*(guarded(c) for c in coros), return_exceptions=True)


async def courses(client, *, active_only: bool = True, full: bool = False) -> list[dict]:
    params: dict[str, Any] = {"include[]": "term"}
    if active_only:
        params["enrollment_state"] = "active"
    raw = await client.paginate("/api/v1/courses", **params)
    return [shape.apply(shape.course, item, full=full) for item in raw]


async def assignments(client, course_id: int, *, full: bool = False) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/assignments", **{"include[]": "submission"}
    )
    return [shape.apply(shape.assignment, item, full=full) for item in raw]


async def _enrolment_grades(client, course_id: int, full: bool) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/enrollments", user_id="self"
    )
    return [shape.apply(shape.course_grade, item, full=full) for item in raw]


async def grades(client, course_id: int | None = None, *, full: bool = False) -> list[dict]:
    """Coursework scores. NOT an official grade — UBC's final grades are in
    Workday, and a Canvas current score can omit unmarked work entirely."""
    if course_id is not None:
        return await _enrolment_grades(client, course_id, full)

    listing = await courses(client)
    names = {c["id"]: c["course_code"] for c in listing}
    results = await _gather_capped(
        [_enrolment_grades(client, c["id"], full) for c in listing]
    )

    out: list[dict] = []
    for course_row, result in zip(listing, results):
        if isinstance(result, BaseException):
            continue
        for row in result:
            if not full:
                row = {**row, "course": names.get(course_row["id"])}
            out.append(row)
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_tools_courses.py -v`
Expected: PASS, 9 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/canvas/tools.py tests/canvas/test_tools_courses.py
git commit -m "feat: add Canvas course, assignment and grade tools"
```

---

### Task 4: Announcement and module tools

**Files:**
- Modify: `src/ubc_mcp/canvas/tools.py`
- Test: `tests/canvas/test_tools_content.py`

**Interfaces:**
- Consumes: `courses` (Task 3), `shape` (Task 2).
- Produces: `async announcements(client, course_id=None, *, since_days=14, full=False) -> list[dict]`, `async modules(client, course_id, *, full=False) -> list[dict]`.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/test_tools_content.py`:

```python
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
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_tools_content.py -v`
Expected: FAIL — `AttributeError: module 'ubc_mcp.canvas.tools' has no attribute 'announcements'`

- [ ] **Step 3: Append to `tools.py`**

Add these imports at the top of the file, alongside the existing ones:

```python
from datetime import UTC, datetime, timedelta
```

Then append:

```python
async def announcements(
    client, course_id: int | None = None, *, since_days: int = 14, full: bool = False
) -> list[dict]:
    """Recent announcements. Canvas addresses these by context code rather than
    by course path, and rejects the call with no codes at all — so an account
    with no active courses returns early rather than asking."""
    if course_id is not None:
        codes = [f"course_{course_id}"]
    else:
        listing = await courses(client)
        codes = [f"course_{c['id']}" for c in listing]
        if not codes:
            return []

    start = (datetime.now(UTC) - timedelta(days=since_days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    raw = await client.paginate(
        "/api/v1/announcements", **{"context_codes[]": codes, "start_date": start}
    )
    return [shape.apply(shape.announcement, item, full=full) for item in raw]


async def modules(client, course_id: int, *, full: bool = False) -> list[dict]:
    raw = await client.paginate(
        f"/api/v1/courses/{course_id}/modules", **{"include[]": "items"}
    )
    return [shape.apply(shape.module, item, full=full) for item in raw]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_tools_content.py -v`
Expected: PASS, 6 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/canvas/tools.py tests/canvas/test_tools_content.py
git commit -m "feat: add Canvas announcement and module tools"
```

---

### Task 5: The whats_due digest

**Files:**
- Modify: `src/ubc_mcp/canvas/tools.py`
- Test: `tests/canvas/test_tools_whats_due.py`

**Interfaces:**
- Consumes: `courses`, `assignments`, `_gather_capped` (Tasks 3–4).
- Produces: `async whats_due(client, *, days=14, full=False) -> list[dict]`.

This is the tool the module exists for. It fans out over active courses,
keeps unsubmitted work due inside the window, and sorts by due date.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/test_tools_whats_due.py`:

```python
from datetime import UTC, datetime, timedelta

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
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_tools_whats_due.py -v`
Expected: FAIL — `AttributeError: module 'ubc_mcp.canvas.tools' has no attribute 'whats_due'`

- [ ] **Step 3: Append to `tools.py`**

```python
def _due_within(due_at: str | None, *, days: int) -> bool:
    """True when a due date is in the future and inside the window.

    Canvas returns ISO-8601 with a trailing Z, which `fromisoformat` accepts
    only from Python 3.11 onward; this project requires 3.12.
    """
    if not due_at:
        return False
    try:
        due = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    now = datetime.now(UTC)
    return now <= due <= now + timedelta(days=days)


async def whats_due(client, *, days: int = 14, full: bool = False) -> list[dict]:
    """Unsubmitted work due in the next `days`, across every active course.

    Exists because this is the question worth asking most often and costs N+1
    round-trips otherwise: one call to list courses, then one per course. The
    fan-out is concurrent and a single failing course is skipped rather than
    losing the rest.
    """
    listing = await courses(client)
    if not listing:
        return []

    results = await _gather_capped(
        [assignments(client, c["id"], full=full) for c in listing]
    )

    rows: list[dict] = []
    for course_row, result in zip(listing, results):
        if isinstance(result, BaseException):
            continue
        for item in result:
            due_at = item.get("due_at")
            submitted = item.get("submitted")
            if full:
                submission = item.get("submission") or {}
                submitted = bool(submission.get("submitted_at"))
            if submitted or not _due_within(due_at, days=days):
                continue
            rows.append({
                "course": course_row["course_code"],
                "assignment": item.get("name"),
                "due_at": due_at,
                "points_possible": item.get("points_possible"),
                "url": item.get("url") or item.get("html_url"),
            })

    rows.sort(key=lambda row: row["due_at"])
    return rows
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_tools_whats_due.py -v`
Expected: PASS, 8 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/canvas/tools.py tests/canvas/test_tools_whats_due.py
git commit -m "feat: add the whats_due digest across active courses"
```

---

### Task 6: MCP registration and re-authentication

**Files:**
- Modify: `src/ubc_mcp/server.py`
- Test: `tests/canvas/test_server_canvas.py`

**Interfaces:**
- Consumes: everything from Tasks 1–5, plus `ensure_session` and the credential providers already wired in `server.py`.
- Produces: `async with_canvas(ctx, fn, user_id=None)` and six registered tools — `ubc_canvas_courses`, `ubc_canvas_assignments`, `ubc_canvas_grades`, `ubc_canvas_announcements`, `ubc_canvas_modules`, `ubc_canvas_whats_due`.

Read `src/ubc_mcp/server.py` first. Follow its existing shape: a plain async
function holding the logic, a thin `@server.tool` wrapper that catches
`UbcAuthError` and returns `str(exc)`.

- [ ] **Step 1: Write the failing tests**

Create `tests/canvas/test_server_canvas.py`:

```python
import pytest

from ubc_mcp.auth.errors import DuoNotApproved, SessionExpired
from ubc_mcp.server import with_canvas


class FakeCtx:
    pass


async def test_with_canvas_runs_the_callable_and_returns_its_value(monkeypatch):
    calls = {"sessions": 0}

    async def fake_ensure(*a, **k):
        calls["sessions"] += 1
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", lambda session: "CLIENT")

    got = await with_canvas(FakeCtx(), lambda client: _async(client))
    assert got == "CLIENT"
    assert calls["sessions"] == 1


async def _async(value):
    return value


async def test_with_canvas_reauthenticates_once_when_the_session_is_dead(monkeypatch):
    """A session can pass its probe and still 401 moments later."""
    calls = {"sessions": 0, "runs": 0}

    async def fake_ensure(*a, **k):
        calls["sessions"] += 1
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", lambda session: "CLIENT")

    async def fn(client):
        calls["runs"] += 1
        if calls["runs"] == 1:
            raise SessionExpired("dead")
        return "second try"

    assert await with_canvas(FakeCtx(), fn) == "second try"
    assert calls["sessions"] == 2
    assert calls["runs"] == 2


async def test_with_canvas_gives_up_after_one_retry(monkeypatch):
    calls = {"runs": 0}

    async def fake_ensure(*a, **k):
        return object()

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    monkeypatch.setattr("ubc_mcp.server.CanvasClient", lambda session: "CLIENT")

    async def fn(client):
        calls["runs"] += 1
        raise SessionExpired("still dead")

    with pytest.raises(SessionExpired):
        await with_canvas(FakeCtx(), fn)
    assert calls["runs"] == 2


async def test_with_canvas_does_not_retry_other_auth_errors(monkeypatch):
    """A refused Duo push is not something a second attempt fixes."""
    calls = {"runs": 0}

    async def fake_ensure(*a, **k):
        calls["runs"] += 1
        raise DuoNotApproved("not approved")

    monkeypatch.setattr("ubc_mcp.server.ensure_session", fake_ensure)
    with pytest.raises(DuoNotApproved):
        await with_canvas(FakeCtx(), lambda client: _async("x"))
    assert calls["runs"] == 1


async def test_canvas_tools_are_registered():
    from ubc_mcp.server import server

    names = {tool.name for tool in await server.list_tools()}
    assert {
        "ubc_canvas_courses", "ubc_canvas_assignments", "ubc_canvas_grades",
        "ubc_canvas_announcements", "ubc_canvas_modules", "ubc_canvas_whats_due",
    } <= names


async def test_grade_tool_description_warns_it_is_not_official():
    """A student reading a Canvas current score as their final standing would
    be misled; UBC's official grades live in Workday."""
    from ubc_mcp.server import server

    tools = {tool.name: tool for tool in await server.list_tools()}
    description = (tools["ubc_canvas_grades"].description or "").lower()
    assert "workday" in description or "not official" in description
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/canvas/test_server_canvas.py -v`
Expected: FAIL — `ImportError: cannot import name 'with_canvas' from 'ubc_mcp.server'`

- [ ] **Step 3: Extend `server.py`**

Add these imports alongside the existing ones:

```python
from .auth.errors import SessionExpired
from .canvas import tools as canvas_tools
from .canvas.client import CanvasClient
```

Add the runner and the six tools:

```python
async def with_canvas(ctx: Context, fn, user_id: str | None = None):
    """Run `fn(client)` against Canvas, signing in first if needed.

    Authentication is transparent: with a valid session this costs a ~100ms
    probe and no browser. Without one, the sign-in flow runs, which is why
    these tools take `ctx` — the page reaches the user through URL-mode
    elicitation.

    A session can pass its probe and still 401 moments later, so a
    `SessionExpired` from the call itself earns exactly one retry: the stored
    session is deleted so the retry cannot re-probe the same dead one, and a
    genuinely broken session raises rather than looping.
    """
    target = get_target("canvas")
    user_id = user_id or current_user_id()
    sessions = _default_sessions()
    surface = McpLoginSurface(ctx)
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(_default_credentials(), surface),
    ])

    for attempt in (1, 2):
        session = await ensure_session(
            user_id, target, sessions=sessions,
            credentials=credentials, surface=surface,
        )
        client = CanvasClient(session)
        try:
            return await fn(client)
        except SessionExpired:
            if attempt == 2:
                raise
            sessions.delete(user_id, target.name)
        finally:
            await client.aclose()

    raise SessionExpired("The Canvas session could not be renewed.")


@server.tool(name="ubc_canvas_courses")
async def ubc_canvas_courses(
    active_only: bool = True, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List the user's Canvas courses. Signs in automatically if needed."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.courses(c, active_only=active_only, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_assignments")
async def ubc_canvas_assignments(
    course_id: int, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List a course's assignments, with whether each has been submitted."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.assignments(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_grades")
async def ubc_canvas_grades(
    course_id: int | None = None, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """Coursework scores from Canvas, for one course or all of them.

    These are NOT official grades. UBC's official record lives in Workday; a
    Canvas current score reflects only what an instructor has marked so far and
    can omit whole assessments.
    """
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.grades(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_announcements")
async def ubc_canvas_announcements(
    course_id: int | None = None, since_days: int = 14,
    full: bool = False, ctx: Context | None = None,
) -> list[dict] | str:
    """Recent Canvas announcements, for one course or all of them."""
    try:
        return await with_canvas(
            ctx,
            lambda c: canvas_tools.announcements(
                c, course_id, since_days=since_days, full=full
            ),
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_modules")
async def ubc_canvas_modules(
    course_id: int, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List a course's modules and the items inside them."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.modules(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_whats_due")
async def ubc_canvas_whats_due(
    days: int = 14, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """Unsubmitted work due in the next `days`, across every active course,
    sorted by due date."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.whats_due(c, days=days, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/canvas/test_server_canvas.py -v`
Expected: PASS, 6 tests.

If `@server.tool` rejects any signature, adapt **only** the registration — the
`with_canvas` runner and the `canvas_tools` functions must not change shape.

- [ ] **Step 5: Run the full suite**

Run: `uv run pytest -q`
Expected: all prior tests plus the new ones, 2 skipped, no warnings.

- [ ] **Step 6: Commit**

```bash
git add src/ubc_mcp/server.py tests/canvas/test_server_canvas.py
git commit -m "feat: register the six Canvas tools with transparent auth"
```

---

### Task 7: Real fixtures, live test and docs

**Files:**
- Create: `_dev/capture_canvas.py`
- Create: `tests/canvas/test_live_canvas.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: everything.
- Produces: a capture script that replaces documentation-derived fixtures with sanitized real ones, plus an opt-in live test.

> **Every fixture in Tasks 2–5 was written from Canvas's public API
> documentation, not from this tenant.** That is the largest unverified
> assumption in the module. This task builds the tool that closes it — the same
> pattern that caught three wrong assumptions during CWL discovery.

- [ ] **Step 1: Write the capture script**

Create `_dev/capture_canvas.py`:

```python
"""Capture sanitized real Canvas responses as test fixtures.

    uv run python _dev/capture_canvas.py

Signs in (reusing a stored session if there is one), hits each endpoint the
module uses, strips anything identifying, and writes to
_dev/fixtures/canvas/. Compare these against the documentation-derived
fixtures in tests/canvas/ and correct shape.py wherever they disagree.

Never writes cookies, tokens, names, emails or free-text bodies.
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from ubc_mcp.auth.flow import ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS
from ubc_mcp.canvas.client import CanvasClient

OUT = Path(__file__).parent / "fixtures" / "canvas"

# Anything that could identify a person or authorise a request.
REDACT_KEYS = {
    "access_token", "avatar_url", "bio", "body", "computed_current_score",
    "computed_final_score", "email", "html_url", "integration_id",
    "last_login", "locale", "login_id", "message", "name", "primary_email",
    "short_name", "sis_course_id", "sis_user_id", "sortable_name", "time_zone",
    "title", "user_name", "uuid",
}


def sanitize(value):
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if k in REDACT_KEYS and v is not None else sanitize(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


class LoudSurface:
    def __init__(self):
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", file=sys.stderr, flush=True)
        return handle


async def main() -> None:
    scratch = tempfile.mkdtemp(prefix="ubc-canvas-capture-")
    surface = LoudSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(scratch), surface),
    ])
    print("signing in...", file=sys.stderr, flush=True)
    session = await ensure_session(
        "capture", CANVAS,
        sessions=FileSessionStore(scratch),
        credentials=credentials,
        surface=surface,
    )

    client = CanvasClient(session)
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        courses = await client.paginate(
            "/api/v1/courses", **{"enrollment_state": "active", "include[]": "term"}
        )
        captures = {"courses": courses}
        print(f"{len(courses)} active courses", file=sys.stderr, flush=True)

        if courses:
            cid = courses[0]["id"]
            captures["assignments"] = await client.paginate(
                f"/api/v1/courses/{cid}/assignments", **{"include[]": "submission"}
            )
            captures["enrollments"] = await client.paginate(
                f"/api/v1/courses/{cid}/enrollments", user_id="self"
            )
            captures["modules"] = await client.paginate(
                f"/api/v1/courses/{cid}/modules", **{"include[]": "items"}
            )
            captures["announcements"] = await client.paginate(
                "/api/v1/announcements", **{"context_codes[]": [f"course_{cid}"]}
            )

        for name, payload in captures.items():
            path = OUT / f"{name}.json"
            path.write_text(json.dumps(sanitize(payload), indent=2))
            count = len(payload) if isinstance(payload, list) else 1
            print(f"wrote {path}  ({count} items)", file=sys.stderr, flush=True)
    finally:
        await client.aclose()

    print(
        "\nCompare these against the fixtures in tests/canvas/ and correct "
        "shape.py wherever Canvas disagrees with the documentation.",
        file=sys.stderr, flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 2: Verify it parses without running it**

Run: `uv run python -c "import ast; ast.parse(open('_dev/capture_canvas.py').read()); print('ok')"`
Expected: `ok`

**Do not run the script.** It performs a real login with the project owner's
credentials and may need a Duo push approved on their phone. It is theirs to
run. Say so plainly in your report.

- [ ] **Step 3: Write the live test**

Create `tests/canvas/test_live_canvas.py`:

```python
"""End-to-end against real Canvas.

    UBC_LIVE_TESTS=1 uv run pytest tests/canvas/test_live_canvas.py -v -s

The `-s` is not optional: a sign-in URL may be printed and pytest swallows
stdout without it. Never runs in CI.
"""

import os
import sys
import tempfile

import pytest

from ubc_mcp.auth.flow import ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS
from ubc_mcp.canvas import tools
from ubc_mcp.canvas.client import CanvasClient

pytestmark = pytest.mark.skipif(
    os.environ.get("UBC_LIVE_TESTS") != "1",
    reason="set UBC_LIVE_TESTS=1 to run live tests",
)


class AnnouncingSurface:
    def __init__(self):
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", file=sys.stderr, flush=True)
        return handle


async def _client():
    scratch = tempfile.mkdtemp(prefix="ubc-canvas-live-")
    surface = AnnouncingSurface()
    session = await ensure_session(
        "livetest", CANVAS,
        sessions=FileSessionStore(scratch),
        credentials=ChainCredentialProvider([
            EnvCredentialProvider(),
            FileCredentialProvider(FileCredentialStore(scratch), surface),
        ]),
        surface=surface,
    )
    return CanvasClient(session)


@pytest.mark.live
async def test_real_courses_and_whats_due():
    client = await _client()
    try:
        courses = await tools.courses(client)
        print(f"\n{len(courses)} active courses", file=sys.stderr, flush=True)
        for course in courses:
            print(f"  {course['course_code']}: {course['name']}",
                  file=sys.stderr, flush=True)
        assert isinstance(courses, list)
        for course in courses:
            assert set(course) == {"id", "course_code", "name", "term"}, (
                "shape.course does not match what Canvas actually returned — "
                "run _dev/capture_canvas.py and correct shape.py"
            )

        due = await tools.whats_due(client, days=30)
        print(f"{len(due)} items due in 30 days", file=sys.stderr, flush=True)
        for row in due[:10]:
            print(f"  {row['due_at']}  {row['course']}  {row['assignment']}",
                  file=sys.stderr, flush=True)
    finally:
        await client.aclose()
```

- [ ] **Step 4: Confirm the live test skips by default**

Run: `uv run pytest tests/canvas/test_live_canvas.py -v`
Expected: 1 skipped, no errors.

Run: `uv run pytest -q`
Expected: everything passing, 3 skipped now (2 auth + 1 Canvas).

- [ ] **Step 5: Extend `README.md`**

Add a section after the existing tool table, before "Signing in":

````markdown
## Canvas

| Tool | What it does |
|---|---|
| `ubc_canvas_courses(active_only=True)` | Your Canvas courses |
| `ubc_canvas_assignments(course_id)` | A course's assignments, with submission state |
| `ubc_canvas_grades(course_id=None)` | Coursework scores — **not official grades** |
| `ubc_canvas_announcements(course_id=None, since_days=14)` | Recent announcements |
| `ubc_canvas_modules(course_id)` | Modules and their items |
| `ubc_canvas_whats_due(days=14)` | Unsubmitted work due soon, across all courses |

Every tool signs you in automatically if needed, and takes `full=True` to
return Canvas's untrimmed JSON instead of the summarised fields.

**Grades are coursework only.** `ubc_canvas_grades` reports what an instructor
has marked in Canvas so far. It is not your official standing — that lives in
Workday — and it can omit entire assessments that have not been graded yet.

**Why there is no API token.** UBC has disabled self-service access tokens
(`/profile/settings` shows "+ New Access Token" greyed out), so these tools use
your CWL session instead. The upside is that no browser runs after sign-in:
Canvas's REST API accepts the session cookie directly, so this is plain JSON
over HTTPS.

**Fixture caveat.** The test fixtures for Canvas response shapes were written
from Canvas's public API documentation, not captured from a real account. Run
`uv run python _dev/capture_canvas.py` to replace them with sanitized real
responses and correct `shape.py` wherever they disagree.
````

- [ ] **Step 6: Commit**

```bash
git add _dev/capture_canvas.py tests/canvas/test_live_canvas.py README.md
git commit -m "test: add Canvas capture script, live test and docs"
```

---

## Self-Review

**Spec coverage:**

| Spec requirement | Task |
|---|---|
| `CanvasClient` with get/paginate | 1 |
| Link-header pagination, `max_pages` cap, `per_page=100` | 1 |
| 401 → `SessionExpired`; other non-2xx → `ServiceUnreachable` | 1 |
| Cookies via `build_request` + `set_cookie_header` | 1 |
| `shape.py` pure, no I/O | 2 |
| HTML stripped from announcements | 2 |
| `full=True` escape hatch on every tool | 2 (`apply`), 3–5 (threaded), 6 (exposed) |
| Six tools with the specified fields | 3, 4, 5 |
| `whats_due` fan-out, cap 8, partial-failure tolerance | 5 |
| `grades` warns it is not official | 3 (docstring), 6 (tool description + test) |
| `announcements`/`grades` `course_id=None` = all courses | 3, 4 |
| Transparent auth, one retry on `SessionExpired` | 6 |
| Read-only: no write verb anywhere | 1 (client exposes only get/paginate) |
| Four test layers | 1–2 (units), 3–5 (tools), 6 (server), 7 (live) |
| `_dev/capture_canvas.py` replaces guessed fixtures | 7 |
| No Playwright import in `ubc_mcp/canvas/` | all — none imports it |

**Placeholder scan:** none. Every code step carries complete code, ready to
use as written.

**Type consistency:** `courses` returns dicts with `id` / `course_code` /
`name` / `term`, and Tasks 3–5 read exactly those keys. `assignment` produces
`url` (not `html_url`), and `whats_due` falls back to `html_url` only on the
`full=True` path where the raw object is passed through. `_gather_capped` is
defined once in Task 3 and reused in Tasks 3 and 5. `CanvasClient.aclose` is
defined in Task 1 and called in Tasks 6 and 7.

**Known risks carried into execution:**

1. **Every fixture in Tasks 2–5 is documentation-derived, not captured.** If
   Canvas's real payloads differ, the unit tests still pass while the live test
   fails. Task 7 exists for this, and the live test asserts the exact key set of
   a shaped course so a mismatch names itself.
2. **`/api/v1/announcements` requires `context_codes[]`.** The parameter is
   passed as a list; whether the installed httpx serialises that as repeated
   query parameters the way Canvas expects is verified by a unit test against
   the recorded call, not against Canvas itself. The live test is what proves it.
3. **`enrollments` returns one row per enrolment**, and a student auditing or
   enrolled twice in a course could produce duplicate grade rows. Not handled;
   surfaced here rather than guessed at.
