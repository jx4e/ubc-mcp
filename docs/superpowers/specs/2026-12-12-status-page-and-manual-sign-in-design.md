# Status page and manual sign-in

Date: 2026-12-12. Status: draft for approval.

## Why

Signing in is the weakest part of ubc-mcp today, for three reasons:

1. **It's broken in Claude Code.** `ubc_login` hands its sign-in link to the
   client through URL-mode elicitation. Claude Code never shows that prompt, and
   it never shows the `ctx.info` fallback either, so the tool waits five minutes
   and fails ("This sign-in link expired before it was used").
2. **The quiet re-login is flaky.** The server stores the CWL password in
   plaintext (`~/.ubc-mcp/credentials.json`) and drives CWL and Duo headlessly
   when a session lapses. Jake finds this unreliable and would rather be told
   plainly to sign in again, with instructions.
3. **You can't see the state.** Nothing shows where the server is installed
   (Claude Code, at which scope, or Claude Desktop) or how old the saved
   sign-in is, except by asking Claude to run `ubc_auth_status`.

The audience is non-technical UBC students as well as Jake. Terminal steps are
a wall for them (see the 2026-08-31 auth design, principle 4).

## Goals

- **A local status page** (layout B, "small dashboard") showing:
  - **Sign-in panel:** Canvas status, checked live, with the date the session
    was saved. Piazza status, which depends on Canvas. Whether Duo currently
    remembers this device.
  - **Installed-in panel:** Claude Desktop (yes/no), and Claude Code (no /
    this project only / all projects, naming the project folders).
  - **Buttons:** "Sign in with CWL", "Sign out", and, when Claude Code has it
    only at project scope, "Make available in all Claude Code projects".
- **Manual sign-in.** "Sign in with CWL" opens a separate browser window,
  controlled by the server, on the real UBC CWL page. The user types their own
  password and approves Duo; nothing in the window acts by itself. Once the
  window reaches Canvas, the server saves the session, closes the window, and
  the status page updates to "Signed in".
- **No stored password.** Delete `credentials.json` support and the silent
  password-driven re-login.
- **Clear "sign in again" prompts.** When a UBC tool finds no working session,
  it returns at once (no five-minute wait) with a plain message, opens the
  status page in the user's default browser, and puts the page's link in
  the message as a fallback. Example: *"Your UBC sign-in has expired. I've
  opened your UBC status page — click Sign in with CWL, then ask me again.
  If it didn't open: http://127.0.0.1:54321/status/…"*
- **A tool to open the page on request:** `ubc_status` ("show my UBC status").

## Non-goals

- Hosted or Cowork deployment. This design is local-only: it needs a display
  and a browser on the machine running the server. (The original auth design
  kept a seam for hosting. This change accepts losing that path for now.)
- A bookmarkable page, or one that works with Claude closed.
- Desktop Extension (`.mcpb`) packaging. That is a separate project, and this
  design should make it easier, not block it.
- Workday, SSC or other CWL services beyond Canvas (Piazza rides on Canvas).

## Anti-goals (failure even if it "works")

- Any terminal step for an end user.
- A browser window that types, clicks or navigates by itself in front of the
  user.
- Storing the CWL password anywhere.
- A page whose buttons another website could trigger (cross-site requests to
  localhost).
- Passwords, cookies or `storage_state` in any tool result (unchanged rule from
  the auth design).

## Constraints

- **Browsers are walled off.** The server cannot read a sign-in made in the
  user's own Chrome or Safari. That is why the sign-in window must be one the
  server controls (Playwright, headed).
- **Separate copies of the server.** Claude Desktop and Claude Code each run
  their own copy at the same time. They share `~/.ubc-mcp/`, so they share
  sessions, but each serves its own status page.
- **Sessions can't say how long they have left.** Canvas gives no reliable
  expiry for its session, so "working" comes from the existing live probe
  (`/api/v1/users/self`, ~100 ms), and the page shows the save date and the
  probe result rather than a countdown. Duo trust has a real expiry
  (`browsertrust` cookie, about 30 days) and is shown as days left.
- **Python package with Playwright** as today. Starlette and uvicorn are
  already dependencies (used by `login_ui.py`).

## Approaches considered

How the page runs and how the user reaches it:

1. **Served on demand by the MCP server (chosen).** It starts on 127.0.0.1 on a
   random port the first time it's needed, with an unguessable token in the
   path. It's opened in the default browser by `ubc_status`, or by any tool
   that finds the session dead. It reuses the existing `login_ui.py` approach.
   The cost: no bookmark, and it only exists while Claude is running.
2. **A fixed address (e.g. `localhost:8765`).** This would be bookmarkable,
   but Desktop and Code copies would fight over the port, and the buttons would
   need cross-site protection without a secret path. Rejected as fragile.
3. **A standalone app or menu-bar app.** This works with Claude closed, but
   it's another thing to install and keep running. Rejected as too heavy.

How the user signs in (decided earlier in the conversation):

1. **A server-controlled window the user drives by hand (chosen).** No stored
   password. The cost: re-signing by hand when the session lapses.
2. **A browser add-on** that passes the user's own Chrome sign-in to the
   server. Rejected: every student would have to install an add-on.
3. **Canvas OAuth "Authorize" button.** Rejected for now: it needs a UBC IT
   developer key, which is outside the project's control.

## Decided by Jake

- Status page rather than a terminal UI or chat-only status.
- Layout B (two panels side by side, Sign in button top right).
- Manual sign-in in a server-opened window; no stored password; be told to sign
  in again rather than re-login quietly.
- The page is served on demand by the MCP server (approach 1).

## Design

### Pieces

- **`status_ui` (new, replacing the role of `login_ui.py`).** A Starlette app
  that holds one page per server process:
  - Runs on 127.0.0.1, port 0 (OS-picked), and serves only
    `/status/<token>/...`. The token is `secrets.token_urlsafe(32)`, made once
    per process. Every other path returns 404.
  - Starts lazily, the first time the page is wanted, and stays up for the
    process's lifetime. Access logging is off.
  - The page is a static HTML/JS shell. It polls a JSON state endpoint and
    POSTs to action endpoints (`sign-in`, `sign-out`, `install-user-scope`).
    Action requests must carry the token in the path and pass an `Origin`
    check (same origin, or none), so another website can't trigger them.
- **`ManualSignIn` (new, in `auth/`).** Opens a headed Playwright Chromium:
  - Uses a persistent profile at `~/.ubc-mcp/browser-profile/` (0700), so Duo's
    "remember me" carries over between sign-ins.
  - Navigates to `CANVAS.entry_url` once, then waits without touching the page
    until the URL `is_authenticated` and the probe passes. Then it saves the
    `storage_state` as the Canvas session and closes the window.
  - Timeout: 10 minutes. If the user closes the window, the sign-in is
    cancelled.
  - Only one sign-in runs at a time **across all copies of the server**:
    - Chromium can't open one profile twice, so the sign-in takes a lock file,
      `~/.ubc-mcp/sign-in.lock` (holding the pid, and treated as stale if
      that pid is gone).
    - A second click in the same copy reports the sign-in already in
      progress.
    - A click in another copy's page shows "Sign-in already in progress in
      another window" and picks up the result once the session appears.
  - **Persistent cookies (builder-check call).** The profile keeps only what
    makes Duo remember the device:
    - after a successful sign-in, and on sign-out, Canvas
      (`canvas.ubc.ca`) and CWL (`authentication.ubc.ca`) cookies are
      cleared from the profile, leaving Duo's;
    - so "Sign in" always shows the real CWL page, and "Sign out" is a real
      sign-out.
- **Status snapshot (new).** A function returning names, dates and booleans
  only:
  - Canvas: never / saved date + probe ok / saved date + expired.
  - Piazza: whether its session is saved; it needs Canvas.
  - Duo trust: days left, if any, read from the browser profile's
    `browsertrust` cookie (the profile, not the saved session, is what Duo
    checks).
  - Installs: read from the Claude configs (below).

  `ubc_auth_status` keeps working and is built on this same snapshot.
- **Install detection (new).** Read-only, and tolerant of missing or odd files:
  - **Claude Code:** `~/.claude.json`. An `mcpServers.ubc` entry at the top
    level means user scope (all projects). One under `projects.<path>` means
    project scope for `<path>`. A `.mcp.json` in a project means project
    scope too, but that is out of scope for detection (see "left to the
    builder").
  - **Claude Desktop:** `claude_desktop_config.json` in the platform's config
    folder (macOS: `~/Library/Application Support/Claude/`; Windows:
    `%APPDATA%\Claude\`; Linux: `~/.config/Claude/`).
  - Match by server name `ubc`, or by an entry whose command runs `ubc-mcp`.
- **"Make available in all Claude Code projects".** Writes a top-level
  `mcpServers.ubc` entry in `~/.claude.json` pointing at **this** server's
  install (`uv --directory <repo containing this package> run ubc-mcp`),
  rather than copying a project entry, which could be stale or differ
  between projects (a builder-check call). Project entries are left alone. It writes atomically (temp file + rename) and
  keeps a backup at `~/.claude.json.ubc-mcp.bak`, and it refuses if the file
  changed between read and write. Shown only when Claude Code has project
  scope and no user scope. The page says a Claude Code restart is needed.

### Tool behaviour

- **`ubc_status` (new).** Starts the page if needed, opens it in the default
  browser (`webbrowser.open`), and returns a short summary plus the link.
- **`ubc_login`.** Now does the same as `ubc_status` when not signed in ("I've
  opened your UBC status page; click Sign in with CWL"). When already signed
  in, it reports that, as today. It no longer blocks waiting for a sign-in.
- **Canvas and Piazza tools.** `with_canvas` probes the stored session as
  today. When there is no working session, it raises a new `SignInRequired`
  instead of running a login. The tool wrappers catch it, open the status page,
  and return the "sign in again" message with the link. Claude often calls
  several tools in a row, so the page is opened in the browser at most once
  per 5 minutes per server copy, unless a sign-in finished in between. Every
  message still carries the link. One retry on a
  mid-call `SessionExpired` stays, but the retry now ends in `SignInRequired`
  rather than a re-login. Piazza's relaunch-through-Canvas path is unchanged.
- **`ubc_logout` and the page's "Sign out".** They delete the saved Canvas
  and Piazza sessions and clear Canvas and CWL cookies from the profile. Duo
  keeps remembering the device. `forget_password` is gone (there's no
  password). `forget_device=True` (the tool argument, plus a small "Forget
  this device" link on the page) wipes the whole profile, so Duo asks next
  time.

### What gets removed

- `auth/providers.py`, `FileCredentialStore`, `credentials.json` handling, the
  password form in `login_ui.py`, `McpLoginSurface`/`elicit.py`, and the
  surface/`_OnePage` machinery in `flow.py`.
- `setup_login.py` and the `ubc-mcp-login` script entry. The sign-in step in
  `install.sh`.
- **Migration:** on startup, if `~/.ubc-mcp/credentials.json` exists, delete
  it. Mention this once in the README's changelog notes. Existing Canvas
  sessions stay valid until they lapse.
- `cwl.py`'s automated CWL/Duo driving stays **only** for the live test suite
  (env-var credentials, `UBC_LIVE_TESTS=1`). It is never reachable from a tool.
  (Builder may instead delete it and make live tests use manual sign-in;
  see below.)

### Page states (layout B)

- **Signed in:** Canvas "Working", plus the date saved. Piazza "Ready" or "Signs
  in on first use". Duo "Remembered, N days left" or "Will ask next time". The
  Sign in button becomes "Sign in again" (secondary style).
- **Expired / never:** Canvas in red, "Expired" or "Not signed in". Piazza
  "Needs Canvas". The Sign in button is primary.
- **Signing in:** the button is disabled with "Finish signing in in the window
  that opened…", and a spinner. Success or failure shows inline.
- **Install panel:** a row each for Claude Desktop and Claude Code, with a
  plain status, and the "Make available everywhere" button when relevant.

### Errors

- **Playwright's Chromium is missing:** the page says so, with what to do.
  Until packaging exists, that means "reinstall ubc-mcp"; no terminal
  command is shown on the page.
- **No display or browser can't open:** the tool message still carries the
  link.
- **The user closes the window or times out:** the page shows "Sign-in
  cancelled" and the Sign in button returns.
- **Unreadable Claude config:** the install panel says "Couldn't check" for
  that row and never raises.

## Testing

- Unit tests for:
  - the status snapshot, using a fake store and a fake probe;
  - install detection against fixture config files (user scope, project scope,
    both, neither, malformed);
  - the user-scope write: atomic, backed up, refuses on concurrent change;
  - the token and Origin checks on every action endpoint;
  - `with_canvas` raising `SignInRequired`, and the tool message carrying the
    link;
  - migration deleting `credentials.json`.
- `ManualSignIn` behind a runner protocol, like `BrowserRunner` today, so the
  flow is tested with a fake that "reaches Canvas" or "closes the window".
- A live check (opt-in): open the real window, sign in by hand, confirm the
  session saves and the probe passes.

## Left to the builder

- Exact copy text, colours and spacing, within layout B and the existing
  sign-in page's look (system font, `color-scheme: light dark`, `#0b5fff`).
- Poll interval and JSON shape of the state endpoint.
- Whether to keep `cwl.py` for live tests or delete it (prefer the smaller
  codebase if live tests can use manual sign-in reasonably).
- Whether `.mcp.json` project files are scanned for install detection (nice to
  have; `~/.claude.json` is required).
- Module and file names.
