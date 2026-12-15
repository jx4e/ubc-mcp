import asyncio
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from ubc_mcp.auth.errors import LoginCancelled, ServiceUnreachable, SignInInProgress
from ubc_mcp.auth.manual import (
    Device,
    SignInLock,
    clear_after_close,
    forget_device,
    load_device,
    save_device,
    sign_in,
)
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.auth.targets import CANVAS


def state_with_duo(days: int) -> dict:
    expires = (datetime.now(UTC) + timedelta(days=days)).timestamp()
    return {
        "cookies": [
            {
                "name": "browsertrust",
                "value": "x",
                "domain": "api-x.duosecurity.com",
                "path": "/",
                "expires": expires,
            },
            {"name": "_c", "value": "y", "domain": "canvas.ubc.ca", "path": "/", "expires": -1},
        ],
        "origins": [],
    }


class FakeWindow:
    def __init__(self, state=None, raises=None):
        self.state, self.raises = state, raises

    async def run(self, target, profile_dir, timeout):
        assert profile_dir.is_dir()
        if self.raises:
            raise self.raises
        return self.state


def fake_probe(result: bool):
    async def probe(session, target):
        return result

    return probe


async def test_sign_in_saves_the_session_and_device_trust(tmp_path):
    store = FileSessionStore(tmp_path)
    s = await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas").created_at == s.created_at
    assert 19 <= (load_device(tmp_path).duo_trust_expires_at - datetime.now(UTC)).days <= 20
    assert not (tmp_path / "sign-in.lock").exists()
    assert (tmp_path / "browser-profile").stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "device.json").stat().st_mode & 0o777 == 0o600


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
    assert not (tmp_path / "sign-in.lock").exists()


async def test_unreachable_probe_after_sign_in_propagates_and_saves_nothing(tmp_path):
    store = FileSessionStore(tmp_path)

    async def offline(session, target):
        raise ServiceUnreachable("Can't reach Canvas right now.")

    with pytest.raises(ServiceUnreachable, match="Can't reach Canvas"):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=offline)
    assert store.load("jake", "canvas") is None
    assert not (tmp_path / "device.json").exists()
    assert not (tmp_path / "sign-in.lock").exists()


def test_lock_held_by_a_live_other_pid_raises(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()


def test_lock_from_a_dead_pid_is_stale_and_taken(tmp_path):
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (tmp_path / "sign-in.lock").write_text(str(dead.pid))
    lock = SignInLock(tmp_path / "sign-in.lock")
    assert not lock.held_elsewhere()
    lock.acquire()
    assert (tmp_path / "sign-in.lock").read_text() == str(os.getpid())
    lock.release()
    assert not (tmp_path / "sign-in.lock").exists()


def test_held_elsewhere_reports_a_live_other_pid(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    assert SignInLock(tmp_path / "sign-in.lock").held_elsewhere()


def test_device_survives_without_a_session_and_forget_device_removes_it(tmp_path):
    (tmp_path / "browser-profile").mkdir()
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    assert load_device(tmp_path).duo_trust_expires_at is not None
    forget_device(tmp_path)
    assert load_device(tmp_path).duo_trust_expires_at is None
    assert not (tmp_path / "browser-profile").exists()


def test_load_device_tolerates_a_corrupt_file(tmp_path):
    (tmp_path / "device.json").write_text("{nope")
    assert load_device(tmp_path).duo_trust_expires_at is None


def test_fresh_empty_lock_file_counts_as_held(tmp_path):
    (tmp_path / "sign-in.lock").write_text("")
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()


def test_old_empty_lock_file_is_stale(tmp_path):
    path = tmp_path / "sign-in.lock"
    path.write_text("")
    old = path.stat().st_mtime - 60
    os.utime(path, (old, old))
    SignInLock(path).acquire()
    assert path.read_text() == str(os.getpid())


def test_second_acquire_in_the_same_process_raises(tmp_path):
    first = SignInLock(tmp_path / "sign-in.lock")
    first.acquire()
    with pytest.raises(SignInInProgress):
        SignInLock(tmp_path / "sign-in.lock").acquire()
    first.release()
    SignInLock(tmp_path / "sign-in.lock").acquire()


async def test_overlapping_sign_ins_in_one_process_are_refused(tmp_path):
    gate = asyncio.Event()

    class SlowWindow(FakeWindow):
        async def run(self, target, profile_dir, timeout):
            await gate.wait()
            return self.state

    store = FileSessionStore(tmp_path)
    first = asyncio.create_task(
        sign_in("jake", CANVAS, sessions=store, window=SlowWindow(state_with_duo(20)),
                root=tmp_path, probe=fake_probe(True))
    )
    await asyncio.sleep(0)
    with pytest.raises(SignInInProgress):
        await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert (tmp_path / "sign-in.lock").exists()
    gate.set()
    await first
    assert not (tmp_path / "sign-in.lock").exists()


async def test_clear_after_close_never_masks_the_original_error(tmp_path):
    async def launch():
        raise RuntimeError("profile locked")

    async def clear(ctx):
        raise AssertionError("not reached")

    with pytest.raises(LoginCancelled):
        try:
            raise LoginCancelled("Sign-in cancelled.")
        finally:
            await clear_after_close(launch, clear)


async def test_clear_after_close_clears_and_closes_the_cleaner():
    events = []

    class Ctx:
        async def close(self):
            events.append("close")

    async def launch():
        return Ctx()

    async def clear(ctx):
        events.append("clear")
        raise RuntimeError("boom")

    await clear_after_close(launch, clear)
    assert events == ["clear", "close"]


@pytest.mark.parametrize("raw", ["2026-12-20T00:00:00", "2026-12-20"])
def test_load_device_treats_naive_value_as_utc(tmp_path, raw):
    (tmp_path / "device.json").write_text(f'{{"duo_trust_expires_at": "{raw}"}}')
    assert load_device(tmp_path).duo_trust_expires_at == datetime(2026, 12, 20, tzinfo=UTC)


# --- launch failures become messages a student can act on ---


@pytest.mark.parametrize(
    "raw",
    [
        "BrowserType.launch_persistent_context: Executable doesn't exist at "
        "/Users/x/Library/Caches/ms-playwright/chromium-1140/chrome-mac/Chromium.app",
        "BrowserType.launch_persistent_context: Chromium distribution 'chrome' is not found at "
        "/Users/x/Applications/Google Chrome.app\nRun \"npx playwright install chrome\"",
    ],
)
def test_missing_browser_maps_to_install_chrome_message(raw):
    from ubc_mcp.auth.errors import BrowserMissing
    from ubc_mcp.auth.manual import launch_error

    err = launch_error(raw)
    assert isinstance(err, BrowserMissing)
    assert str(err) == "Couldn't get a browser to sign in with. Check your internet connection and try again, or install Google Chrome."
    assert "/Users/x" not in str(err)


@pytest.mark.parametrize(
    "raw",
    [
        "Looks like you launched a headed browser without having a XServer running.\n"
        "Set either 'headless: true' or use 'xvfb-run <your-playwright-app>'",
        "Missing X server or $DISPLAY",
        "[pid=1][err] Error: cannot open display: :0",
    ],
)
def test_no_display_maps_to_window_message(raw):
    from ubc_mcp.auth.errors import BrowserMissing
    from ubc_mcp.auth.manual import launch_error

    err = launch_error(raw)
    assert isinstance(err, BrowserMissing)
    assert str(err) == "Couldn't open a browser window on this computer."


def test_other_launch_errors_are_not_mapped():
    from ubc_mcp.auth.manual import launch_error

    assert launch_error("Target page, context or browser has been closed") is None


# --- falling back to the Chrome or Edge already installed ---


class _LaunchError(Exception):
    pass


def _launcher(failures):
    """A launch that fails with failures[channel] when that channel has one."""
    calls = []

    async def launch(**kwargs):
        channel = kwargs.get("channel")
        calls.append(channel)
        if channel in failures:
            raise _LaunchError(failures[channel])
        return f"context:{channel}"

    return launch, calls


MISSING_CHROMIUM = "Executable doesn't exist at /x/Chromium.app"
MISSING_CHROME = "Chromium distribution 'chrome' is not found at /x/Google Chrome.app"
MISSING_EDGE = "Chromium distribution 'msedge' is not found at /x/Microsoft Edge.app"


async def test_playwright_chromium_is_used_when_installed():
    from ubc_mcp.auth.manual import launch_any_browser

    launch, calls = _launcher({})
    assert await launch_any_browser(launch, _LaunchError, headless=False) == ("context:None", None)
    assert calls == [None]


async def test_falls_back_to_installed_chrome():
    from ubc_mcp.auth.manual import launch_any_browser

    launch, calls = _launcher({None: MISSING_CHROMIUM})
    assert await launch_any_browser(launch, _LaunchError) == ("context:chrome", "chrome")
    assert calls == [None, "chrome"]


async def test_falls_back_to_edge_when_chrome_is_missing_too():
    from ubc_mcp.auth.manual import launch_any_browser

    launch, calls = _launcher({None: MISSING_CHROMIUM, "chrome": MISSING_CHROME})
    assert await launch_any_browser(launch, _LaunchError) == ("context:msedge", "msedge")


async def test_no_browser_at_all_says_install_chrome():
    from ubc_mcp.auth.errors import BrowserMissing
    from ubc_mcp.auth.manual import BROWSER_NOT_INSTALLED, launch_any_browser

    launch, _ = _launcher({None: MISSING_CHROMIUM, "chrome": MISSING_CHROME,
                           "msedge": MISSING_EDGE})
    with pytest.raises(BrowserMissing, match="install Google Chrome"):
        await launch_any_browser(launch, _LaunchError)
    assert "Google Chrome" in BROWSER_NOT_INSTALLED


async def test_downloads_chromium_when_no_browser_is_installed():
    from ubc_mcp.auth.manual import launch_any_browser

    failures = {None: MISSING_CHROMIUM, "chrome": MISSING_CHROME, "msedge": MISSING_EDGE}
    launch, calls = _launcher(failures)

    async def install():
        del failures[None]  # Playwright's Chromium is there now
        return True

    assert await launch_any_browser(launch, _LaunchError, install=install) == ("context:None", None)
    assert calls == [None, "chrome", "msedge", None]


async def test_installed_chrome_means_no_download():
    from ubc_mcp.auth.manual import launch_any_browser

    launch, _ = _launcher({None: MISSING_CHROMIUM})
    installs = []

    async def install():
        installs.append(1)
        return True

    await launch_any_browser(launch, _LaunchError, install=install)
    assert installs == []


async def test_failed_download_says_install_chrome():
    from ubc_mcp.auth.errors import BrowserMissing
    from ubc_mcp.auth.manual import launch_any_browser

    launch, calls = _launcher({None: MISSING_CHROMIUM, "chrome": MISSING_CHROME,
                               "msedge": MISSING_EDGE})

    async def install():
        return False

    with pytest.raises(BrowserMissing, match="install Google Chrome"):
        await launch_any_browser(launch, _LaunchError, install=install)
    assert calls == [None, "chrome", "msedge"]


async def test_other_launch_failures_do_not_try_another_browser():
    from ubc_mcp.auth.errors import BrowserMissing
    from ubc_mcp.auth.manual import launch_any_browser

    launch, calls = _launcher({None: "cannot open display: :0"})
    with pytest.raises(BrowserMissing, match="Couldn't open a browser window"):
        await launch_any_browser(launch, _LaunchError)
    assert calls == [None]

    launch, calls = _launcher({None: "something unexpected"})
    with pytest.raises(_LaunchError):
        await launch_any_browser(launch, _LaunchError)
    assert calls == [None]


# --- which cookies a sign-in clears ---


def test_cleared_domains_cover_the_whole_ubc_family_and_never_duo():
    from ubc_mcp.auth.manual import ubc_cookie_domains

    cookies = [
        {"name": "a", "domain": "canvas.ubc.ca"},
        {"name": "b", "domain": ".ubc.ca"},
        {"name": "c", "domain": "ubc.ca"},
        {"name": "d", "domain": ".authentication.ubc.ca"},
        {"name": "e", "domain": "cwl.it.ubc.ca"},
        {"name": "f", "domain": "api-x.duosecurity.com"},
        {"name": "g", "domain": ".duosecurity.com"},
        {"name": "h", "domain": "notubc.ca"},
        {"name": "i", "domain": "ubc.ca.evil.example"},
        {"name": "j", "domain": "CANVAS.UBC.CA"},
        {"name": "k"},
    ]
    domains = ubc_cookie_domains(cookies)
    assert set(domains) == {
        "canvas.ubc.ca", ".ubc.ca", "ubc.ca", ".authentication.ubc.ca",
        "cwl.it.ubc.ca", "CANVAS.UBC.CA",
    }
    assert len(domains) == len(set(domains))


async def test_clear_ubc_cookies_clears_found_and_known_domains_only():
    from ubc_mcp.auth.manual import clear_ubc_cookies

    class Context:
        def __init__(self):
            self.cleared = []

        async def cookies(self):
            return [
                {"name": "sso", "domain": ".ubc.ca"},
                {"name": "t", "domain": "api-x.duosecurity.com"},
            ]

        async def clear_cookies(self, domain=None):
            assert domain is not None  # never a bare clear: Duo must survive
            self.cleared.append(domain)

    ctx = Context()
    await clear_ubc_cookies(ctx)
    assert ".ubc.ca" in ctx.cleared
    assert {"canvas.ubc.ca", "authentication.ubc.ca", "ubc.ca"} <= set(ctx.cleared)
    assert not any("duosecurity" in d for d in ctx.cleared)


async def test_device_record_failure_does_not_fail_a_saved_sign_in(tmp_path, monkeypatch):
    store = FileSessionStore(tmp_path)

    def broken(root, device):
        raise OSError("disk full at /secret/path")

    monkeypatch.setattr("ubc_mcp.auth.manual.save_device", broken)
    s = await sign_in("jake", CANVAS, sessions=store, window=FakeWindow(state_with_duo(20)),
                      root=tmp_path, probe=fake_probe(True))
    assert store.load("jake", "canvas").created_at == s.created_at
    assert not (tmp_path / "sign-in.lock").exists()


async def test_await_working_session_keeps_waiting_until_the_probe_passes():
    """Canvas's login chain now passes through canvas.ubc.ca/login/saml and
    *.login.instructure.com before the session works, so landing on a Canvas
    URL is not enough: the captured session must actually probe OK."""
    from ubc_mcp.auth.manual import await_working_session

    results = iter([False, False, True])
    captured = []

    async def capture():
        captured.append(len(captured))
        return {"cookies": [], "origins": [], "n": len(captured)}

    async def probe(session, target):
        return next(results)

    closed = asyncio.get_running_loop().create_future()
    state = await await_working_session(
        capture, probe, CANVAS, closed=closed, deadline=time.monotonic() + 5, interval=0
    )
    assert state["n"] == 3
    assert len(captured) == 3


async def test_await_working_session_cancels_when_the_window_closes():
    from ubc_mcp.auth.manual import await_working_session

    async def capture():
        return {"cookies": [], "origins": []}

    async def probe(session, target):
        return False

    closed = asyncio.get_running_loop().create_future()
    closed.set_result(None)
    with pytest.raises(LoginCancelled):
        await await_working_session(
            capture, probe, CANVAS, closed=closed, deadline=time.monotonic() + 5, interval=0
        )


async def test_await_working_session_times_out():
    from ubc_mcp.auth.manual import await_working_session

    async def capture():
        return {"cookies": [], "origins": []}

    async def probe(session, target):
        return False

    closed = asyncio.get_running_loop().create_future()
    with pytest.raises(LoginCancelled, match="timed out"):
        await await_working_session(
            capture, probe, CANVAS, closed=closed, deadline=time.monotonic() - 1, interval=0
        )


def test_cleared_domains_include_instructure_login_cookies():
    """Canvas now signs in through *.login.instructure.com and sets cookies on
    sso.canvaslms.com; left in the profile they could sign the user in
    silently on the next 'Sign in'."""
    from ubc_mcp.auth.manual import ubc_cookie_domains

    cookies = [
        {"name": "a", "domain": "7999a62a.yul.login.instructure.com"},
        {"name": "b", "domain": ".instructure.com"},
        {"name": "c", "domain": "sso.canvaslms.com"},
        {"name": "d", "domain": "api-x.duosecurity.com"},
        {"name": "e", "domain": "instructure.com.evil.example"},
    ]
    assert set(ubc_cookie_domains(cookies)) == {
        "7999a62a.yul.login.instructure.com", ".instructure.com", "sso.canvaslms.com",
    }


# --- sign-in window placement ---

from ubc_mcp.auth.manual import centre_window, centred_bounds  # noqa: E402

SCREEN = {"left": 0, "top": 25, "width": 1440, "height": 875}


def test_centred_bounds_centres_the_window_on_the_screen():
    assert centred_bounds(SCREEN, (520, 760)) == {
        "left": 460, "top": 25 + 57, "width": 520, "height": 760,
    }


def test_centred_bounds_shrinks_to_a_small_screen():
    small = {"left": 0, "top": 0, "width": 400, "height": 600}
    assert centred_bounds(small, (520, 760)) == {"left": 0, "top": 0, "width": 400, "height": 600}


def test_centred_bounds_respects_a_screen_offset():
    second = {"left": 1440, "top": 0, "width": 1920, "height": 1080}
    b = centred_bounds(second, (520, 760))
    assert b["left"] == 1440 + 700 and b["top"] == 160


class _FakeCDP:
    def __init__(self, fail_on=None):
        self.sent, self.detached, self.fail_on = [], False, fail_on

    async def send(self, method, params=None):
        if method == self.fail_on:
            raise RuntimeError("not supported")
        self.sent.append((method, params))
        return {"windowId": 7} if method == "Browser.getWindowForTarget" else {}

    async def detach(self):
        self.detached = True


class _FakePage:
    async def evaluate(self, _js):
        return SCREEN


class _FakeContext:
    def __init__(self, cdp):
        self.cdp = cdp

    async def new_cdp_session(self, _page):
        return self.cdp


async def test_centre_window_moves_the_window_to_the_centre():
    cdp = _FakeCDP()
    await centre_window(_FakeContext(cdp), _FakePage())
    assert cdp.sent[-1] == ("Browser.setWindowBounds", {"windowId": 7, "bounds": centred_bounds(SCREEN)})
    assert cdp.detached


async def test_centre_window_failure_is_swallowed_and_detaches():
    cdp = _FakeCDP(fail_on="Browser.setWindowBounds")
    await centre_window(_FakeContext(cdp), _FakePage())  # must not raise
    assert cdp.detached


async def test_centre_window_without_cdp_support_does_not_raise():
    class NoCDP:
        async def new_cdp_session(self, _page):
            raise RuntimeError("CDP sessions are only supported in Chromium")
    await centre_window(NoCDP(), _FakePage())


# --- cursor in the CWL username box ---

from ubc_mcp.auth.manual import CWL_USERNAME, focus_username  # noqa: E402


class _FocusPage:
    def __init__(self, has_box=True, fail=False):
        self.has_box, self.fail, self.calls = has_box, fail, []

    async def query_selector(self, selector):
        self.calls.append(("query", selector))
        return object() if self.has_box else None

    async def bring_to_front(self):
        if self.fail:
            raise RuntimeError("target closed")
        self.calls.append(("front",))

    async def focus(self, selector):
        self.calls.append(("focus", selector))


async def test_focus_username_brings_the_window_forward_and_focuses_the_box():
    page = _FocusPage()
    await focus_username(page)
    assert page.calls == [("query", CWL_USERNAME), ("front",), ("focus", CWL_USERNAME)]


async def test_focus_username_leaves_pages_without_the_box_alone():
    page = _FocusPage(has_box=False)
    await focus_username(page)
    assert page.calls == [("query", CWL_USERNAME)]


async def test_focus_username_never_raises():
    await focus_username(_FocusPage(fail=True))
