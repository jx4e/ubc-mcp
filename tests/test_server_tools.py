from datetime import UTC, datetime, timedelta

import pytest

import ubc_mcp.server as server_module
from ubc_mcp.auth.errors import DuoNotApproved, ServiceUnreachable, SignInRequired
from ubc_mcp.auth.manual import Device, load_device, save_device
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import FileSessionStore, remove_legacy_credentials
from ubc_mcp.server import (
    SIGN_IN_EXPIRED,
    SIGN_IN_NEVER,
    auth_status,
    logout,
    sign_in_message,
    ubc_login,
    ubc_logout,
    ubc_status,
)
from ubc_mcp.status.installs import Installs

URL = "http://127.0.0.1:9/status/tok"


class FakePage:
    def __init__(self):
        self.opens = []

    async def open(self, *, force):
        self.opens.append(force)
        return URL


@pytest.fixture
def page(monkeypatch):
    fake = FakePage()
    monkeypatch.setattr("ubc_mcp.server._status_page", lambda: fake)
    return fake


def _installs():
    return Installs(desktop="no", code="no")


def _session(cookies=()):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state={"cookies": list(cookies), "origins": []},
        created_at=datetime.now(UTC),
    )


async def test_auth_status_reports_never_logged_in(tmp_path):
    out = await auth_status(
        user_id="jake", sessions=FileSessionStore(tmp_path), root=tmp_path,
        installs=_installs,
    )
    assert "not signed in" in out.lower()


async def test_auth_status_reports_duo_trust_days(tmp_path):
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=12, hours=1)))
    out = await auth_status(
        user_id="jake", sessions=FileSessionStore(tmp_path), root=tmp_path,
        installs=_installs,
    )
    assert "12 more days" in out


async def test_auth_status_never_leaks_a_cookie_value(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session([{"name": "canvas_session", "value": "SUPERSECRET",
                             "domain": "canvas.ubc.ca", "path": "/", "expires": -1}]))

    async def ok(*a, **k):
        return True

    monkeypatch.setattr("ubc_mcp.status.snapshot.probe_session", ok)
    out = await auth_status(
        user_id="jake", sessions=sessions, root=tmp_path, installs=_installs
    )
    assert "SUPERSECRET" not in out


async def test_logout_deletes_the_session(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    out = await logout("canvas", False, user_id="jake", sessions=sessions, root=tmp_path)
    assert sessions.load("jake", "canvas") is None
    assert "canvas" in out


async def test_logout_all_services(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    await logout(None, False, user_id="jake", sessions=sessions, root=tmp_path)
    assert sessions.load("jake", "canvas") is None


async def test_logout_forget_device_removes_device_record(tmp_path):
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    (tmp_path / "browser-profile").mkdir()
    out = await logout(
        "canvas", True, user_id="jake", sessions=FileSessionStore(tmp_path), root=tmp_path
    )
    assert load_device(tmp_path).duo_trust_expires_at is None
    assert not (tmp_path / "browser-profile").exists()
    assert "Duo will ask next time" in out


async def test_logout_forget_device_refuses_while_signing_in_elsewhere(tmp_path):
    import os

    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    (tmp_path / "browser-profile").mkdir()
    (tmp_path / "sign-in.lock").write_text(str(os.getppid()))  # a live other process
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    out = await logout(None, True, user_id="jake", sessions=sessions, root=tmp_path)
    assert out == "A sign-in is in progress. Finish or close it, then try again."
    assert (tmp_path / "browser-profile").exists()
    assert load_device(tmp_path).duo_trust_expires_at is not None
    assert sessions.load("jake", "canvas") is not None


async def test_logout_forget_device_refuses_while_page_is_signing_in(tmp_path, monkeypatch):
    class BusyPage:
        def sign_in_busy(self):
            return True

        async def url(self):  # must not be needed: no server just to check
            raise AssertionError("started the status page")

    monkeypatch.setattr("ubc_mcp.server._page", BusyPage())
    (tmp_path / "browser-profile").mkdir()
    out = await logout(None, True, user_id="jake", sessions=FileSessionStore(tmp_path),
                       root=tmp_path)
    assert out == "A sign-in is in progress. Finish or close it, then try again."
    assert (tmp_path / "browser-profile").exists()


async def test_logout_without_forget_device_keeps_it(tmp_path):
    save_device(tmp_path, Device(datetime.now(UTC) + timedelta(days=5)))
    await logout("canvas", False, user_id="jake", sessions=FileSessionStore(tmp_path), root=tmp_path)
    assert load_device(tmp_path).duo_trust_expires_at is not None


# --- sign-in messages and the status page ---


async def test_sign_in_message_never_and_expired(page):
    assert await sign_in_message(SignInRequired("x", never=True)) == SIGN_IN_NEVER.format(url=URL)
    assert await sign_in_message(SignInRequired("x")) == SIGN_IN_EXPIRED.format(url=URL)
    assert page.opens == [False, False]


async def test_ubc_status_opens_page_forced_and_returns_summary(page, monkeypatch, tmp_path):
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: FileSessionStore(tmp_path))
    monkeypatch.setattr("ubc_mcp.server.default_root", lambda: tmp_path)
    monkeypatch.setattr("ubc_mcp.server._installs", _installs)
    out = await ubc_status()
    assert page.opens == [True]
    assert "not signed in" in out.lower()
    assert out.endswith("\n\nStatus page: " + URL)


async def test_ubc_login_already_signed_in(page, monkeypatch, tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session())
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: store)

    async def ok(*a, **k):
        return True

    monkeypatch.setattr("ubc_mcp.server.probe_session", ok)
    assert await ubc_login(service="canvas") == "Already signed in to canvas."
    assert page.opens == []


async def test_ubc_login_without_session_opens_page(page, monkeypatch, tmp_path):
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: FileSessionStore(tmp_path))
    out = await ubc_login(service="canvas")
    assert page.opens == [True]
    assert out.endswith(URL) and "Sign in with CWL" in out


async def test_ubc_login_unknown_service_returns_message_without_raising():
    out = await ubc_login(service="not_a_real_service")
    assert "Unknown service" in out
    assert "not_a_real_service" in out


async def test_ubc_login_reports_ubcautherror_as_its_message(monkeypatch):
    async def boom(*args, **kwargs):
        raise DuoNotApproved("Duo push was denied.")

    monkeypatch.setattr(server_module, "login", boom)
    assert await ubc_login(service="canvas") == "Duo push was denied."


async def test_ubc_login_does_not_swallow_an_unrelated_keyerror(monkeypatch):
    async def boom(*args, **kwargs):
        raise KeyError("some_unrelated_key")

    monkeypatch.setattr(server_module, "login", boom)
    with pytest.raises(KeyError):
        await ubc_login(service="canvas")


async def test_canvas_tool_returns_expired_message_with_link_and_opens_page(page, monkeypatch, tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session())
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: store)

    async def dead(*a, **k):
        return False

    monkeypatch.setattr("ubc_mcp.server.probe_session", dead)
    out = await server_module.ubc_canvas_courses()
    assert out == SIGN_IN_EXPIRED.format(url=URL)
    assert page.opens == [False]


async def test_canvas_tool_when_offline_says_so_and_does_not_open_page(page, monkeypatch, tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session())
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: store)

    async def offline(*a, **k):
        raise ServiceUnreachable("Can't reach Canvas right now. Check your connection and try again.")

    monkeypatch.setattr("ubc_mcp.server.probe_session", offline)
    out = await server_module.ubc_canvas_courses()
    assert out == "Can't reach Canvas right now. Check your connection and try again."
    assert page.opens == []
    assert store.load("jake", "canvas") is not None  # not treated as expired
    with pytest.raises(ServiceUnreachable):
        await server_module.with_canvas(lambda c: None, user_id="jake")


async def test_auth_status_when_offline_reports_unreachable(tmp_path, monkeypatch):
    store = FileSessionStore(tmp_path)
    store.save(_session())

    async def offline(*a, **k):
        raise ServiceUnreachable("offline")

    monkeypatch.setattr("ubc_mcp.status.snapshot.probe_session", offline)
    out = await auth_status(user_id="jake", sessions=store, root=tmp_path, installs=_installs)
    assert "Canvas: can't reach Canvas right now" in out


async def test_whats_due_without_session_returns_never_message(page, monkeypatch, tmp_path):
    monkeypatch.setattr("ubc_mcp.server._default_sessions", lambda: FileSessionStore(tmp_path))
    out = await server_module.ubc_whats_due()
    assert out == SIGN_IN_NEVER.format(url=URL)


# --- startup cleanup ---


def test_remove_legacy_credentials_deletes_file(tmp_path):
    (tmp_path / "credentials.json").write_text("{}")
    assert remove_legacy_credentials(tmp_path) is True
    assert not (tmp_path / "credentials.json").exists()


def test_remove_legacy_credentials_noop_when_absent(tmp_path):
    assert remove_legacy_credentials(tmp_path) is False


def test_remove_legacy_credentials_never_raises_on_a_directory(tmp_path):
    (tmp_path / "credentials.json").mkdir()
    (tmp_path / "credentials.json" / "x").write_text("{}")
    assert remove_legacy_credentials(tmp_path) is False
    assert (tmp_path / "credentials.json").is_dir()


# --- ubc_logout: the registered tool's own validation ---


async def test_ubc_logout_unknown_service_returns_message_and_deletes_nothing(monkeypatch):
    calls = []

    async def fake_logout(*args, **kwargs):
        calls.append((args, kwargs))
        return "should not be reached"

    monkeypatch.setattr(server_module, "logout", fake_logout)
    out = await ubc_logout(service="not_a_real_service")
    assert "Unknown service" in out
    assert "not_a_real_service" in out
    assert calls == []


async def test_lifespan_closes_the_status_page(monkeypatch):
    closed = []

    class Page:
        async def aclose(self):
            closed.append(True)

    monkeypatch.setattr("ubc_mcp.server._page", Page())
    async with server_module._lifespan(None):
        assert closed == []
    assert closed == [True]
