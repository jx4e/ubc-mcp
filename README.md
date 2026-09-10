# ubc-mcp

Unofficial MCP servers for UBC services. Not affiliated with or endorsed by
the University of British Columbia.

## What works today

CWL single sign-on with Duo, exposed as three MCP tools:

| Tool | What it does |
|---|---|
| `ubc_login(service="canvas")` | Ensures a valid session. Does nothing if one already exists. |
| `ubc_auth_status()` | Which services have a saved session, and the Duo trust window. |
| `ubc_logout(service=None, forget_password=False)` | Deletes saved sessions, optionally the stored password. |

Canvas is the only service wired up so far. Adding Workday or SSC means
adding a `ServiceTarget` record, not new authentication code.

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

## Known limitations

These are not edge cases — read them before you trust this with your CWL
password.

**Your CWL password is stored in plaintext.** It lives at
`~/.ubc-mcp/credentials.json`, mode `0600`. This is deliberate: without an
OS keystore, an encryption key would have to sit on the same disk as the
ciphertext, so calling it "encrypted" would misrepresent the protection it
actually gives you. In practice this means any other process running as your
user account can open and read that file, and it rides along unencrypted in
whatever backs up or syncs your home directory (Time Machine, Dropbox, an
rsync job, and so on). See "Where your data lives" below for how to avoid
having it on disk at all.

**The sign-in link isn't always kept out of the model's view.** Normally the
sign-in page is delivered by MCP's URL-mode elicitation: your MCP client
opens the link itself, out of band, so the token-bearing URL never enters
the conversation the model sees. If your client doesn't support URL-mode
elicitation, the server falls back to printing that same link as a plain
message the model does see. The link is still bounded — it only serves
`127.0.0.1`, it works once, and it expires after five minutes — but the
fallback path is not equivalent to the main one, and you should assume the
model has seen the link when your client needs the fallback.

**Canvas's own URL and selector values are unverified placeholders.** The
`ServiceTarget` entry point, its authenticated host, and its session-probe
URL (in `src/ubc_mcp/auth/targets.py`), plus every CWL/Duo form selector (in
`src/ubc_mcp/auth/cwl.py`), were written from best guesses about UBC's login
flow — nobody has yet run a real CWL sign-in and checked them against what
the pages actually send back. They may well be wrong. The first real login
attempt may fail and require correcting these constants against what you
actually observe. See "Before your first real run" below.

## Before your first real run

The plan for this project calls for a one-time discovery step,
`_dev/discover_canvas.py`, that walks a real Canvas CWL login headed (so you
can watch it), captures the actual page HTML/selectors/cookies along the
way, and writes up `_dev/FINDINGS.md` with what it found. **That script has
not been written yet** — it requires a real CWL sign-in and a Duo push
approval, which is not something this repository's automation can do on
your behalf. `_dev/FINDINGS.md` does not exist either.

Until someone runs that discovery step, the placeholder values described
above are unverified. If your first `ubc_login` call fails partway through
CWL or Duo, that is the most likely reason — see the "Canvas's own URL and
selector values" limitation above, and check Task 2 of
`docs/superpowers/plans/2026-08-31-cwl-auth-module.md` for exactly what the
discovery script is meant to capture and how to write it.

## Install

```bash
git clone <this repo> && cd ubc-mcp
uv sync
uv run playwright install chromium
```

Register with Claude Code:

```bash
claude mcp add ubc -- uv --directory /absolute/path/to/ubc-mcp run ubc-mcp
```

## Signing in

Call `ubc_login`. What happens depends on what is still valid:

- **Valid session** — nothing. The tool returns immediately.
- **Expired session, CWL still valid** — a silent headless re-login.
- **CWL expired, Duo trust valid** — silent re-login with the stored password.
- **Duo trust expired** — a page opens saying to approve the push on your phone.
- **First run** — that page also asks for your CWL password.

The page is served on `127.0.0.1` on your own machine, at a single-use link
that expires in five minutes. Your password is POSTed to that local page and
never passes through the assistant, the model, or the conversation. (The
*link itself* usually stays out of the conversation too, but not always —
see "The sign-in link isn't always kept out of the model's view" above.)

## Where your data lives

| Path | Contents | Mode |
|---|---|---|
| `~/.ubc-mcp/credentials.json` | CWL username and password, **plaintext** | `0600` |
| `~/.ubc-mcp/sessions/<user>/<service>.json` | Session cookies and the Duo trust cookie | `0600` |

**The password is stored in plaintext.** This is deliberate. Without an OS
keystore, a decryption key would have to sit on the same disk as the
ciphertext, so calling it encrypted would misrepresent the protection. What
this means for you: any program running as your user account can read the
file, and it is included in anything that backs up or syncs your home
directory.

If you would rather not have it on disk at all, set
`UBC_CWL_USERNAME` / `UBC_CWL_PASSWORD` in your MCP config (these take
precedence over the file), or run `ubc_logout(forget_password=True)` after
each session to delete it.

## Development

```bash
uv sync --extra dev                              # installs pytest for the commands below
uv run pytest                                    # unit tests, no network
UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s   # real CWL + Duo
```

The live test in `tests/test_live.py` is skipped unless `UBC_LIVE_TESTS=1`
is set, so it never runs in CI and never runs by accident. It performs a
real CWL login against UBC and needs a Duo push approved on your own phone —
it is not something to run unattended, and as of this writing it has never
been run at all (see "Before your first real run" above for why).

The `-s` flag above is not optional. The test drives the auth package
directly, with no MCP client in the loop, so nothing prints the sign-in URL
for you unless the test does it itself — without `-s`, pytest captures that
print and a run that needs a password or a fresh Duo push just hangs with
no visible way to proceed. There are two ways to run it:

- **Nothing pre-set** — a URL is printed to the terminal; open it, enter
  your CWL password, and approve the Duo push when it arrives.
- **`UBC_CWL_USERNAME` / `UBC_CWL_PASSWORD` pre-set** — no page or URL is
  needed; the Duo push still arrives on your phone and still needs approval.

Design: `docs/superpowers/specs/2026-08-31-cwl-auth-design.md`
Discovery notes: `_dev/FINDINGS.md` (not yet written — see "Before your first real run")

## Scope

Read-only authentication. This project never registers for courses, never
drops them, and never submits a form on your behalf.
