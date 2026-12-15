# Status Page and Manual Sign-in Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace password-driven headless sign-in with a user-driven sign-in window launched from a local status page (layout B), which also shows where ubc-mcp is installed and how old the sign-in is.

**Architecture:** A new `auth/manual.py` opens a headed Playwright persistent-profile window on CWL and saves the Canvas session once the user reaches Canvas. A new `status/` package detects installs, builds a JSON-safe status snapshot, and serves a token-guarded Starlette page on 127.0.0.1 for the life of the MCP server process. `server.py` stops signing in by itself: on no working session it raises `SignInRequired`, opens the page (throttled), and returns a plain message with the link. The stored-password path (`providers.py`, `cwl.py`, `elicit.py`, `login_ui.py`, `surface.py`, `setup_login.py`, credential store) is deleted.

**Tech Stack:** Python 3.12, `mcp` 2.1, Playwright ≥1.43 (for `BrowserContext.clear_cookies(domain=...)`), Starlette + uvicorn, httpx, pytest + pytest-asyncio (`asyncio_mode = "auto"`).

**Spec:** `docs/superpowers/specs/2026-12-12-status-page-and-manual-sign-in-design.md`

## Global Constraints

- No tool result, page response or log may contain a password, cookie value or `storage_state`.
- No terminal step for an end user; no window that types, clicks or navigates by itself in front of the user (the window navigates once to `CANVAS.entry_url`, then only the user acts).
- No CWL password is stored anywhere. `~/.ubc-mcp/credentials.json` is deleted on server start if present.
- Status page: `127.0.0.1`, port 0, paths only under `/status/<token>`, token = `secrets.token_urlsafe(32)` made once per process, every other path → 404, access log off.
- Action endpoints (POST) require the token path **and** an `Origin` header that is absent or equal to `http://127.0.0.1:<port>`; otherwise 403.
- Sign-in timeout: 10 minutes (`SIGN_IN_TIMEOUT = 600`).
- Browser profile: `~/.ubc-mcp/browser-profile/`, mode 0700. Lock: `~/.ubc-mcp/sign-in.lock` (contains the pid; stale if that pid is not alive).
- Canvas (`canvas.ubc.ca`) and CWL (`authentication.ubc.ca`) cookies are cleared from the profile at the start and end of every sign-in, so the profile only ever keeps Duo's cookies. (This satisfies the spec's "on sign-out" clearing: no Canvas/CWL cookie survives a sign-in, so sign-out has nothing left to clear in the profile.)
- Page auto-open from tools: at most once per 300 s per process, unless a sign-in finished since the last open. Every message carries the link.
- Layout B look: system font, `color-scheme: light dark`, primary `#0b5fff`, ok `#1a7f37`, error `#c62828`, warning `#b26a00`.
- Duo trust is read from `~/.ubc-mcp/device.json`, written at each sign-in from the window's `browsertrust` cookie and kept across sign-out. (Deviation from the spec's "read from the profile": Chromium encrypts the profile's cookie database on macOS, so it can't be read without launching the browser.)
- Exact tool copy (constants in `server.py`):
  - `SIGN_IN_EXPIRED = "Your UBC sign-in has expired. I've opened your UBC status page — click Sign in with CWL, then ask me again. If it didn't open: {url}"`
  - `SIGN_IN_NEVER = "You're not signed in to UBC yet. I've opened your UBC status page — click Sign in with CWL, then ask me again. If it didn't open: {url}"`
- Install detection never raises; an unreadable file reports `"unknown"` for that row.

## Review Focus

1. **The user closes the sign-in window halfway, or walks away for 10 minutes.** Expect "Sign-in cancelled", the lock released, the button usable again, and no session saved. Test in Task 1.
2. **A crashed server left `sign-in.lock` behind.** Expect the next sign-in to treat it as stale and proceed, not to say "in progress" forever. Test in Task 1.
3. **Another website POSTs to the page** (a correct-looking path with `Origin: https://evil.example`). Expect 403 and no action taken. Test in Task 4.
4. **`~/.claude.json` is malformed, huge, or has `ubc` registered under another name** (an entry whose args contain `ubc-mcp`). Expect "unknown" or correct detection, never a crash. Test in Task 2.
5. **The window reaches `canvas.ubc.ca`, but the session probe fails** (for example, Canvas shows a public page). Expect an error on the page and no session saved. Test in Task 1.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/ubc_mcp/auth/errors.py` (modify) | Add `SignInRequired`, `SignInInProgress`; drop `CredentialsRejected`, `CredentialsUnavailable`, `DuoNotApproved` once unused |
| `src/ubc_mcp/auth/manual.py` (create) | Lock, `SignInWindow` protocol, `PlaywrightWindow`, `sign_in()`, device record, `forget_device()` |
| `src/ubc_mcp/auth/flow.py` (shrink) | Keep only `probe_session` and `CHROMIUM_ARGS` |
| `src/ubc_mcp/auth/stores.py` (shrink) | Remove `Credentials`, `CredentialStore`, `FileCredentialStore`; add `remove_legacy_credentials(root)` |
| `src/ubc_mcp/status/installs.py` (create) | Detect Claude Code / Desktop installs; write user-scope entry |
| `src/ubc_mcp/status/snapshot.py` (create) | Build the JSON-safe status dict and the text summary |
| `src/ubc_mcp/status/page.py` (create) | Starlette page server, actions, throttled opener |
| `src/ubc_mcp/status/page.html` (create) | Layout B shell (HTML/CSS/JS), loaded as package data |
| `src/ubc_mcp/server.py` (modify) | New tool behaviour, `ubc_status`, migration, wiring |
| Delete | `auth/cwl.py`, `auth/providers.py`, `auth/elicit.py`, `auth/login_ui.py`, `auth/surface.py`, `setup_login.py`, their tests, `_dev/diagnose_login.py` |

---

### Task 1: Errors and manual sign-in core

**Files:**
- Modify: `src/ubc_mcp/auth/errors.py`, `pyproject.toml` (`playwright>=1.43`)
- Create: `src/ubc_mcp/auth/manual.py`
- Test: `tests/test_manual.py`

**Interfaces:**
- Consumes: `Session` (`auth/session.py`), `SessionStore`, `_mkdir_private`, `default_root` (`auth/stores.py`), `ServiceTarget`, `CANVAS`, `IDP_HOST`, `DUO_HOST`, `host_matches` (`auth/targets.py`), `probe_session`, `CHROMIUM_ARGS` (`auth/flow.py`), `LoginCancelled`, `ServiceUnreachable`.
- Produces:
  - `class SignInRequired(UbcAuthError)` with attribute `never: bool` (True if no session was ever saved).
  - `class SignInInProgress(UbcAuthError)`.
  - `SIGN_IN_TIMEOUT: float = 600.0`
  - `class SignInWindow(Protocol): async def run(self, target: ServiceTarget, profile_dir: Path, timeout: float) -> dict` — returns `storage_state`; raises `LoginCancelled` if the window is closed or times out.
  - `class SignInLock: def __init__(self, path: Path); def acquire(self) -> None` (raises `SignInInProgress` if held by a live pid other than ours); `def release(self) -> None`; `def held_elsewhere(self) -> bool`.
  - `@dataclass(frozen=True) class Device: duo_trust_expires_at: datetime | None`
  - `def load_device(root: Path) -> Device`, `def save_device(root: Path, device: Device) -> None` (file `root/"device.json"`, 0600).
  - `async def sign_in(user_id: str, target: ServiceTarget, *, sessions: SessionStore, window: SignInWindow, root: Path, probe=probe_session, timeout: float = SIGN_IN_TIMEOUT) -> Session`
  - `def forget_device(root: Path) -> None` — removes `root/"browser-profile"` and `root/"device.json"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_manual.py`, using a `FakeWindow` whose `run` returns a canned `storage_state` (with a `browsertrust` cookie on `api-x.duosecurity.com` expiring in 20 days) or raises `LoginCancelled`, and a fake `probe` returning a fixed bool:

```python
async def test_sign_in_saves_the_session_and_device_trust(tmp_path):
    store = FileSessionStore(tmp_path)
    s = await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas").created_at == s.created_at
    assert 19 <= (load_device(tmp_path).duo_trust_expires_at - datetime.now(UTC)).days <= 20
    assert not (tmp_path / "sign-in.lock").exists()

async def test_closed_window_cancels_saves_nothing_and_releases_the_lock(tmp_path):
    store = FileSessionStore(tmp_path)
    with pytest.raises(LoginCancelled):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(raises=LoginCancelled("x")),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas") is None
    assert not (tmp_path / "sign-in.lock").exists()

async def test_failed_probe_after_reaching_canvas_saves_nothing(tmp_path):
    store = FileSessionStore(tmp_path)
    with pytest.raises(ServiceUnreachable):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(False))
    assert store.load("jake", "canvas") is None

def test_lock_held_by_a_live_other_pid_raises(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()

def test_lock_from_a_dead_pid_is_stale_and_taken(tmp_path):
    (tmp_path / "sign-in.lock").write_text("999999")
    lock = SignInLock(tmp_path / "sign-in.lock")
    lock.acquire()
    assert (tmp_path / "sign-in.lock").read_text() == str(os.getpid())

def test_device_survives_without_a_session_and_forget_device_removes_it(tmp_path):
    (tmp_path / "browser-profile").mkdir()
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    forget_device(tmp_path)
    assert load_device(tmp_path).duo_trust_expires_at is None
    assert not (tmp_path / "browser-profile").exists()
```

- [ ] **Step 2: Run** `uv run pytest tests/test_manual.py -v`. Expected: FAIL with `ModuleNotFoundError: ubc_mcp.auth.manual`.

- [ ] **Step 3: Implement** the errors and `manual.py` as specified in Interfaces.
  - `sign_in` does these steps in order: acquire the lock, run the window with `root/"browser-profile"` (created 0700 via `_mkdir_private`), build the `Session` (`created_at=now(UTC)`), and `probe` it. If the probe is false, raise `ServiceUnreachable("Signed in, but Canvas didn't accept the session. Try again.")`. Otherwise `sessions.save`, then `save_device(Device(session.duo_trust_expires_at()))`, then return. It releases the lock in `finally`.
  - Liveness check: `os.kill(pid, 0)`; `ProcessLookupError` means stale.
  - `load_device` on a missing or bad file returns `Device(None)`.

- [ ] **Step 4: Run** `uv run pytest tests/test_manual.py -v`. Expected: PASS.

- [ ] **Step 5: Implement `PlaywrightWindow.run`** in `manual.py` (no unit test; covered by the live test in Task 6):
  - `launch_persistent_context(str(profile_dir), headless=False, args=CHROMIUM_ARGS, viewport=None)`.
  - Before navigating: `context.clear_cookies(domain=...)` for `canvas.ubc.ca`, `.canvas.ubc.ca`, `authentication.ubc.ca`, `.authentication.ubc.ca`.
  - `page.goto(target.entry_url)`. A navigation error raises `ServiceUnreachable`.
  - Wait with `page.wait_for_url(lambda u: target.is_authenticated(u), timeout=timeout*1000)`, racing a future set by `page.on("close")` / `context.on("close")`. Closed or timed out → `LoginCancelled("Sign-in cancelled.")` or `LoginCancelled("Sign-in timed out after 10 minutes.")`.
  - Take `storage_state()`, clear the same Canvas/CWL cookies, close the context, and return the state.
  - Note: `is_authenticated` is true on any `canvas.ubc.ca` URL, so wait for `wait_until="load"` on the authenticated URL before taking state.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock src/ubc_mcp/auth/errors.py src/ubc_mcp/auth/manual.py tests/test_manual.py
git commit -m "feat(auth): user-driven sign-in window with a cross-process lock"
```

### Task 2: Install detection and user-scope enable

**Files:**
- Create: `src/ubc_mcp/status/__init__.py`, `src/ubc_mcp/status/installs.py`
- Test: `tests/status/__init__.py`, `tests/status/test_installs.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Installs: desktop: Literal["yes","no","unknown"]; code: Literal["user","project","no","unknown"]; code_projects: tuple[str, ...]`
  - `def desktop_config_path(platform: str = sys.platform, home: Path | None = None, env: Mapping[str,str] = os.environ) -> Path` — darwin: `~/Library/Application Support/Claude/claude_desktop_config.json`; win32: `%APPDATA%\Claude\claude_desktop_config.json`; else `~/.config/Claude/claude_desktop_config.json`.
  - `def detect_installs(claude_json: Path, desktop_json: Path) -> Installs`
  - `def is_ubc_entry(name: str, entry: object) -> bool` — `name == "ubc"`, or a dict whose `command`/`args` joined contain `ubc-mcp`.
  - `def this_server_entry() -> dict` — `{"type": "stdio", "command": "uv", "args": ["--directory", <repo root>, "run", "ubc-mcp"], "env": {}}`. Repo root = the first ancestor of `ubc_mcp.__file__` that holds `pyproject.toml`; if there is none, `{"command": sys.executable, "args": ["-m", "ubc_mcp.server"]}`.
  - `class ConfigChanged(Exception)`
  - `def enable_user_scope(claude_json: Path, entry: dict) -> None` — reads the file and records its mtime_ns+size, sets top-level `mcpServers["ubc"] = entry`, copies the original to `claude_json.with_name(".claude.json.ubc-mcp.bak")`, writes to a temp file in the same dir then `os.replace`. Raises `ConfigChanged` if mtime_ns or size differ just before the replace.

- [ ] **Step 1: Write failing tests**:
  - `test_user_scope_detected` — top-level `mcpServers.ubc` → `code == "user"`.
  - `test_project_scope_lists_folders` — `projects["/a"].mcpServers.ubc` and `projects["/b"]...` → `code == "project"`, `code_projects == ("/a", "/b")`.
  - `test_entry_under_another_name_is_detected` — `mcpServers["uni"] = {"command": "uv", "args": ["run", "ubc-mcp"]}` → `"user"`.
  - `test_missing_files_mean_no` — neither file exists → `desktop == "no"`, `code == "no"`.
  - `test_malformed_json_means_unknown` — `"{not json"` in both → both `"unknown"`.
  - `test_non_dict_shapes_mean_unknown_not_crash` — `[]` at top, `projects: "x"`.
  - `test_desktop_config_path_per_platform` — darwin, win32 (with `APPDATA`), linux.
  - `test_enable_user_scope_writes_backup_and_keeps_projects` — the result has top-level `ubc`, project entries are unchanged, and the backup equals the original bytes.
  - `test_enable_user_scope_refuses_when_file_changed` — monkeypatch the hook between read and replace to touch the file → `ConfigChanged`, and the original content is unchanged.

- [ ] **Step 2: Run** `uv run pytest tests/status/test_installs.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `installs.py` per Interfaces. Expose the pre-replace check as `_before_replace(path, stat)` so the test can monkeypatch it.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(status): detect Claude Code and Desktop installs; enable user scope"`

### Task 3: Status snapshot

**Files:**
- Create: `src/ubc_mcp/status/snapshot.py`
- Test: `tests/status/test_snapshot.py`

**Interfaces:**
- Consumes: `SessionStore`, `Session`, `load_device` (Task 1), `Installs`, `detect_installs` (Task 2), `probe_session`, `CANVAS`.
- Produces:
  - `async def build_status(user_id: str, *, sessions: SessionStore, root: Path, installs: Callable[[], Installs], probe=probe_session, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict` returning exactly:
    `{"canvas": {"state": "working"|"expired"|"never", "saved": "YYYY-MM-DD"|None}, "piazza": {"state": "ready"|"first_use"|"needs_canvas"}, "duo": {"days_left": int|None}, "installs": {"desktop": ..., "code": ..., "code_projects": [...]}, "can_enable_user_scope": bool}`
  - Piazza: `needs_canvas` if Canvas isn't working; otherwise `ready` if a piazza session is saved, else `first_use`.
  - `can_enable_user_scope` is true iff `code == "project"`.
  - `def summary_text(status: dict) -> str` — plain lines for `ubc_auth_status`/`ubc_status`. Example: `"Canvas: working (signed in 2026-11-11)\nPiazza: ready\nDuo: remembers this device for 12 more days\nClaude Desktop: installed\nClaude Code: only in /Users/jake/Projects/ubc-mcp"`.

- [ ] **Step 1: Write failing tests**:
  - `test_never_signed_in`
  - `test_working_session_reports_saved_date` (fake probe True)
  - `test_expired_session` (probe False → `"expired"`, piazza `"needs_canvas"`)
  - `test_duo_days_from_device_record_even_after_sign_out` (no session, device 12 days → `days_left in (11, 12)`)
  - `test_can_enable_only_for_project_scope`
  - `test_status_never_contains_cookie_values` (session cookie value `"SUPERSECRET"` absent from `json.dumps(status)` and `summary_text(status)`)
- [ ] **Step 2: Run** `uv run pytest tests/status/test_snapshot.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `snapshot.py`. `installs` is called once per snapshot.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(status): status snapshot and text summary"`

### Task 4: Status page server

**Files:**
- Create: `src/ubc_mcp/status/page.py`, `src/ubc_mcp/status/page.html`
- Modify: `pyproject.toml` (make sure the hatch wheel includes `page.html`; `packages = ["src/ubc_mcp"]` already includes non-py files, so verify with `uv build` or `importlib.resources`)
- Test: `tests/status/test_page.py`

**Interfaces:**
- Consumes: `build_status` (Task 3), `sign_in`, `SignInWindow`, `PlaywrightWindow`, `forget_device`, `SignInLock` (Task 1), `enable_user_scope`, `this_server_entry`, `ConfigChanged` (Task 2).
- Produces:
  - `class StatusPage:`
    - `__init__(self, *, user_id: str, sessions: SessionStore, root: Path, claude_json: Path, desktop_json: Path, window: SignInWindow, open_browser: Callable[[str], bool] = webbrowser.open, clock: Callable[[], float] = time.monotonic)`
    - `async def url(self) -> str` — starts the server lazily, returns `http://127.0.0.1:<port>/status/<token>`.
    - `async def open(self, *, force: bool) -> str` — returns the URL; calls `open_browser` only if `force`, or if 300 s have passed since the last open, or if a sign-in finished since then.
    - `async def aclose(self) -> None`
  - Routes (all under `/status/{token}`):
    - `GET /` → page HTML.
    - `GET /state` → `build_status(...)` plus `"sign_in": {"state": "idle"|"running"|"elsewhere"|"ok"|"error", "message": str}`.
    - `POST /sign-in` → starts a background task running `sign_in`, returns 202. Returns 409 `{"error": "in_progress"}` if one is running in this process. If the lock is `held_elsewhere`, sets state `elsewhere` (the page then shows "Sign-in already in progress in another window", and `/state` flips to ok once the Canvas session probes working).
    - `POST /sign-out` → deletes the `canvas` and `piazza` sessions.
    - `POST /forget-device` → sign-out plus `forget_device(root)`.
    - `POST /enable-user-scope` → `enable_user_scope(claude_json, this_server_entry())`. Returns `{"ok": true, "message": "Done. Restart Claude Code to use it in every project."}`, or on `ConfigChanged` 409 `{"message": "Claude Code's settings changed while saving. Try again."}`.
  - Sign-in error messages on the page come from the exception's `str()`. `SignInInProgress` maps to `elsewhere`.

- [ ] **Step 1: Write failing tests**, driving the Starlette app through `httpx.ASGITransport` (no real port), with a `FakeWindow` and a recorded `open_browser`:
  - `test_wrong_token_is_404`
  - `test_other_paths_are_404`
  - `test_post_with_foreign_origin_is_403_and_does_nothing` — `Origin: https://evil.example` on `/sign-out` with a saved session → 403, session still there.
  - `test_post_without_origin_is_allowed`
  - `test_sign_in_runs_and_state_becomes_ok` — POST `/sign-in`, await the task, then `/state` → `sign_in.state == "ok"`, `canvas.state == "working"`.
  - `test_second_sign_in_in_same_process_is_409`
  - `test_lock_held_elsewhere_reports_elsewhere`
  - `test_cancelled_sign_in_reports_error_and_allows_retry`
  - `test_sign_out_keeps_device_record`; `test_forget_device_removes_it`
  - `test_enable_user_scope_conflict_is_409`
  - `test_open_throttles_to_once_per_300s` — `open(force=False)` twice at t=0 and t=10 → one browser call; at t=301 → two.
  - `test_open_reopens_after_a_sign_in_finished`
  - `test_open_force_always_opens`
  - `test_state_never_contains_cookie_values`
- [ ] **Step 2: Run** `uv run pytest tests/status/test_page.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `page.py`.** Build the Starlette app in a method `app()` so tests use it without uvicorn. `url()` starts uvicorn exactly as `login_ui.py` does today (`host="127.0.0.1", port=0, log_level="critical", access_log=False`, poll `server.started`).
- [ ] **Step 4: Implement `page.html`**, layout B as approved in the mockup:
  - **Header:** "UBC for Claude", with the Sign in button on the right. The button is primary when Canvas isn't working and reads "Sign in again" (secondary) when it is.
  - **Left panel, "Sign-in":** Canvas row (Working / Expired / Not signed in, plus "Signed in <date>"), Piazza row (Ready / Signs in on first use / Needs Canvas), and the Duo row ("Remembered, N days left" / "Will ask next time").
  - **Right panel, "Installed in":** Claude Desktop row and Claude Code row ("Everywhere" / "Only in <folders>" / "Not installed" / "Couldn't check"). The "Make available in all Claude Code projects" button shows when `can_enable_user_scope`.
  - **Footer:** "Sign out" · "Forget this device" (small links).
  - **While `sign_in.state == "running"`:** the button is disabled with the text "Finish signing in in the window that opened…" and a spinner.
  - **Behaviour:** poll `/state` every 1500 ms, and render everything from the state with one `render(s)` function, as `login_ui.py` does. Load the file with `importlib.resources.files("ubc_mcp.status") / "page.html"` and substitute only the base path.
- [ ] **Step 5: Run** `uv run pytest tests/status -v`. Expected: PASS.
- [ ] **Step 6: Visual check.** Run a scratch script that starts `StatusPage` with a fake window and the real `~/.claude.json`, opens it, and screenshots it with Playwright. Confirm it matches layout B in light and dark (`color_scheme="dark"`).
- [ ] **Step 7: Commit** `git commit -m "feat(status): local status page with sign-in, sign-out and install actions"`

### Task 5: Server wiring

**Files:**
- Modify: `src/ubc_mcp/server.py`, `src/ubc_mcp/auth/stores.py` (add `remove_legacy_credentials(root: Path) -> bool`)
- Modify tests: `tests/test_server_tools.py`, `tests/canvas/test_server_canvas.py`, `tests/piazza/test_server_piazza.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - Module-level `_page: StatusPage | None` with `def _status_page() -> StatusPage` (lazy; default paths from `default_root()`, `Path.home()/".claude.json"`, `desktop_config_path()`, `PlaywrightWindow()`). Tests monkeypatch `ubc_mcp.server._status_page`.
  - `async def with_canvas(ctx, fn, user_id=None)`: load the stored session. If there is none → `SignInRequired(never=True)`. If the probe fails → `SignInRequired(never=False)`. On a `SessionExpired` from `fn`: delete the session and raise `SignInRequired(never=False)`. No call to any sign-in.
  - `async def sign_in_message(exc: SignInRequired) -> str` — `url = await _status_page().open(force=False)`, then returns `SIGN_IN_NEVER` or `SIGN_IN_EXPIRED` formatted with `url`.
  - Each Canvas/Piazza/whats_due tool catches `SignInRequired` first and returns `await sign_in_message(exc)`.
  - `ubc_status()` (new tool, docstring: "Open the UBC status page in the browser: where ubc-mcp is installed, whether you're signed in, and a button to sign in.") → `url = await _status_page().open(force=True)`, returns `summary_text(status) + "\n\nStatus page: " + url`.
  - `ubc_login(service="canvas")`: when the Canvas session probes OK, return `"Already signed in to canvas."`. Otherwise do what `ubc_status` does and return `"I've opened your UBC status page — click Sign in with CWL, then ask me again. If it didn't open: {url}"`.
  - `ubc_auth_status()` → `summary_text(await build_status(...))`.
  - `ubc_logout(service=None, forget_device=False)` (replacing `forget_password`). It deletes sessions as today; with `forget_device`, it also calls `forget_device(default_root())` and appends `" This device is forgotten; Duo will ask next time."`.
  - `main()` calls `remove_legacy_credentials(default_root())` before `server.run()`.

- [ ] **Step 1: Write/replace failing tests**:
  - `test_with_canvas_without_session_raises_sign_in_required_never`
  - `test_with_canvas_with_dead_session_raises_sign_in_required`
  - `test_with_canvas_401_midcall_deletes_session_and_raises_sign_in_required`
  - `test_tool_returns_expired_message_with_link_and_opens_page` — fake page records `open(force=False)`; the message equals `SIGN_IN_EXPIRED.format(url=...)`.
  - `test_piazza_tool_without_canvas_returns_sign_in_message`
  - `test_ubc_status_opens_page_forced_and_returns_summary`
  - `test_ubc_login_already_signed_in`
  - `test_logout_forget_device_removes_device_record`
  - `test_remove_legacy_credentials_deletes_file` / `..._noop_when_absent`
  - Delete tests that cover passwords: `test_logout_keeps_password_unless_asked`, `test_logout_forget_password_deletes_credentials`, the ensure_session-based `with_canvas` reauth tests.
- [ ] **Step 2: Run** `uv run pytest tests/test_server_tools.py tests/canvas/test_server_canvas.py tests/piazza/test_server_piazza.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the server changes per Interfaces. `with_piazza` keeps its own logic; its Canvas dependency now raises `SignInRequired` through `with_canvas`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "feat(server): tools point at the status page instead of signing in themselves"`

### Task 6: Remove the password path, update live tests, docs and installer

**Files:**
- Delete: `src/ubc_mcp/auth/{cwl,providers,elicit,login_ui,surface}.py`, `src/ubc_mcp/setup_login.py`, `tests/{test_cwl,test_providers,test_elicit,test_login_ui,test_login_page,test_flow,test_setup_login}.py`, `_dev/diagnose_login.py`
- Modify: `src/ubc_mcp/auth/flow.py` (keep `probe_session`, `CHROMIUM_ARGS`, `PROBE_TIMEOUT`; move `probe_session` tests from `test_flow.py` into `tests/test_probe.py`), `src/ubc_mcp/auth/stores.py` (drop credential classes; fix `tests/test_stores.py`), `src/ubc_mcp/auth/errors.py` (drop now-unused classes), `pyproject.toml` (remove `ubc-mcp-login`), `install.sh` (remove the "CWL sign-in" step; final message says "Ask Claude to 'show my UBC status' and click Sign in"), `README.md`, `tests/test_live.py`, `tests/canvas/test_live_canvas.py`, `tests/piazza/test_live_piazza.py`, `_dev/capture_canvas.py`, `_dev/discover_piazza.py`
- Create: `tests/live_session.py`

**Interfaces:**
- Produces: `async def live_canvas_session(store: SessionStore, user_id: str = "livetest") -> Session` in `tests/live_session.py`. It returns the stored session if it probes OK; otherwise it runs `sign_in(..., window=PlaywrightWindow(), root=Path(tempfile.mkdtemp()))`, printing "A sign-in window is opening — sign in there." to stderr.

- [ ] **Step 1: Delete the files**, then run `uv run python -c "import ubc_mcp.server"` and `grep -rn "providers\|login_ui\|elicit\|cwl\|ensure_session\|Credentials\|setup_login" src tests _dev`. Expected: no hits except `_dev/discover_canvas.py` (standalone; leave it).
- [ ] **Step 2: Rewrite the live tests** to use `live_canvas_session`. Replace `test_live.py` with `test_real_manual_sign_in` (the window opens, a human signs in, the session saves, the probe passes, the device record has Duo trust) and `test_second_call_reuses_the_session` (no window).
- [ ] **Step 3: Update `_dev/capture_canvas.py` and `_dev/discover_piazza.py`** to get their session from `live_canvas_session`.
- [ ] **Step 4: Update the README:**
  - **Tools table:** add `ubc_status`; change `ubc_logout` to `forget_device`.
  - **New "Signing in" section:** status page, a sign-in window you drive yourself, no stored password, being told when to sign in again.
  - **Remove:** the plaintext-password limitation, the `ubc-mcp-login` instructions and the elicitation-fallback limitation.
  - **"Where your data lives":** `sessions/`, `browser-profile/`, `device.json`, `sign-in.lock`, and a note that `credentials.json` is deleted automatically.
  - **New limitation:** local only; it needs a display.
- [ ] **Step 5: Run** `uv run pytest -q`. Expected: all pass, live tests skipped.
- [ ] **Step 6: Live check (human).** Run `UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s`, sign in by hand in the window, and confirm both tests pass. Then restart Claude Code, ask "show my UBC status", confirm the page opens with the right install rows, click Sign in, and confirm a Canvas tool works afterwards.
- [ ] **Step 7: Commit** `git commit -m "refactor: remove stored-password sign-in; docs and installer for the status page"`
