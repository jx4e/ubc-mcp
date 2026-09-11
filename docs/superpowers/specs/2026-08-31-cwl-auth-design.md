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
5. **No OS keystore.** macOS Keychain is explicitly not used, and neither is any
   other platform keystore. Credentials persist as a plaintext `0600` file — see
   *Credential storage* below for the tradeoff this accepts.
6. **Nothing sensitive reaches the model.** Passwords, cookies, and
   `storage_state` must never appear in a tool result or the conversation
   transcript.

## Credential storage

The password is stored as plaintext in `~/.ubc-mcp/credentials.json`, mode
`0600`, with parent directories mode `0700`. This is a deliberate, informed
choice and the documentation must describe it plainly rather than implying more
protection than exists.

**Why plaintext rather than encrypted.** With no OS keystore in play, a
decryption key would have to live on the same disk as the ciphertext, so
anything able to read one can read the other. That is obfuscation, not
encryption, and presenting it as encryption would mislead users about their own
risk. The only genuine alternative is a user-typed passphrase, which would be
entered as often as the password it replaces.

**What this accepts.** Any process running as the user can read the file, where
a platform keystore would gate access per application. The file is also included
in anything that backs up or synchronises the home directory. For a CWL password
— which unlocks email, transcripts, and finances — this is a real reduction in
protection compared to a keystore, made knowingly in exchange for a login flow
that never interrupts the user.

**What this buys.** Two cookies in the saved session govern how often the user is
interrupted, and they expire on different schedules:

- The **CWL identity-provider session cookie** on `authentication.ubc.ca`. While
  valid, the identity provider issues a fresh assertion silently.
- The **Duo device-trust cookie**, roughly 30 days. While valid, no push is sent.

With the password stored, all four combinations of those two expiries resolve
without human interaction except the Duo push itself. The login page then opens
only on first run, or after the stored password stops working.

**Providers.** `CredentialProvider` remains the seam, with three implementations:

- `FileCredentialProvider` (default) — reads the `0600` file; on a miss,
  delegates to the login surface and writes what it receives.
- `EnvCredentialProvider` — reads `UBC_CWL_USERNAME` / `UBC_CWL_PASSWORD`.
  Takes precedence over the file when set, for Cowork and CI.
- `PromptCredentialProvider` — never persists; asks every time. Available for
  users who want the file-free posture.

**Rotation.** A stored password that CWL rejects is assumed stale rather than
mistyped: the flow deletes the stored credentials, then re-opens the login
surface to collect a fresh password. Without this, a user who changed their CWL
password would be stuck in a rejection loop with no way out but deleting a file
they don't know about.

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
| Service session expired, identity-provider session still valid | Nothing. Silent headless re-login. |
| Identity-provider session expired, Duo trust cookie valid | Nothing. Silent re-login with the stored password, no push. |
| Duo trust cookie also expired | Page opens: "Approve the push on your phone", then "Signed in." No password field. |
| First run, or the stored password no longer works | Page opens with a masked password field, then the Duo step above. |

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
    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials

# Supplied by ensure_session; opens (or re-arms) the flow's one login page.
AskHuman = Callable[[], Awaitable[Credentials]]

class SessionStore(Protocol):
    def load(self, user_id: str, service: str) -> Session | None
    def save(self, session: Session) -> None
    def delete(self, user_id: str, service: str) -> None

class LoginSurface(Protocol):
    async def open(self, *, need_password: bool) -> LoginHandle

class LoginHandle(Protocol):
    async def await_credentials(self) -> Credentials
    def status(self, msg: str) -> None
    def reprompt(self, msg: str) -> None   # re-arm the form on the same page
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
   implementation returns the stored pair, or — on a miss — calls the `ask`
   callback the flow passed in, which opens the flow's single login page with
   `need_password=True` and awaits the form submission; the provider then
   persists the result. Providers never own a page: `ensure_session` opens at
   most one per call and every later status update lands on it.
3. **Launch headless Chromium**, seeding the context with the stored
   `storage_state` so the Duo trust cookie is presented. Navigate to
   `target.entry_url`.
4. **If already authenticated** on arrival (trust cookie carried the whole
   session), capture state and return.
5. **Fill and submit the CWL form.**
6. **Fast rejection check.** Wait up to 12s for the URL to advance to Duo or to
   the authenticated host. If it does not advance *and* the password field is
   still visible, CWL rejected the credentials. Ask the provider that served
   the password to forget it and restart the flow once from step 2. If the
   page is already open the form is re-armed there with the reason ("try
   again" for a typed password, "enter your current one" for a stale saved
   one); a second rejection raises `CredentialsRejected`. The retry happens
   at most once per call, so a genuinely wrong password cannot loop. This check is deliberately conservative: a slow
   but valid login falls through to the normal wait rather than being
   misreported.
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
| `ubc_logout(service=None, forget_password=False)` | Deletes the stored session for one service, or all of them. With `forget_password=True`, also deletes the stored credentials file. |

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
cookie expiry; session and credential file round-trips asserting `0600` on the
files and `0700` on their directories; `EnvCredentialProvider` precedence over
the file; table-driven URL classification (`is_authenticated` / `is_idp` /
`is_duo`) over URLs captured in discovery.

**Layer 2 — flow logic against a fake page.**
Scripted URL sequences driven through the real state machine:
- trust cookie still valid → straight through, no push, no trust click
- push → approval → trust button clicked → success
- wrong hand-entered password → `CredentialsRejected` within seconds
- stale stored password → credentials deleted, surface re-opened, one retry only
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
- how long the CWL identity-provider session lasts, and whether its cookie
  survives a `storage_state` round-trip. With the password stored this no longer
  drives the default, but it determines how often a browser has to launch at all,
  which is the difference between a 100ms tool call and a multi-second one.

The selectors and URL predicates used in layers 1–2 come from these fixtures.
Sanitized copies are committed to `tests/fixtures/`; raw captures stay in
`_dev/fixtures/` and are gitignored.

## Out of scope for v1

- Any Canvas data module. This spec covers authentication only.
- Workday and SSC service targets.
- Hosted or Cowork deployment.
- MCP form-mode elicitation for non-sensitive fields.
- Packaging the server for non-technical installation.

## Open question deferred to the Canvas module — RESOLVED 2026-09-09

This section asked whether Canvas personal access tokens would make a
session-based Canvas module unnecessary.

**They would, but UBC has disabled them.** `canvas.ubc.ca/profile/settings`
shows "+ New Access Token" greyed out: "Your Canvas administrators have chosen
to limit your ability to generate your own access token." So an ordinary
student cannot mint one, and the CWL session is the only route in. This module
is required for Canvas rather than merely useful.

The consolation is a good one: the Canvas REST API accepts the CWL session
cookie directly (verified — `200 application/json` authenticated, `401` not),
so the Canvas module can use JSON endpoints via `Session.cookies()` and httpx
without launching a browser or parsing HTML. See `_dev/FINDINGS.md`.
