# Piazza Module — Design

**Date:** 2026-09-27
**Status:** Approved for implementation
**Scope:** `ubc_mcp.piazza`: read-only Piazza access, signed in through Canvas
**Depends on:** the CWL auth and Canvas modules (built, merged)
**Evidence:** `_dev/FINDINGS.md`, "Piazza discovery findings"

## Purpose

Let a student ask Claude what is happening on their courses' Piazza: what's
new, what was pinned, what a post and its answers say, whether a question
was already asked.

## Why this exists in this form

UBC students have no Piazza password worth using. They reach Piazza from a
link in Canvas, which signs a launch request that logs them in. Discovery
showed that this launch can be replayed in plain HTTP from a valid Canvas
session, with no browser and no Duo:

    Canvas session
      -> GET  /api/v1/courses/:id/external_tools/sessionless_launch?id=:tool
      -> GET  <launch url>            (HTML form, OAuth-signed LTI 1.1 fields)
      -> POST piazza.com/basic_lti    (sets session_id; page embeds lti.auth)
      -> POST logic/api user.lti_login {lti_auth}   (sets piazza_session)

One launch signs in to every Piazza class the student belongs to, including
ones not linked from Canvas (CPSC 424). The Piazza session lasts 14 days.

## Constraints

1. **Read-only, by allowlist.** Every Piazza API call is a POST to
   `logic/api`, so "no POST path exists" (the Canvas client's guarantee)
   cannot hold. Instead `PiazzaClient.call` refuses any method not in
   `READ_METHODS`: `user.status`, `network.get_my_feed`,
   `network.filter_feed`, `content.get`, `network.search`. Sign-in's
   `user.lti_login` lives in the launch code, not the client.
2. **No browser.** Nothing in `ubc_mcp.piazza` imports Playwright.
3. **Trimmed by default, `full=True` for raw objects**, as in Canvas.
4. **No names.** Shaped output carries no author names or user ids; posts
   may be anonymous to classmates, and the model should not undo that.
5. **Nothing sensitive in results:** no cookies, no launch URLs, no tokens.

One side effect is accepted: `content.get` marks the post as read on
Piazza, exactly as opening it in a browser does. The tool's description
says so.

## Components

| File | Role |
|---|---|
| `piazza/launch.py` | Find a course with a Piazza tab; replay the launch; return a `Session(service="piazza")` |
| `piazza/client.py` | `PiazzaClient.call(method, **params)`: allowlist, cookies, `CSRF-Token` header, error mapping |
| `piazza/shape.py` | Pure functions from Piazza objects to trimmed dicts |
| `piazza/tools.py` | Tool bodies over an injected client, including course resolution |
| `piazza/errors.py` | `PiazzaError`, a user-facing failure |
| `server.py` | `with_piazza`, the four tools, logout and status coverage |

### Launch

`sign_in(canvas, user_id)` lists active Canvas courses, reads each one's
tabs, and takes the first tab labelled "Piazza"
(`context_external_tool_<id>`). No such tab raises `PiazzaError` ("None of
your Canvas courses links to Piazza"). It then performs the four steps above
with one `httpx.AsyncClient` (redirects followed, no Canvas cookies: the
launch URL's verifier is the credential) and returns the Piazza cookies as a
`storage_state`, so `Session.cookies()` and `FileSessionStore` work as they
do for Canvas. A missing form, a missing `lti.auth`, or an error from
`user.lti_login` raises `PiazzaError` naming the step, so a Piazza page
change reads as "the Piazza launch changed", not as a silent failure.

### Client

`call(method, **params)` POSTs `{"method", "params"}` to
`https://piazza.com/logic/api?method=<m>` with the session cookies and
`CSRF-Token: <session_id cookie>`. Piazza reports errors in the body with
HTTP 200, so the body decides:

| Response | Raised |
|---|---|
| transport error, non-2xx, non-JSON | `ServiceUnreachable` |
| `error` mentions authentication / login | `SessionExpired` |
| any other `error` | `PiazzaError(error)` |
| otherwise | returns `result` |

### Session lifecycle: `with_piazza`

Mirrors `with_canvas`. Load `sessions/<user>/piazza.json`; if absent, run
`sign_in` inside `with_canvas` (so an expired Canvas session renews the
usual way, page and all) and save the result. Run the tool; on
`SessionExpired`, delete the Piazza session and try once more, which
relaunches. No probe request: an expired session costs one failed call,
and it happens every two weeks.

`ubc_logout` also deletes the Piazza session (when `service` is omitted or
is `"piazza"`), and `ubc_auth_status` reports it.

### Course resolution

`course` accepts anything `sites.registry.course_key` understands ("CPSC
340", "cpsc340", a Canvas code) or a Piazza network id. Networks are keyed
by `course_key(course_number)`; when several match (past offerings), the
latest `start_date` wins. No match raises `PiazzaError` listing the current
classes. Canvas-linked networks use the Canvas code as `course_number`, so
this matches the codes `ubc_canvas_courses` returns.

## Tools

| Tool | Piazza call | Returns |
|---|---|---|
| `ubc_piazza_classes(current_only=True)` | `user.status` | `{id, course, name, term}` per class; `current_only` keeps this term's (Piazza's term label, e.g. "Winter Term 2 2026" for 2025W2) |
| `ubc_piazza_feed(course, unread_only=False, since_days=7, limit=30)` | `network.get_my_feed`, or `network.filter_feed {unread: 1}` | posts updated within `since_days`, newest first, pinned ones first |
| `ubc_piazza_post(course, number)` | `content.get` | the post, the instructor and student answers, follow-ups with replies |
| `ubc_piazza_search(course, query)` | `network.search` | matching posts with a snippet |

The feed pages through Piazza's results (50 per request, at most 10 pages)
until a page reaches past the window, Piazza reports no `more`, or `limit`
is met. A single page is not enough: on the first live run CPSC 340 had 47
posts in 14 days, and one 30-item page silently dropped the rest.

Feed and search rows: `number, subject, type, updated, unread, pinned,
tags, folders, snippet, url` (`url` = `https://piazza.com/class/<nid>/post/<nr>`).
HTML is stripped to text with the Canvas module's `strip_html`.

A post: `number, subject, type, created, tags, folders, body,
instructor_answer, student_answer, followups[{text, created, replies[]}],
url`. Question/answer bodies are the latest entry of each `history`.

## What was verified, and what was not

Verified live on 2026-09-27: the launch, `user.status`,
`network.get_my_feed`, `network.filter_feed {unread: 1}`, `network.search`,
and `content.get` on a note and on a question with an instructor answer.
**Not yet seen live:** a student answer (`s_answer`) and follow-ups
(`followup` / `feedback` children, whose text is in `subject`, per
the widely used unofficial clients). Test fixtures for those are built from
that documented shape and must be corrected against a real post.

## Out of scope

- Writing anything: posting, answering, voting, marking read on purpose.
- Piazza posts in `ubc_whats_due`. A natural follow-up (pinned posts often
  carry deadline changes), but a separate decision.
- Courses whose Piazza is reachable only by join code and have never been
  opened; `user.status` lists only classes the student is enrolled in.
