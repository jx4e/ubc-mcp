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

Canvas is the only CWL service wired up so far; Piazza signs in through it
(see "Piazza" below). Adding Workday or SSC means adding a `ServiceTarget`
record, not new authentication code.

## Canvas

| Tool | What it does |
|---|---|
| `ubc_canvas_courses(active_only=True)` | Your Canvas courses |
| `ubc_canvas_assignments(course_id)` | A course's assignments, with submission state |
| `ubc_canvas_grades(course_id=None)` | Coursework scores — **not official grades** |
| `ubc_canvas_announcements(course_id=None, since_days=14)` | Recent announcements |
| `ubc_canvas_modules(course_id)` | Modules and their items |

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
`uv run python _dev/capture_canvas.py` to capture sanitized real responses
into `_dev/fixtures/canvas/` (gitignored), then correct `shape.py` and the
fixtures in `tests/canvas/` wherever they disagree. The live test in
`tests/canvas/test_live_canvas.py` checks the same thing against Canvas
directly — see "Development" below.

## Course websites

Some courses keep their coursework off Canvas, on the instructor's own
website. For those, Canvas says nothing is due — which reads as "nothing is
due". These tools read the sites directly. They are public pages, so no
sign-in is involved.

| Tool | What it does |
|---|---|
| `ubc_whats_due(days=14)` | Everything due soon: unsubmitted Canvas work **and** course-site deadlines and exams, one list sorted by date |
| `ubc_course_schedule(course, kind=None, term=None)` | A course site's whole term: lectures with slides and readings, assignment releases and deadlines, exams, notes |

Sites read today: CPSC 340, CPSC 424, STAT 302. Each has its own parser in
`src/ubc_mcp/sites/`, written against the page as captured on 2026-09-13
(`tests/sites/fixtures/`). Three sites, three layouts, one output shape — so
adding a course is one parser module and one registry entry.

**Site rows give a date, not a time, and cannot know whether you submitted.**
`ubc_whats_due` marks each row with its `source` and returns an `unavailable`
list naming any site it could not read. Check that list before concluding a
course has nothing due.

**Parsers rot.** When an instructor restructures a page, that course's parser
raises rather than returning an empty list, and `ubc_whats_due` reports it
under `unavailable`. `UBC_LIVE_TESTS=1 uv run pytest tests/sites/test_live_sites.py`
checks all three against the real pages; it needs the network and nothing else.

## Piazza

| Tool | What it does |
|---|---|
| `ubc_piazza_classes(current_only=True)` | Your Piazza classes, this term's by default |
| `ubc_piazza_feed(course, unread_only=False, since_days=7, limit=30)` | Recent posts, pinned first, then newest |
| `ubc_piazza_post(course, number)` | One post with its instructor and student answers and follow-ups |
| `ubc_piazza_search(course, query)` | Search a course's posts |

`course` takes "CPSC 340", "cpsc340" or a Canvas course code. Every tool
takes `full=True` for Piazza's untrimmed JSON.

**No Piazza password.** UBC students reach Piazza through a link in Canvas,
and these tools do the same: they ask Canvas for that link's launch and
replay it in plain HTTP (no browser, no Duo). One launch signs in to every
Piazza class you belong to, including ones not linked from Canvas, and lasts
about two weeks, after which the next Piazza tool relaunches by itself. It
needs at least one current Canvas course with a Piazza tab.

**Reading a post marks it read.** `ubc_piazza_post` fetches the post the
way Piazza's own page does, so Piazza records it as read. Nothing else is
written: the client refuses every Piazza API method outside a fixed
read-only list.

**Shaped output leaves out names.** Posts can be anonymous to classmates, so
trimmed results carry no author names or ids. `full=True` returns Piazza's
raw objects, which do include them.

**Piazza's API is internal and undocumented.** The launch and the calls were
checked against the real service on 2026-09-27 (`_dev/FINDINGS.md`);
`UBC_LIVE_TESTS=1 uv run pytest tests/piazza/test_live_piazza.py -v -s`
re-checks them, and `_dev/discover_piazza.py` walks the launch in a browser
if it breaks.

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

**The login flow is tied to UBC's current pages.** The CWL and Duo form
selectors (in `src/ubc_mcp/auth/cwl.py`) and Canvas's entry, host and
session-probe URLs (in `src/ubc_mcp/auth/targets.py`) were checked against a
real CWL sign-in on 2026-09-09 — `_dev/FINDINGS.md` records what the pages
actually send, including a Duo trust-window bug that check caught. They are
still constants. If UBC changes its login page or Duo changes its prompt,
`ubc_login` will fail partway through until they are corrected.
`_dev/discover_canvas.py` re-captures the pages (headed, so you can watch)
and `_dev/diagnose_login.py` runs the flow end to end with timings; both need
a real sign-in and a Duo approval from you.

## Install

```bash
git clone <this repo> && cd ubc-mcp
./install.sh
```

The script needs [uv](https://docs.astral.sh/uv/). It runs `uv sync` and
`uv run playwright install chromium`, then asks two questions: whether to
sign in now (the `ubc-mcp-login` step below), and whether to register the
server with Claude Code for all your projects. It is safe to re-run, and it
leaves an existing `ubc` registration alone.

To do the same by hand:

```bash
uv sync
uv run playwright install chromium
```

Optionally, save your CWL credentials now from the terminal, so no agent
has to start the first sign-in:

```bash
uv run ubc-mcp-login               # asks for username and password, signs in once, saves both
uv run ubc-mcp-login --no-verify   # saves them without signing in (no Duo push)
```

By default this does one real sign-in, so you approve a Duo push here (the
terminal prints the code to enter in Duo Mobile) and a
mistyped password is caught right away. It saves the session along with the
password, including Duo's trust cookie, so the server's later sign-ins stay
silent until that trust expires. The password is stored in the same
plaintext file the server uses (see "Where your data lives"). If CWL
rejects the password three times, nothing is saved. Run it again any time
your CWL password changes.

Register with Claude Code:

```bash
claude mcp add -s user ubc -- uv --directory /absolute/path/to/ubc-mcp run ubc-mcp
```

Leave out `-s user` to make it available only when Claude Code runs in this
directory.

## Signing in

Call `ubc_login`. What happens depends on what is still valid:

- **Valid session** — nothing. The tool returns immediately.
- **Expired session, CWL still valid** — a silent headless re-login.
- **CWL expired, Duo trust valid** — silent re-login with the stored password.
- **Duo trust expired** — a page opens saying to approve the push on your phone,
  and shows the verification code Duo asks you to type into Duo Mobile.
- **First run** — that page also asks for your CWL password.

The page stays with you for the whole sign-in. After you submit your
password it shows a spinner while the headless browser signs in and checks
whether Duo is needed; if a push goes out it tells you to check your phone
and shows the code from Duo's screen to enter in Duo Mobile;
and it ends with a tick once you are signed in. A rejected password brings
the form back on the same page with the reason, so there is never a second
link to find.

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
| `~/.ubc-mcp/sessions/<user>/piazza.json` | Piazza session cookies, from the Canvas launch | `0600` |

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
UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s                 # real CWL + Duo
UBC_LIVE_TESTS=1 uv run pytest tests/canvas/test_live_canvas.py -v -s   # real Canvas API
UBC_LIVE_TESTS=1 uv run pytest tests/sites/test_live_sites.py -v        # real course sites, no sign-in
UBC_LIVE_TESTS=1 uv run pytest tests/piazza/test_live_piazza.py -v -s   # real Piazza, via your saved Canvas session
```

The live tests in `tests/test_live.py` and `tests/canvas/test_live_canvas.py`
are skipped unless `UBC_LIVE_TESTS=1` is set, so they never run in CI and
never run by accident. They perform a real CWL login against UBC and need a
Duo push approved on your own phone, so they are not something to run
unattended. The login flow itself was verified end to end on 2026-09-09
(`_dev/FINDINGS.md` has the timings). The Canvas live test is the only check
that Canvas's real response shapes match what `shape.py` assumes — the unit
fixtures cannot catch that (see "Fixture caveat" above).

The `-s` flag above is not optional. The tests drive the auth package
directly, with no MCP client in the loop, so nothing prints the sign-in URL
for you unless the test does it itself — without `-s`, pytest captures that
print and a run that needs a password or a fresh Duo push just hangs with
no visible way to proceed. There are two ways to run them:

- **Nothing pre-set** — a URL is printed to the terminal; open it, enter
  your CWL password, and approve the Duo push when it arrives.
- **`UBC_CWL_USERNAME` / `UBC_CWL_PASSWORD` pre-set** — no page or URL is
  needed; the Duo push still arrives on your phone and still needs approval.

Auth design: `docs/superpowers/specs/2026-08-31-cwl-auth-design.md`
Canvas design: `docs/superpowers/specs/2026-09-09-canvas-module-design.md`
Course sites design: `docs/superpowers/specs/2026-09-13-course-sites-design.md`
Piazza design: `docs/superpowers/specs/2026-09-27-piazza-design.md`
Discovery notes: `_dev/FINDINGS.md`

## Scope

Read-only authentication. This project never registers for courses, never
drops them, and never submits a form on your behalf.
