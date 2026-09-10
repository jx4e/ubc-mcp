# Canvas Service Module — Design

**Date:** 2026-09-09
**Status:** Approved for planning
**Scope:** `ubc_mcp.canvas` — read-only Canvas access over the CWL session
**Depends on:** `docs/superpowers/specs/2026-08-31-cwl-auth-design.md` (built, merged)

## Purpose

Answer a student's ordinary questions about their courses — what is due, how am
I doing, what did I miss — from Claude, without opening a browser.

## Why this exists in this form

UBC has **disabled self-service Canvas access tokens**. `/profile/settings`
shows "+ New Access Token" greyed out: *"Your Canvas administrators have chosen
to limit your ability to generate your own access token."* A token-based module
is therefore unavailable to an ordinary student, and the CWL session is the only
route in.

The consolation is decisive: **the Canvas REST API accepts the CWL session
cookie directly.** Discovery verified `/api/v1/users/self`,
`/api/v1/users/self/profile` and `/api/v1/courses` all return
`200 application/json` with the session and `401 application/json` without it.

So this module never scrapes HTML and never drives a browser. After login it is
`httpx` against documented JSON endpoints:

    ensure_session() -> Session.cookies() -> httpx -> /api/v1/... -> JSON

That is a materially better position than the original plan assumed. It also
means `beautifulsoup4`, a dependency added for scraping, is used here only to
strip HTML out of announcement bodies.

## Constraints

1. **Read-only.** `get` and `paginate` are the only verbs the client exposes.
   No POST path exists, so the project's "never submits a form on your behalf"
   promise holds structurally rather than by discipline. Canvas would also
   require the `_csrf_token` cookie echoed as `X-CSRF-Token` for writes; that
   machinery is deliberately absent.
2. **No browser after login.** Nothing in `ubc_mcp.canvas` imports Playwright.
3. **Trimmed responses by default, with an escape hatch.** Canvas objects carry
   30+ fields including HTML bodies. Every tool trims to a hand-picked set and
   accepts `full=True` to return the untouched object.
4. **Nothing sensitive reaches the transcript beyond the data asked for.** No
   cookies, no `storage_state`, no session material in any tool result.
5. Python 3.12+, async throughout, `httpx`.

## Authentication: transparent

Every Canvas tool calls `ensure_session` itself rather than requiring a prior
`ubc_login`.

With a valid session this is a ~100ms probe with no browser. Without one, the
existing sign-in flow runs — which means a Canvas tool can open a sign-in page
mid-conversation, roughly monthly. That is accepted deliberately: it interrupts
exactly when an interruption is warranted, and the alternative makes the model
orchestrate two steps for every question and sometimes get it wrong.

The cost is that Canvas tools take `ctx` for elicitation, coupling them to MCP
more tightly than the auth library is. The tool *bodies* stay plain async
functions taking an injected client, so they remain testable without a client.

## Architecture

```
src/ubc_mcp/canvas/
  client.py    # CanvasClient: httpx over Session.cookies(), pagination, errors
  shape.py     # pure dict -> dict trimming; no I/O
  tools.py     # the six tool bodies as plain async functions
```

`server.py` registers the tools. `shape.py` importing nothing but the standard
library and BeautifulSoup is deliberate: the fiddliest and most drift-prone code
becomes the easiest to test, and a Canvas field rename is a one-line change in
one place.

### CanvasClient

```python
class CanvasClient:
    def __init__(self, session: Session, base_url: str = "https://canvas.ubc.ca") -> None
    async def get(self, path: str, **params) -> dict | list
    async def paginate(self, path: str, *, max_pages: int = 20, **params) -> list[dict]
```

Three behaviours it must get right:

**Pagination.** Canvas returns 10 items per page by default and signals more
through a `Link` header with `rel="next"`. A client that ignores it silently
returns the first 10 assignments and looks correct — the worst available bug,
because the failure is a missed deadline rather than an error. `paginate`
follows the chain, requests `per_page=100`, and stops at `max_pages` so a
pathological account cannot hang a tool call.

**401 means the session died.** The client raises `SessionExpired`. The tool
layer re-runs `ensure_session` once and retries — the same rotate-and-retry
shape the auth module already uses for a stale password. At most one retry, so
a genuinely broken session cannot loop.

**Everything else non-2xx** raises `ServiceUnreachable` carrying the status, so
a Canvas outage reads differently from an expired login.

## Tools

All are read-only and all accept `full: bool = False`.

| Tool | Endpoint | Trimmed fields |
|---|---|---|
| `ubc_canvas_courses(active_only=True)` | `/courses?enrollment_state=active&include[]=term` | `id`, `course_code`, `name`, `term` |
| `ubc_canvas_assignments(course_id)` | `/courses/{id}/assignments?include[]=submission` | `name`, `due_at`, `points_possible`, `submitted`, `score`, `html_url` |
| `ubc_canvas_grades(course_id=None)` | `/courses/{id}/enrollments?user_id=self` | `course`, `current_score`, `current_grade`; per-assignment scores when a course is named |
| `ubc_canvas_announcements(course_id=None, since_days=14)` | `/announcements?context_codes[]=course_{id}` | `course`, `title`, `posted_at`, `author`, `message` (HTML stripped) |
| `ubc_canvas_modules(course_id)` | `/courses/{id}/modules?include[]=items` | `name`, `state`, and each item's `title` and `type` |
| `ubc_canvas_whats_due(days=14)` | fan-out over active courses | `course`, `assignment`, `due_at`, `submitted`, sorted by `due_at` |

`announcements` and `grades` both accept `course_id=None`, which means every active course: they resolve the course list first, then query. `announcements` needs one `context_codes[]` entry per course, so this is a single request either way; `grades` is one request per course, fanned out like `whats_due`.

`whats_due` exists because the question it answers is the most common one and
costs N+1 round-trips otherwise. It fans out with `asyncio.gather` over active
courses at a concurrency cap of 8, keeps unsubmitted work due within `days`, and
sorts by due date. One call for the model; N in flight underneath.

`grades` deliberately reports coursework only. UBC's official final grades live
in Workday, not Canvas, and the tool's description must say so — a student
reading a Canvas "current score" as their final standing would be misled.

## Error handling

Reuses the auth module's hierarchy rather than inventing a parallel one:

- `SessionExpired` — 401 from Canvas; triggers one re-authentication and retry
- `ServiceUnreachable` — network failure or non-2xx from Canvas, carrying status
- `UbcAuthError` subclasses propagate from `ensure_session` unchanged

This also closes a deferred finding from the auth module's whole-branch review: `SessionExpired` was declared in `errors.py` and never raised by anything. This module is its first real caller.

A tool that cannot answer returns a sentence saying why, never a stack trace.

## Testing

**Layer 1 — shaping.** Pure `dict -> dict` tests: fields kept, fields dropped,
missing keys tolerated (Canvas omits rather than nulls), HTML stripped from
announcement bodies, `full=True` returning the object untouched.

**Layer 2 — client, via `httpx.MockTransport`.** Pagination is the priority:
a two-page `Link` chain must yield both pages' items, a missing `rel="next"`
must stop, and `max_pages` must cap a runaway. Plus 401 → `SessionExpired`,
500 → `ServiceUnreachable`, and confirmation that the session's cookies are
attached to the request.

**Layer 3 — tools against a fake client.** Including: `whats_due` filters out
submitted work, sorts by due date, and survives one course erroring without
losing the rest.

**Layer 4 — live.** `@pytest.mark.live` behind `UBC_LIVE_TESTS=1`, one test that
lists courses against real Canvas. Never in CI.

### Fixtures are guesses until captured

No real Canvas JSON exists in this repo. Layer 1 and 2 fixtures will be written
from Canvas's public API documentation — stable, but not the same as this
tenant's actual responses.

`_dev/capture_canvas.py` closes that gap, following the pattern that worked for
CWL discovery: log in, hit each endpoint once, strip names, emails, IDs and free
text, and write sanitized fixtures to `tests/fixtures/canvas/`. Until it is run,
every fixture carries a header comment saying it is documentation-derived and
unverified.

## Out of scope

- Writing anything to Canvas: submissions, comments, quiz answers, file uploads.
- Files and downloads. Worth having, but the shape differs enough (binary,
  large, needing a save path) to deserve its own decision.
- Caching. Every tool call hits Canvas. Worth revisiting once real usage shows
  which calls repeat, not before.
- Workday and SSC. Same auth module, separate service records, separate specs.
