<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/wordmark-white.svg">
  <img src="docs/brand/wordmark-black.svg" alt="ubc-mcp" width="300">
</picture>

**Your UBC life, inside Claude.** Canvas, Piazza, and course websites behind CWL single sign-on — exposed as MCP tools.

![Python](https://img.shields.io/badge/python-3.12%2B-0B0B0B?style=flat-square&logo=python&logoColor=white&labelColor=202020)
![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-0B0B0B?style=flat-square&labelColor=202020)
![Platform](https://img.shields.io/badge/platform-macOS-0B0B0B?style=flat-square&logo=apple&logoColor=white&labelColor=202020)
![Scope](https://img.shields.io/badge/scope-read--only-35C46A?style=flat-square&labelColor=202020)

<sub>Unofficial. Not affiliated with or endorsed by the University of British Columbia.</sub>

</div>

---

## Contents

- [What works today](#what-works-today) · [Canvas](#canvas) · [Course websites](#course-websites) · [Piazza](#piazza)
- [Install](#install) · [Signing in](#signing-in)
- [Where your data lives](#where-your-data-lives) · [Known limitations](#known-limitations)
- [Development](#development) · [Scope](#scope)

---

## What works today

CWL single sign-on with Duo, exposed as four MCP tools:

| Tool | What it does |
|---|---|
| `ubc_status()` | Opens a status page on your computer: where ubc-mcp is installed, whether you are signed in, and a **Sign in with CWL** button. |
| `ubc_login(service="canvas")` | Checks the sign-in. If it is not working, opens the status page so you can sign in. |
| `ubc_auth_status()` | Which services have a saved session, and the Duo trust window. |
| `ubc_logout(service=None, forget_device=False)` | Deletes saved sessions. With `forget_device=True` it also forgets this device, so Duo asks again. |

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

Every tool needs you to be signed in (see "Signing in" below), and takes `full=True` to
return Canvas's untrimmed JSON instead of the summarised fields.

> [!WARNING]
> **Grades are coursework only.** `ubc_canvas_grades` reports what an instructor
> has marked in Canvas so far. It is not your official standing — that lives in
> Workday — and it can omit entire assessments that have not been graded yet.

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

> [!IMPORTANT]
> **Some course sites answer only from the UBC network.** CPSC 340 and CPSC 424
> live on `www.students.cs.ubc.ca`, which is reachable only from on campus or
> over UBC's VPN. Off campus the fetch fails and the course lands under
> `unavailable` — which is *not* the same as "nothing due". Connect to the VPN
> first. UBC documents [OpenConnect](https://it.ubc.ca/services/email-voice-internet/myvpn/myvpn-setup-gnulinux),
> a lightweight open-source CLI client (`brew install openconnect`, then
> `sudo openconnect myvpn.ubc.ca`), or you can use the official Cisco Secure
> Client. STAT 302's site is public and needs no VPN.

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

> [!NOTE]
> **Reading a post marks it read.** `ubc_piazza_post` fetches the post the
> way Piazza's own page does, so Piazza records it as read. Nothing else is
> written: the client refuses every Piazza API method outside a fixed
> read-only list.

**Shaped output leaves out names.** Posts can be anonymous to classmates, so
trimmed results carry no author names or ids. `full=True` returns Piazza's
raw objects, which do include them.

**Piazza's API is internal and undocumented.** The launch and the calls were
checked against the real service on 2026-09-27 (`_dev/FINDINGS.md`);
`UBC_LIVE_TESTS=1 uv run pytest tests/piazza/test_live_piazza.py -v -s`
re-checks them, and `_dev/discover_piazza.py` walks the launch in a browser
if it breaks.

## Known limitations

> [!WARNING]
> **Local only, and it needs a display.** Signing in opens a real browser
> window on your computer, and the status page is served on `127.0.0.1`. It
> will not work on a remote machine, in a container or over SSH without a
> screen.

**The sign-in is tied to UBC's current pages.** Canvas's entry, host and
session-probe URLs (in `src/ubc_mcp/auth/targets.py`) were checked against a
real CWL sign-in on 2026-09-09 — `_dev/FINDINGS.md` records what the pages
actually send, including a Duo trust-window bug that check caught. They are
still constants. If UBC changes its login flow, signing in or the session
check can fail until they are corrected. `_dev/discover_canvas.py`
re-captures the pages (headed, so you can watch); it needs a real sign-in
and a Duo approval from you.

## Install

### Claude Code (recommended)

Type this in Claude Code, then restart it:

```
/plugin install ubc-mcp --marketplace jx4e/ubc-mcp
```

That is all. On older Claude Code (before 2.1.275), use two commands instead:

```
/plugin marketplace add jx4e/ubc-mcp
/plugin install ubc-mcp@ubc-mcp
```

Nothing else needs installing first. The plugin starts the server through
`bin/ubc-mcp-plugin`, which on first start:

- uses [uv](https://docs.astral.sh/uv/) if you have it, or installs it once
  into `~/.ubc-mcp/uv` (nothing added to your `PATH`, no shell profile edited);
- has uv fetch Python 3.13 and the locked dependencies. This takes a few
  seconds; later starts take under one.

The first sign-in needs a browser window. ubc-mcp uses Playwright's Chromium
if it is there, else the Google Chrome or Microsoft Edge you already have.
With none of them, it downloads Playwright's Chromium (about 550 MB on disk,
a minute or so) and the status page says so while it does.

Tested on macOS. Windows needs Git Bash, which Claude Code uses anyway, but
has not been tried.

### From a clone

For working on ubc-mcp itself:

```bash
git clone https://github.com/jx4e/ubc-mcp && cd ubc-mcp
./install.sh
```

The script needs [uv](https://docs.astral.sh/uv/). It runs `uv sync` and
`uv run playwright install chromium`, then asks whether to register the
server with Claude Code for all your projects. It is safe to re-run, and it
leaves an existing `ubc` registration alone.

To do the same by hand:

```bash
uv sync
uv run playwright install chromium
```

Register with Claude Code:

```bash
claude mcp add -s user ubc -- uv --directory /absolute/path/to/ubc-mcp run ubc-mcp
```

Leave out `-s user` to make it available only when Claude Code runs in this
directory.

## Signing in

1. Ask Claude "show my UBC status". A page opens on your computer showing
   what is installed and whether you are signed in.
2. Click **Sign in with CWL**.
3. A small window opens in the middle of your screen on UBC's own sign-in
   page, with the cursor already in the username box. Sign in there as you
   normally would, including the Duo prompt. The address bar stays visible,
   so you can check you are on `authentication.ubc.ca`. Your password goes
   only to UBC's page: ubc-mcp never sees it, never stores it, and it never
   reaches Claude.
4. The window closes by itself and the page shows you are signed in.

<p align="center">
  <img src="docs/brand/status-page.png" alt="The ubc-mcp status page after signing in: Canvas working, Piazza ready, Duo will ask next time, installed in Claude Code as a plugin" width="520">
</p>

The sign-in can't happen inside the status page itself: UBC's login and Duo
refuse to load in a frame, and ubc-mcp needs its own browser window to keep
the session it signs in to.

When your sign-in runs out, Claude tells you and opens the status page again;
click **Sign in with CWL** once more. Expect to approve a Duo push each time:
UBC's Duo does not currently offer to remember your device. If it ever does,
the status page shows how many days it has left.

## Where your data lives

Everything is under `~/.ubc-mcp/`, and nothing leaves your computer.

| Path | Contents | Mode |
|---|---|---|
| `sessions/<user>/<service>.json` | Session cookies and the Duo trust cookie (Canvas) | `0600` |
| `sessions/<user>/piazza.json` | Piazza session cookies, from the Canvas launch | `0600` |
| `browser-profile/` | The sign-in window's browser profile, which is how Duo recognises this device | `0700` |
| `device.json` | When Duo's trust for this device expires | `0600` |
| `sign-in.lock` | Present only while a sign-in window is open | `0600` |
| `uv/` | uv itself, only if the plugin had to install it | |

Programs, as opposed to your data, live in the usual shared places: uv keeps
Python and the dependencies in its cache, and Playwright keeps a downloaded
Chromium in its own (`~/Library/Caches/ms-playwright` on macOS).

No password is stored anywhere. Earlier versions kept one in
`credentials.json`; that file is deleted automatically the first time the
server starts.

Anyone who can read a session file can act as you on that service until it
expires, so treat `~/.ubc-mcp/` like a set of logins. `ubc_logout` deletes the
sessions; `ubc_logout(forget_device=True)` also forgets the device.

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
never run by accident. They open the real sign-in window and need you to
sign in and approve Duo on your own phone, so they are not something to run
unattended. The Canvas live test is the only check that Canvas's real
response shapes match what `shape.py` assumes — the unit fixtures cannot
catch that (see "Fixture caveat" above).

The `-s` flag above is not optional: without it pytest captures the notice
that a sign-in window is opening. A saved Canvas session is reused when it
still works, so the window only opens when you need to sign in.

**Design docs**

| Topic | Path |
|---|---|
| Auth | `docs/superpowers/specs/2026-08-31-cwl-auth-design.md` |
| Canvas | `docs/superpowers/specs/2026-09-09-canvas-module-design.md` |
| Course sites | `docs/superpowers/specs/2026-09-13-course-sites-design.md` |
| Piazza | `docs/superpowers/specs/2026-09-27-piazza-design.md` |
| Discovery notes | `_dev/FINDINGS.md` |

## Scope

Read-only authentication. This project never registers for courses, never
drops them, and never submits a form on your behalf.

## Credits

The ubc-mcp logo is drawn from outlines of
[Pacifico](https://fonts.google.com/specimen/Pacifico) by Vernon Adams,
used under the [SIL Open Font License 1.1](https://openfontlicense.org).

Brand files live in [`docs/brand/`](docs/brand/):

| File | Use |
|---|---|
| `wordmark-black.svg` / `wordmark-white.svg` | The logo, for light and dark backgrounds |
| `icon-u.svg` | App icon and favicon: a white "u" on a black rounded square |
| `loader-black.svg` / `loader-white.svg` | Loading animation that writes "ubc-mcp" stroke by stroke |
| `status-page.png` | Screenshot of the status page, used above |

Colours: background `#0B0B0B`, cards `#151515`, text `#FFFFFF`, muted
`#A3A3A3`, status green `#35C46A`.
