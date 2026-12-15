import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from ubc_mcp.auth.errors import LoginCancelled, ServiceUnreachable
from ubc_mcp.auth.manual import Device, load_device, save_device
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import FileSessionStore
from ubc_mcp.status.installs import ConfigChanged
from ubc_mcp.status.page import StatusPage

SECRET = "SUPERSECRETCOOKIE"


def _state(days: int = 20) -> dict:
    expires = (datetime.now(UTC) + timedelta(days=days)).timestamp()
    return {
        "cookies": [
            {"name": "browsertrust", "value": SECRET, "domain": "api-x.duosecurity.com",
             "path": "/", "expires": expires},
            {"name": "_c", "value": SECRET, "domain": "canvas.ubc.ca", "path": "/",
             "expires": -1},
        ],
        "origins": [],
    }


class FakeWindow:
    def __init__(self, state=None, raises=None):
        self.state, self.raises = state or _state(), raises
        self.calls = 0
        self.gate: asyncio.Event | None = None

    async def run(self, target, profile_dir, timeout):
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.raises:
            raise self.raises
        return self.state


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Probe:
    def __init__(self, result=True):
        self.result, self.calls = result, 0

    async def __call__(self, session, target):
        self.calls += 1
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _make(tmp_path, window=None, probe=None, clock=None, opened=None):
    claude_json = tmp_path / "claude.json"
    claude_json.write_text(json.dumps({"projects": {"/x/proj": {"mcpServers": {"ubc": {}}}}}))
    opened = [] if opened is None else opened

    def open_browser(url):
        opened.append(url)
        return True

    page = StatusPage(
        user_id="u",
        sessions=FileSessionStore(tmp_path),
        root=tmp_path,
        claude_json=claude_json,
        desktop_json=tmp_path / "desktop.json",
        window=window or FakeWindow(),
        open_browser=open_browser,
        clock=clock or Clock(),
        probe=probe or Probe(True),
    )
    page.opened = opened
    return page


def _client(page, base_url="http://127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=page.app()), base_url=base_url)


def _base(page):
    return f"/status/{page.token}"


def _save(tmp_path, service="canvas"):
    FileSessionStore(tmp_path).save(
        Session("u", service, _state(), datetime(2026, 11, 11, tzinfo=UTC))
    )


async def test_page_html_is_served_with_base_path(tmp_path):
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.get(_base(page))
    assert r.status_code == 200
    assert "UBC for Claude" in r.text
    assert f'"{_base(page)}"' in r.text
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"


async def test_wrong_token_is_404(tmp_path):
    page = _make(tmp_path)
    async with _client(page) as c:
        assert (await c.get("/status/nope")).status_code == 404
        assert (await c.get("/status/nope/state")).status_code == 404
        assert (await c.post("/status/nope/sign-out")).status_code == 404


async def test_other_paths_are_404(tmp_path):
    page = _make(tmp_path)
    async with _client(page) as c:
        assert (await c.get("/")).status_code == 404
        assert (await c.get("/login")).status_code == 404
        assert (await c.get(_base(page) + "/nope")).status_code == 404
        # Wrong method on a real path is also just "not here".
        assert (await c.get(_base(page) + "/sign-out")).status_code == 404


async def test_post_with_foreign_origin_is_403_and_does_nothing(tmp_path):
    _save(tmp_path)
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/sign-out", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert FileSessionStore(tmp_path).load("u", "canvas") is not None


async def test_post_without_origin_is_allowed(tmp_path):
    _save(tmp_path)
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/sign-out")
    assert r.status_code == 200
    assert FileSessionStore(tmp_path).load("u", "canvas") is None


async def test_post_with_our_origin_is_allowed_only_once_port_is_known(tmp_path):
    _save(tmp_path)
    page = _make(tmp_path)
    async with _client(page, "http://127.0.0.1:5555") as c:
        # No port bound yet: any Origin header is foreign (fail closed).
        r = await c.post(_base(page) + "/sign-out", headers={"Origin": "http://127.0.0.1:5555"})
        assert r.status_code == 403
        page.port = 5555
        r = await c.post(_base(page) + "/sign-out", headers={"Origin": "http://127.0.0.1:5556"})
        assert r.status_code == 403
        r = await c.post(_base(page) + "/sign-out", headers={"Origin": "http://127.0.0.1:5555"})
        assert r.status_code == 200


async def test_our_host_is_served_once_port_is_known(tmp_path):
    page = _make(tmp_path)
    page.port = 5555
    async with _client(page, "http://127.0.0.1:5555") as c:
        assert (await c.get(_base(page))).status_code == 200
        assert (await c.get(_base(page) + "/state")).status_code == 200


async def test_localhost_get_redirects_to_127_0_0_1(tmp_path):
    page = _make(tmp_path)
    page.port = 5555
    async with _client(page, "http://localhost:5555") as c:
        r = await c.get(_base(page) + "/state?x=1")
        assert r.status_code == 307
        assert r.headers["location"] == f"http://127.0.0.1:5555{_base(page)}/state?x=1"
        r = await c.get(_base(page))
        assert r.status_code == 307
        assert r.headers["location"] == f"http://127.0.0.1:5555{_base(page)}"


async def test_localhost_post_does_nothing(tmp_path):
    _save(tmp_path)
    page = _make(tmp_path)
    page.port = 5555
    async with _client(page, "http://localhost:5555") as c:
        r = await c.post(_base(page) + "/sign-out")
    assert r.status_code == 404
    assert FileSessionStore(tmp_path).load("u", "canvas") is not None


@pytest.mark.parametrize(
    "base_url",
    ["http://evil.example:5555", "http://127.0.0.1:5556", "http://localhost:5556",
     "http://127.0.0.1", "http://attacker.localhost:5555"],
)
async def test_foreign_host_is_404_dns_rebinding(tmp_path, base_url):
    _save(tmp_path)
    page = _make(tmp_path)
    page.port = 5555
    async with _client(page, base_url) as c:
        assert (await c.get(_base(page))).status_code == 404
        assert (await c.get(_base(page) + "/state")).status_code == 404
        assert (await c.post(_base(page) + "/sign-out")).status_code == 404
    assert FileSessionStore(tmp_path).load("u", "canvas") is not None


async def test_sign_in_runs_and_state_becomes_ok(tmp_path):
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/sign-in")
        assert r.status_code == 202
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
    assert s["sign_in"]["state"] == "ok"
    assert s["canvas"]["state"] == "working"


async def test_state_reports_running_while_window_is_open(tmp_path):
    window = FakeWindow()
    window.gate = asyncio.Event()
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await asyncio.sleep(0)
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"]["state"] == "running"
        window.gate.set()
        await page.sign_in_task


async def test_second_sign_in_in_same_process_is_409(tmp_path):
    window = FakeWindow()
    window.gate = asyncio.Event()
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        assert (await c.post(_base(page) + "/sign-in")).status_code == 202
        r = await c.post(_base(page) + "/sign-in")
        assert r.status_code == 409
        assert r.json() == {"error": "in_progress"}
        window.gate.set()
        await page.sign_in_task
    assert window.calls == 1


async def test_lock_held_elsewhere_reports_elsewhere(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    window = FakeWindow()
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"]["state"] == "elsewhere"
        assert "another window" in s["sign_in"]["message"]
        assert window.calls == 0
        # The other copy finishes: its session lands and probes working.
        _save(tmp_path)
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"]["state"] == "ok"


async def test_elsewhere_returns_to_idle_when_lock_is_released(tmp_path):
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    page = _make(tmp_path)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        (tmp_path / "sign-in.lock").unlink()
        s = (await c.get(_base(page) + "/state")).json()
    assert s["sign_in"]["state"] == "idle"


async def test_cancelled_sign_in_reports_error_and_allows_retry(tmp_path):
    window = FakeWindow(raises=LoginCancelled("Sign-in cancelled."))
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"] == {"state": "error", "message": "Sign-in cancelled."}
        window.raises = None
        assert (await c.post(_base(page) + "/sign-in")).status_code == 202
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
    assert s["sign_in"]["state"] == "ok"
    assert window.calls == 2


async def test_unexpected_error_shows_generic_message(tmp_path):
    window = FakeWindow(raises=RuntimeError("playwright exploded at /secret/path"))
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
    assert s["sign_in"] == {
        "state": "error",
        "message": "Something went wrong signing in. Try again.",
    }


async def test_missing_browser_shows_its_own_message(tmp_path):
    from ubc_mcp.auth.errors import BrowserMissing

    message = "Couldn't get a browser to sign in with. Check your internet connection and try again, or install Google Chrome."
    page = _make(tmp_path, window=FakeWindow(raises=BrowserMissing(message)))
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
    assert s["sign_in"] == {"state": "error", "message": message}


class DownloadingWindow(FakeWindow):
    """Reports a first-time browser download, then waits on its gate."""

    on_event = None

    async def run(self, target, profile_dir, timeout):
        self.on_event("downloading")
        await self.gate.wait()
        self.on_event("opened")
        await self.opened_gate.wait()
        return self.state


async def test_browser_download_is_shown_while_it_runs(tmp_path):
    from ubc_mcp.status.page import DOWNLOADING_MESSAGE, RUNNING_MESSAGE

    window = DownloadingWindow()
    window.gate, window.opened_gate = asyncio.Event(), asyncio.Event()
    page = _make(tmp_path, window=window)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await asyncio.sleep(0)
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"] == {"state": "downloading", "message": DOWNLOADING_MESSAGE}
        window.gate.set()
        await asyncio.sleep(0)
        s = (await c.get(_base(page) + "/state")).json()
        assert s["sign_in"] == {"state": "running", "message": RUNNING_MESSAGE}
        window.opened_gate.set()
        await page.sign_in_task


async def test_sign_in_busy_without_starting_the_server(tmp_path):
    window = FakeWindow()
    window.gate = asyncio.Event()
    page = _make(tmp_path, window=window)
    assert page.sign_in_busy() is False
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        assert page.sign_in_busy() is True
        window.gate.set()
        await page.sign_in_task
    assert page.sign_in_busy() is False
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))
    assert page.sign_in_busy() is True
    assert page.port is None and page._server is None


async def test_sign_out_keeps_device_record(tmp_path):
    _save(tmp_path)
    _save(tmp_path, "piazza")
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=10)))
    page = _make(tmp_path)
    async with _client(page) as c:
        assert (await c.post(_base(page) + "/sign-out")).status_code == 200
    store = FileSessionStore(tmp_path)
    assert store.load("u", "canvas") is None and store.load("u", "piazza") is None
    assert load_device(tmp_path).duo_trust_expires_at is not None


async def test_forget_device_removes_it(tmp_path):
    _save(tmp_path)
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=10)))
    (tmp_path / "browser-profile").mkdir()
    page = _make(tmp_path)
    async with _client(page) as c:
        assert (await c.post(_base(page) + "/forget-device")).status_code == 200
    assert FileSessionStore(tmp_path).load("u", "canvas") is None
    assert load_device(tmp_path).duo_trust_expires_at is None
    assert not (tmp_path / "browser-profile").exists()


async def test_enable_user_scope_writes_entry(tmp_path):
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/enable-user-scope")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "message": "Done. Restart Claude Code to use it in every project."}
    assert "ubc" in json.loads((tmp_path / "claude.json").read_text())["mcpServers"]


async def test_enable_user_scope_conflict_is_409(tmp_path, monkeypatch):
    def boom(path, entry):
        raise ConfigChanged("changed")

    monkeypatch.setattr("ubc_mcp.status.page.enable_user_scope", boom)
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/enable-user-scope")
    assert r.status_code == 409
    assert r.json() == {"message": "Claude Code's settings changed while saving. Try again."}


@pytest.mark.parametrize("exc", [ValueError("bad"), RecursionError(), OSError("ro")])
async def test_enable_user_scope_bad_config_is_500(tmp_path, monkeypatch, exc):
    def boom(path, entry):
        raise exc

    monkeypatch.setattr("ubc_mcp.status.page.enable_user_scope", boom)
    page = _make(tmp_path)
    async with _client(page) as c:
        r = await c.post(_base(page) + "/enable-user-scope")
    assert r.status_code == 500
    assert r.json() == {"message": "Couldn't update Claude Code's settings."}


async def test_enable_user_scope_malformed_file_is_500(tmp_path):
    page = _make(tmp_path)
    (tmp_path / "claude.json").write_text("{nope")
    async with _client(page) as c:
        r = await c.post(_base(page) + "/enable-user-scope")
    assert r.status_code == 500


async def test_state_caches_canvas_probe_for_30s_and_sign_out_invalidates(tmp_path):
    _save(tmp_path)
    probe, clock = Probe(True), Clock()
    page = _make(tmp_path, probe=probe, clock=clock)
    async with _client(page) as c:
        await c.get(_base(page) + "/state")
        clock.t = 29
        await c.get(_base(page) + "/state")
        assert probe.calls == 1
        clock.t = 31
        await c.get(_base(page) + "/state")
        assert probe.calls == 2
        await c.post(_base(page) + "/sign-out")
        _save(tmp_path)
        s = (await c.get(_base(page) + "/state")).json()
        assert probe.calls == 3
        assert s["canvas"]["state"] == "working"


async def test_unreachable_canvas_is_reported_and_cached(tmp_path):
    _save(tmp_path)
    probe, clock = Probe(ServiceUnreachable("Can't reach Canvas right now.")), Clock()
    page = _make(tmp_path, probe=probe, clock=clock)
    async with _client(page) as c:
        s = (await c.get(_base(page) + "/state")).json()
        assert s["canvas"]["state"] == "unreachable"
        assert s["piazza"]["state"] == "needs_canvas"
        clock.t = 29
        s = (await c.get(_base(page) + "/state")).json()
        assert s["canvas"]["state"] == "unreachable"
        assert probe.calls == 1
        clock.t = 31
        probe.result = True
        s = (await c.get(_base(page) + "/state")).json()
        assert s["canvas"]["state"] == "working"
        assert probe.calls == 2


def test_page_html_renders_unreachable_as_a_warning():
    from importlib.resources import files

    html = (files("ubc_mcp.status") / "page.html").read_text(encoding="utf-8")
    assert "c.state === 'unreachable'" in html
    assert "set('canvas', \"Can't reach Canvas\", 'warn'" in html


async def test_finished_sign_in_invalidates_probe_cache(tmp_path):
    _save(tmp_path)
    probe = Probe(False)
    page = _make(tmp_path, probe=probe)
    async with _client(page) as c:
        s = (await c.get(_base(page) + "/state")).json()
        assert s["canvas"]["state"] == "expired"
        probe.result = True
        await c.post(_base(page) + "/sign-in")
        await page.sign_in_task
        s = (await c.get(_base(page) + "/state")).json()
    assert s["canvas"]["state"] == "working"


async def test_state_never_contains_cookie_values(tmp_path):
    _save(tmp_path)
    _save(tmp_path, "piazza")
    page = _make(tmp_path)
    async with _client(page) as c:
        await c.post(_base(page) + "/sign-in")
        await page.sign_in_task
        r = await c.get(_base(page) + "/state")
        html = await c.get(_base(page))
    assert SECRET not in r.text and SECRET not in html.text
    assert "storage_state" not in r.text and "cookies" not in r.text


async def test_open_throttles_to_once_per_300s(tmp_path):
    clock = Clock()
    page = _make(tmp_path, clock=clock)
    try:
        url = await page.open(force=False)
        assert url.startswith("http://127.0.0.1:") and url.endswith(_base(page))
        clock.t = 10
        await page.open(force=False)
        assert len(page.opened) == 1
        clock.t = 301
        await page.open(force=False)
        assert len(page.opened) == 2
    finally:
        await page.aclose()


async def test_open_reopens_after_a_sign_in_finished(tmp_path):
    clock = Clock()
    page = _make(tmp_path, clock=clock)
    try:
        await page.open(force=False)
        async with _client(page, f"http://127.0.0.1:{page.port}") as c:
            await c.post(_base(page) + "/sign-in")
            await page.sign_in_task
        clock.t = 5
        await page.open(force=False)
        assert len(page.opened) == 2
        clock.t = 6
        await page.open(force=False)
        assert len(page.opened) == 2
    finally:
        await page.aclose()


async def test_open_force_always_opens(tmp_path):
    page = _make(tmp_path)
    try:
        await page.open(force=False)
        await page.open(force=True)
        await page.open(force=True)
        assert len(page.opened) == 3
    finally:
        await page.aclose()


async def test_served_page_is_reachable_and_other_paths_404(tmp_path):
    page = _make(tmp_path)
    try:
        url = await page.url()
        assert url == await page.url()  # started once
        async with httpx.AsyncClient() as c:
            assert (await c.get(url)).status_code == 200
            root = url.split("/status/")[0]
            assert (await c.get(root + "/")).status_code == 404
            r = await c.post(url + "/sign-out", headers={"Origin": root})
            assert r.status_code == 200
    finally:
        await page.aclose()


async def test_concurrent_unforced_opens_open_the_browser_once(tmp_path):
    import threading

    release = threading.Event()
    opened = []

    def slow_open(url):
        opened.append(url)
        release.wait(5)
        return True

    page = _make(tmp_path)
    page._open_browser = slow_open
    try:
        await page.url()
        first = asyncio.create_task(page.open(force=False))
        await asyncio.sleep(0.05)  # first is now inside the browser-open thread
        await page.open(force=False)
        release.set()
        await first
        assert len(opened) == 1
    finally:
        release.set()
        await page.aclose()


async def test_failed_browser_open_does_not_count_as_opened(tmp_path):
    clock = Clock()
    page = _make(tmp_path, clock=clock)
    results = [False, True]
    calls = []

    def flaky(url):
        calls.append(url)
        return results.pop(0)

    page._open_browser = flaky
    try:
        await page.open(force=False)
        clock.t = 1
        await page.open(force=False)  # the first never opened: try again
        assert len(calls) == 2
        clock.t = 2
        await page.open(force=False)  # this one counted: throttled now
        assert len(calls) == 2
    finally:
        await page.aclose()


async def test_failed_browser_open_keeps_finished_since_open(tmp_path):
    clock = Clock()
    page = _make(tmp_path, clock=clock)
    try:
        await page.open(force=False)
        page._finished_since_open = True
        page._open_browser = lambda url: False
        clock.t = 1
        await page.open(force=False)
        assert page._finished_since_open is True
        assert page._last_open == 0.0
    finally:
        await page.aclose()


class _ExitingServer:
    """Stands in for uvicorn.Server failing to bind: uvicorn calls
    sys.exit(1) inside serve()."""

    def __init__(self, config):
        self.config, self.started, self.should_exit = config, False, False

    async def serve(self):
        raise SystemExit(1)


class _ReturningServer(_ExitingServer):
    async def serve(self):
        return None  # gave up without ever starting


@pytest.mark.parametrize("fake", [_ExitingServer, _ReturningServer])
async def test_server_startup_failure_is_a_message_and_can_retry(tmp_path, monkeypatch, fake):
    import uvicorn

    from ubc_mcp.auth.errors import UbcAuthError

    page = _make(tmp_path)
    real = uvicorn.Server
    monkeypatch.setattr(uvicorn, "Server", fake)
    with pytest.raises(UbcAuthError) as info:
        await asyncio.wait_for(page.url(), timeout=5)
    assert str(info.value) == "Couldn't start the UBC status page."
    assert page._server is None and page._serve_task is None and page.port is None
    monkeypatch.setattr(uvicorn, "Server", real)
    try:
        url = await page.url()
        assert url.startswith("http://127.0.0.1:")
    finally:
        await page.aclose()
