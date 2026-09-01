# UBC CWL Authentication Module — Design

**Date:** 2026-08-31
**Status:** Approved for planning
**Scope:** `ubc_mcp.auth` — the CWL + Duo login foundation for `ubc-mcp`

## Purpose

`ubc-mcp` is a set of unofficial MCP servers for UBC services. Nearly every UBC
service (Canvas, Workday, SSC) sits behind the same single sign-on: the CWL
identity provider at `authentication.ubc.ca`, followed by Duo two-factor.

This module is that shared foundation. It turns "I want data from a UBC service"
into "here is an authenticated session for that service", and it is the only
component in the project that touches a password.

The first consumer is Canvas. Workday and SSC follow, and adding them must
require a new service record — not new authentication code.

## Constraints

These were settled during design and are not open questions:

1. **Python.** The work is 80% browser automation and HTML parsing. Python 3.12+,
   `uv` for dependency management, FastMCP, Playwright, BeautifulSoup.
2. **No global singletons.** Every entry point takes a `user_id` and resolves
   sessions and credentials through injected stores. The code never assumes one
   user, even though v1 deploys as a per-user local install.
3. **Local stdio, per-user install.** Each student runs their own copy. No
   password ever leaves the machine it was typed on. A hosted deployment is a
   later concern and must not require rewriting the core.
4. **No terminal, no headed browser.** The user must never be asked to run a
   command or watch an automation window drive itself. Playwright runs headless.
5. **No credential storage.** The password is never written to disk, and macOS
   Keychain is explicitly not used. Only session material persists.
6. **Nothing sensitive reaches the model.** Passwords, cookies, and
   `storage_state` must never appear in a tool result or the conversation
   transcript.

## Why the password is never stored

Two independent cookies in the saved session decide how much the user is asked
for, and they expire on different schedules:

- The **CWL identity-provider session cookie** on `authentication.ubc.ca`. While
  it is valid, no password is needed — the identity provider issues a fresh
  assertion silently.
- The **Duo device-trust cookie**, which lasts roughly 30 days. While it is
  valid, no push is sent.

So the password is only required once the identity-provider session lapses,
which is also the moment a page has to open anyway. Storing the password would
save the user a single form submission on that occasion.

**This depends on a lifetime that is currently unmeasured.** UBC's
identity-provider session may last hours or weeks, and Shibboleth deployments
commonly issue a browser-session cookie with an absolute server-side timeout on
top. Discovery must measure it (see Step zero). If it turns out to be short — on
the order of a day — the default of never persisting becomes materially more
annoying than this design assumes, and `EnvCredentialProvider` moves from a
documented convenience to the path most users will actually want. That is a
documentation and default-recommendation change, not an architectural one.

An encrypted credentials file was considered and rejected: without an OS
keystore the decryption key would have to sit next to the ciphertext, which is
obfuscation rather than encryption.

So the password is read from the login page, held in memory for the duration of
one login, used, and dropped. The `CredentialProvider` protocol remains as a
seam, with two implementations:

- `PromptCredentialProvider` (default) — never persists; asks the human.
- `EnvCredentialProvider` (opt-in) — reads `UBC_CWL_USERNAME` /
  `UBC_CWL_PASSWORD`. Documented as a convenience with a plaintext-config
  tradeoff, not the recommended path.

## How the password is collected

The MCP specification forbids the obvious approach:

> Servers **MUST NOT** use form mode elicitation to request sensitive
> information such as passwords, API keys, access tokens, or payment
> credentials.
> Servers **MUST** use URL mode for interactions involving such sensitive
> information.

The rationale is that form-mode content may be copied into the LLM's context by
the client. A CWL password in a transcript is precisely the outcome this design
exists to prevent.

MCP `2025-11-25` introduced **URL-mode elicitation** for exactly this case. The
server sends `{"mode": "url", "url": ..., "message": ...}`; the client displays
the URL, obtains user consent, and opens it out of band in a way the client and
model explicitly cannot inspect. Claude Code CLI 2.1.74+ implements it; Claude
Desktop does not.

So the module serves a small local page and points the user at it via URL-mode
elicitation. If the client does not support URL mode, the tool result carries
the link as plain text instead. Degraded, not broken.

### The login page is the only human-facing surface

One page does all human interaction, and it opens only when the human must act:

| Situation | What the user sees |
|---|---|
| Service session still valid | Nothing. No page opens, no browser launches. |
| Service session expired, CWL identity-provider session still valid | Nothing. Silent headless re-login, no password, no push. |
| Identity-provider session expired, Duo trust cookie valid | Page opens with a masked password field. No push. |
| Both expired | Password field, then "Approve the push on your phone", then "Signed in." |

The page live-updates through the flow, so it doubles as the progress display
for the blocking tool call. There is exactly one thing a non-technical user ever
encounters, it looks like a normal sign-in, and it appears only when needed.

### Local page security

- Binds `127.0.0.1` on an ephemeral port.
- Reachable only at `/login/<token>` where the token is 32 bytes of
  `secrets.token_urlsafe`, single-use, and expires after 5 minutes.
- The token requirement is how this design satisfies the spec's requirement that
  a server verify the identity of whoever opens an elicitation URL, in a context
  where there is no MCP authorization server to consult.
- The password is POSTed to the local server, never placed in the URL.
- The server shuts down as soon as the login resolves or the token expires.
- No request logging of form bodies.

## Architecture

```
ubc-mcp/
  pyproject.toml                  # uv, Python 3.12+
  src/ubc_mcp/
    auth/
      targets.py    # ServiceTarget records: Canvas now, Workday/SSC later
      cwl.py        # the CWL + Duo state machine
      session.py    # Session: storage_state, cookie jar, trust expiry
      stores.py     # CredentialProvider / SessionStore protocols + impls
      login_ui.py   # the 127.0.0.1 page and its LoginSurface implementation
      elicit.py     # URL-mode elicitation, with plain-text fallback
      errors.py
    server.py       # FastMCP: ubc_login / ubc_auth_status / ubc_logout
  tests/
  _dev/             # discovery scripts and captured fixtures (gitignored)
```

`ubc_mcp.auth` is a library. Service modules import it; they do not reimplement
authentication. The MCP tool layer on top is thin.

### The generic / service-specific split

Driving the CWL identity provider and Duo is identical for every UBC service.
What differs per service is a small record:

```python
@dataclass(frozen=True)
class ServiceTarget:
    name: str                    # "canvas"
    entry_url: str               # "https://canvas.ubc.ca/"
    authenticated_host: str      # "canvas.ubc.ca"
    session_probe: str           # cheap authenticated-only URL
```

`is_authenticated(url)` is derived from the target: the URL is on
`authenticated_host` and is neither the identity provider nor Duo. Adding
Workday or SSC later is a new record, not new code.

### Public interface

```python
class CredentialProvider(Protocol):
    async def provide(self, user_id: str, reason: str) -> Credentials

class SessionStore(Protocol):
    def load(self, user_id: str, service: str) -> Session | None
    def save(self, session: Session) -> None
    def delete(self, user_id: str, service: str) -> None

class LoginSurface(Protocol):
    async def open(self, *, need_password: bool) -> LoginHandle

class LoginHandle(Protocol):
    async def await_credentials(self) -> Credentials
    def status(self, msg: str) -> None
    def done(self, ok: bool, msg: str) -> None

async def ensure_session(
    user_id: str,
    target: ServiceTarget,
    *,
    sessions: SessionStore,
    credentials: CredentialProvider,
    surface: LoginSurface,
) -> Session
```

`LoginSurface` is the seam that matters for a future hosted deployment: it is the
only abstraction that knows the login page is local. A hosted implementation
replaces it without `cwl.py` changing.

### Session

```python
@dataclass(frozen=True)
class Session:
    user_id: str
    service: str
    storage_state: dict          # Playwright storage_state
    created_at: datetime

    def cookies(self) -> httpx.Cookies
    def duo_trust_expires_at(self) -> datetime | None
```

`cookies()` is what makes fast access possible: service modules hit JSON
endpoints directly with `httpx` and never launch a browser. `storage_state` is
there for the cases that genuinely need a driven browser.

`FileSessionStore` writes `~/.ubc-mcp/sessions/<user_id>/<service>.json` with
mode `0600`, creating parent directories with mode `0700`.

## The login flow

`ensure_session` runs this sequence:

1. **Load stored session.** If present, validate it by requesting
   `target.session_probe` with the cookie jar via `httpx`, following no
   redirects. The session counts as valid only on a 2xx; a redirect toward the
   identity provider counts as expired, since services typically bounce
   unauthenticated requests to CWL rather than returning 401. Valid → return.
   This is the common path and costs roughly 100ms with no browser.
2. **Obtain credentials** from the `CredentialProvider`. The default
   implementation opens the login surface with `need_password=True` and awaits
   the form submission.
3. **Launch headless Chromium**, seeding the context with the stored
   `storage_state` so the Duo trust cookie is presented. Navigate to
   `target.entry_url`.
4. **If already authenticated** on arrival (trust cookie carried the whole
   session), capture state and return.
5. **Fill and submit the CWL form.**
6. **Fast rejection check.** Wait up to 12s for the URL to advance to Duo or to
   the authenticated host. If it does not advance *and* the password field is
   still visible, CWL rejected the credentials — raise `CredentialsRejected`
   immediately. This is deliberately conservative: a slow but valid login falls
   through to the normal wait rather than being misreported.
7. **Duo.** Wait for either the authenticated host or `duosecurity.com`.
   - Reached the service directly → the trust cookie was still good, no push was
     sent. Continue.
   - On Duo → a push has been sent. Report "Push sent — approve on your phone"
     to the login surface, which displays it. Poll for up to 180s for either the
     authenticated host or the trust prompt.
   - When the trust prompt appears (`#trust-browser-button`, or a button reading
     "Yes, this is my device"), click it. This renews the ~30-day trust window
     and is what keeps subsequent logins silent.
   - Timeout → `DuoNotApproved`.
8. **Capture `storage_state`, save the session, report success** to the surface,
   return.

Duo's on-screen verification-code variant is not part of UBC's configuration —
UBC Duo is push-approve only. The flow detects the code variant and raises a
clear error rather than hanging, but does not attempt to handle it.

## Error handling

```
UbcAuthError
├── CredentialsRejected    # CWL refused the username/password
├── DuoNotApproved         # push ignored, denied, or timed out
├── LoginCancelled         # user declined elicitation or closed the page
├── SessionExpired         # stored session failed its probe and cannot refresh
└── ServiceUnreachable     # network failure, or the service is down
```

Each maps to one specific, actionable sentence for the user. The failure mode
being designed against is a generic three-minute timeout that leaves the user
unable to tell whether the password was wrong or the push was ignored.

## MCP tools (v1)

| Tool | Behaviour |
|---|---|
| `ubc_login(service="canvas")` | Ensures a valid session, opening the login surface only if human action is required. Returns a status sentence. |
| `ubc_auth_status()` | Per service: valid / expired / never logged in, plus remaining Duo trust window. |
| `ubc_logout(service=None)` | Deletes the stored session for one service, or all of them. |

All three return human-readable strings. **None of them ever returns cookies or
`storage_state`.**

## Implementation notes

- Use `playwright.async_api`, not the sync API. The sync API cannot run inside
  FastMCP's event loop.
- `cwl.py` depends on a narrow `Page`-shaped protocol (`goto`, `url`, `fill`,
  `click`, `wait_for_url`, `locator`) rather than on Playwright directly, so the
  state machine is testable without a browser.
- Chromium launches with `--disable-blink-features=AutomationControlled`.

## Testing

Test-driven, in four layers. The layering exists so that all real logic is
testable with no browser and no network.

**Layer 1 — pure units.**
`storage_state` → `httpx.Cookies` conversion; Duo trust expiry derived from
cookie expiry; session file round-trip asserting `0600`; table-driven URL
classification (`is_authenticated` / `is_idp` / `is_duo`) over URLs captured in
discovery.

**Layer 2 — flow logic against a fake page.**
Scripted URL sequences driven through the real state machine:
- trust cookie still valid → straight through, no push, no trust click
- push → approval → trust button clicked → success
- wrong password → `CredentialsRejected` within seconds
- push never approved → `DuoNotApproved` after the timeout
- Duo code variant detected → clear error, no hang

**Layer 3 — login page server.**
A real ephemeral instance exercised with `httpx`: token is single-use, token
expires, a wrong token 404s, the password never appears in logs, the server
shuts down after resolution.

**Layer 4 — live.**
`@pytest.mark.live`, opt-in behind `UBC_LIVE_TESTS=1`, against real CWL and Duo.
Never runs in CI.

### Step zero: discovery

Before writing layers 1–2, a discovery script walks the Canvas login once and
dumps the URL sequence and page HTML at each stage into `_dev/fixtures/`.

This is necessary because the following are currently unknown and must not be
guessed:

- whether `canvas.ubc.ca` redirects straight to the identity provider or lands
  on an interstitial "Login with CWL" page first;
- the exact form field selectors on the CWL page;
- the post-authentication success marker;
- a cheap authenticated-only endpoint suitable for `session_probe`, and what an
  unauthenticated request to it actually returns;
- **how long the CWL identity-provider session lasts**, and whether its cookie
  survives a `storage_state` round-trip. This is the number that decides how
  often a user is asked for a password, so it drives which credential provider
  the documentation recommends.

The selectors and URL predicates used in layers 1–2 come from these fixtures.
Sanitized copies are committed to `tests/fixtures/`; raw captures stay in
`_dev/fixtures/` and are gitignored.

## Out of scope for v1

- Any Canvas data module. This spec covers authentication only.
- Workday and SSC service targets.
- Hosted or Cowork deployment.
- MCP form-mode elicitation for non-sensitive fields.
- Packaging the server for non-technical installation.

## Open question deferred to the Canvas module

Canvas has a first-class REST API with personal access tokens generated from
`/profile/settings`. If UBC has not disabled token generation, a Canvas module
built on a token is materially better than a cookie session: stable JSON, no
browser, no expiry.

This does not change the present design — the CWL module is still required for
Workday, SSC, and anything the Canvas API does not expose. But the Canvas module
should evaluate tokens before committing to session-based access.
