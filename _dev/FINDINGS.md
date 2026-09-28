# Canvas CWL discovery findings

Captured 2026-09-09 from a real login by the account owner, via
`_dev/discover_canvas.py`. Raw capture in `_dev/fixtures/` (gitignored — it
contains authenticated API response bodies with personal data).

## Auth chain

`https://canvas.ubc.ca/` redirects **straight** to the identity provider —
no interstitial, no "Login with CWL" button:

| Stage | URL |
|---|---|
| entry | `https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO?execution=e1s1` |
| after CWL submit | `https://api-ee00e039.duosecurity.com/prompt/<id>?authkey=...` |
| after Duo | `https://canvas.ubc.ca/` |

Duo is a **full-page redirect**, not an iframe, so `ServiceTarget.is_duo()`'s
host check is the right test. The Duo host is per-tenant
(`api-ee00e039.duosecurity.com`), so match the `duosecurity.com` suffix, never
the full host.

## CWL form — the real markup

```html
<input type="hidden" name="csrf_token" value="...">
<input class="form-element" id="username" name="j_username" type="text" autofocus>
<input class="form-element" id="password" name="j_password" type="password">
<button class="... btn" type="submit" name="_eventId_proceed" onclick="...">
```

**The field names are `j_username` / `j_password`** (Shibboleth convention), so
the module's original first candidate `input[name='username']` matched **zero
elements**. It still worked only because a comma-joined selector resolves to the
first *matching* element — luck, not design.

Confirmed selector counts on the live page:

| Candidate | Matches |
|---|---|
| `input[name='username']` | **0** |
| `input#username` | 1 |
| `input[type='text']` | 1 (same element) |
| `input[name='password']` | **0** |
| `input#password` | 1 |
| `input[type='password']` | 1 (same element) |
| `button[type='submit']` | 1 |
| `button[name='_eventId_proceed']` | 1 (**same element** — one button carries both) |
| `input[type='submit']`, `#cwl-login-button` | 0 |

**Resolution:** use single selectors, not comma lists. This also retires the
deferred risk that `fill`/`click` take the first DOM match from a list.

## Session probe — the important negative result

`https://canvas.ubc.ca/api/v1/users/self`

| State | Status | Content-Type | Redirect |
|---|---|---|---|
| unauthenticated | **401** | `application/json` | none |
| authenticated | **200** | `application/json` | none |

It answers a clean 401 rather than 200-with-an-HTML-login-page, so
`probe_session`'s "2xx means valid, no redirects followed" rule is correct as
built. Same result for `/api/v1/users/self/profile` and `/api/v1/courses`.

## Cookies — and a bug this exposed

15 cookies. Names and expiries only; values were never recorded.

**`authentication.ubc.ca` (the CWL identity provider)**

| Cookie | Expiry |
|---|---|
| `__Host-shib_idp_session` | **session cookie** (no expiry) |
| `__Host-JSESSIONID` | **session cookie** |
| `AWSALB`, `AWSALBCORS` | 7 days (load-balancer stickiness, not auth) |

The IdP session is a browser-session cookie. Playwright's `storage_state`
persists those, so it survives a round-trip mechanically, but its server-side
lifetime is unknown and not observable from here. This partly answers the
spec's open question: nothing on disk expires it, so how often a browser is
needed depends on Shibboleth's server-side timeout.

**`api-ee00e039.duosecurity.com`**

| Cookie | Expiry | Window |
|---|---|---|
| `browsertrust` + ids | 2026-10-09 | **30 days — this is device trust** |
| `fsc` + id | 2026-10-09 | 30 days |
| `trc` + ids | 2027-10-14 | ~13 months |
| `hac` + ids | 2027-10-14 | ~13 months |
| `lam` + ids | 2027-09-09 | ~12 months |
| `auth-sid-c`, `auth-sid-c-init-...` | session | |

> **BUG FOUND.** `Session.duo_trust_expires_at()` took the **maximum** future
> expiry across all `duosecurity.com` cookies, on the stated reasoning that
> Duo's trust-cookie *name* is an unstable implementation detail. That
> reasoning was wrong: the maximum is `trc`/`hac` at ~13 months, while the
> actual device-trust window is `browsertrust` at 30 days. `ubc_auth_status`
> would have reported "Duo trust valid for 399 day(s)" when a push was in fact
> due in 30. Fixed by matching the `browsertrust` name prefix.

**`canvas.ubc.ca`**: `canvas_session`, `_csrf_token`, `log_session_id` — all
session cookies. Plus `last_known_canvas_host` on `sso.canvaslms.com`.

## Duo trust-button selector — VERIFIED 2026-09-09

Initially unconfirmed: the discovery census ran on a fixed 6-second timer,
before the push was approved, so the "Is this your device?" prompt had not
rendered and all three candidates reported zero matches. That was a flaw in the
script, not evidence about the page.

Confirmed working by a full end-to-end login via `_dev/diagnose_login.py`:

```
[  14.9s] flow reports: Push sent — approve it on your phone.
[  21.6s] flow reports: Approved. Remembering this device.
[  22.9s] SUCCESS — 12 cookies captured
```

The second message is only emitted after `_any_visible` matches one of
`DUO_TRUST_SELECTORS` and the click succeeds, so `#trust-browser-button` (or
its text fallback) resolves on the live Duo Universal Prompt. Device trust is
established; the next login inside 30 days should skip the push entirely.

## Measured timings for a cold login

From the same run, on a warm machine:

| Stage | Elapsed |
|---|---|
| local sign-in page served | 0.0s |
| (human types password) | 11.1s |
| headless Chromium launched, CWL submitted, Duo reached | 14.9s |
| (human approves push) | 21.6s |
| browser closed, session saved | 22.9s |

The browser itself accounted for 10.5s of that. Roughly 3.5s is Chromium
startup, which is unavoidable and is why the session probe short-circuit
matters: a valid stored session answers in ~100ms with no browser at all.

## Canvas API access tokens — NOT available (checked 2026-09-09)

`canvas.ubc.ca/profile/settings` shows "+ New Access Token" **disabled**, with:

> Your Canvas administrators have chosen to limit your ability to generate your
> own access token. Please reach out to your Canvas administrators to have them
> generate an access token on your behalf.

This resolves the spec's deferred open question. A token-based Canvas module is
not available to an ordinary student, so the CWL session is the only route in —
the auth module is required for Canvas, not merely convenient.

**The useful consequence:** the Canvas REST API accepts the CWL session cookie
directly. Discovery confirmed `/api/v1/users/self`, `/api/v1/users/self/profile`
and `/api/v1/courses` all return `200 application/json` with the session, and
`401 application/json` without it. So the Canvas module should be

    ensure_session() -> Session.cookies() -> httpx -> /api/v1/... -> JSON

and never scrape HTML. No browser is needed after login.

Caveat for anything beyond reads: Canvas requires the `_csrf_token` cookie
echoed as an `X-CSRF-Token` header for non-GET requests. Read-only access needs
only GETs, so this does not arise yet — and the project is read-only by design.

# Piazza discovery findings

Captured 2026-09-27 with the account owner's saved Canvas session, via
`_dev/discover_piazza.py` (browser) and a throwaway plain-HTTP replay of the
same launch. Raw capture in `_dev/fixtures/piazza/` (gitignored). No Piazza
password was used: UBC students reach Piazza only through Canvas.

## How Piazza is attached to Canvas

Piazza is an LTI 1.1 tool installed once at the account level (tool id
`201`) and appears as a course tab with id `context_external_tool_201` and
label "Piazza". Two of seven active courses had it (CPSC 340, STAT 302).
Find it through `GET /api/v1/courses/:id/tabs`, which students may call.

## The launch: works without a browser

A student may call
`GET /api/v1/courses/:id/external_tools/sessionless_launch?id=201`, which
returns `{id, name, url}`. `url` carries a one-time `verifier`, so fetching
it needs no Canvas cookies at all. From there, plain HTTP with one cookie jar
signs in:

| Step | Request | Result |
|---|---|---|
| 1 | `GET <sessionless url>` | HTML with one auto-submit form to `piazza.com/basic_lti`: the OAuth 1.0-signed LTI 1.1 fields |
| 2 | `POST piazza.com/basic_lti` with those fields | redirects to `/connect`; sets `session_id`, `lti_test`; the page embeds `lti.auth = "..."` in a script |
| 3 | `logic/api` `user.lti_login {lti_auth}` | `{auth, info}`; sets `piazza_session`. Now signed in |

`user.get_lti_info {lti_auth}` (which the page calls first) is optional: it
reports `login: false`, `networkIsEnrolled: true` and the class's
`networkId`, but signs nothing in. Posting the `/connect` page's own
`lti_auth` form to `/class` sets `piazza_session` too, but that session is
**not** authenticated (`user.status` still answers `Please authenticate`),
so `user.lti_login` is the step that matters.

The browser run takes a detour through `sso.canvaslms.com/post_message_forwarding`
(Canvas's iframe messaging helper). It is irrelevant to the plain-HTTP path.

## One launch signs in to every class

After a single launch from CPSC 340, `user.status` listed **20** networks,
including past terms and CPSC 424, whose Piazza is linked from its course
website and has no Canvas tab. So one Piazza session covers all of them; only
a course with a Piazza tab is needed to start it.

Mapping a Canvas course to its network: a Canvas-linked network's
`course_number` equals the Canvas `course_code` exactly (e.g.
`CPSC_V 340/540 101/102 2026W1`). `lti_ids` does not contain the Canvas
course id. Networks created outside Canvas use a free-form `course_number`
(`CPSC 424`).

## logic/api

`POST https://piazza.com/logic/api?method=<m>` with body
`{"method": m, "params": {...}}` and header `CSRF-Token: <session_id cookie>`.
Errors come back as HTTP 200 with `"error": "..."` set (e.g.
`"Please authenticate"`), never as a 401: check the body, not the status.

Verified: `user.status` (profile plus `networks[]`) and
`network.get_my_feed {nid, limit, offset, sort}` (`feed[]` items carry `nr`,
`subject`, `content_snipet`, `updated`, `is_new`, `pin`, `type`, `status`,
`tags`, `folders`, `no_answer_followup`). `content.get` and `network.search`
are not yet verified.

## Cookies

| Name | Lifetime | Role |
|---|---|---|
| `piazza_session` | 14 days | the login |
| `session_id` | 30 days | also the CSRF header value |
| `last_piaz_user` | 6 months | remembers the user; not needed |
| `AWSALB`, `AWSALBCORS` | 7 days | load-balancer stickiness |

So a Piazza session lasts about two weeks, and renewing it is one launch
from a still-valid Canvas session: three HTTP requests, no browser, no Duo.
