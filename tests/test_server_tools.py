from datetime import UTC, datetime, timedelta

import pytest

import ubc_mcp.server as server_module
from ubc_mcp.auth.errors import DuoNotApproved
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.server import auth_status, logout, ubc_login, ubc_logout


def _duo_cookie(days):
    return {
        "name": "browsertrust|DUOXN76|DAOEJJ",
        "value": "x",
        "domain": "api-x.duosecurity.com",
        "path": "/",
        "expires": (datetime.now(UTC) + timedelta(days=days)).timestamp(),
    }


def _session(cookies=()):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state={"cookies": list(cookies), "origins": []},
        created_at=datetime.now(UTC),
    )


async def test_auth_status_reports_never_logged_in(tmp_path):
    out = await auth_status(user_id="jake", sessions=FileSessionStore(tmp_path))
    assert "canvas" in out
    assert "never signed in" in out.lower()


async def test_auth_status_reports_duo_trust_days(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session([_duo_cookie(12)]))
    out = await auth_status(user_id="jake", sessions=sessions)
    assert "12 day" in out or "11 day" in out


async def test_auth_status_never_leaks_a_cookie_value(tmp_path):
    sessions = FileSessionStore(tmp_path)
    s = _session([{"name": "canvas_session", "value": "SUPERSECRET",
                   "domain": "canvas.ubc.ca", "path": "/", "expires": -1}])
    sessions.save(s)
    assert "SUPERSECRET" not in await auth_status(user_id="jake", sessions=sessions)


async def test_logout_deletes_the_session(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    out = await logout("canvas", False, user_id="jake", sessions=sessions, credentials=creds)
    assert sessions.load("jake", "canvas") is None
    assert "canvas" in out


async def test_logout_keeps_password_unless_asked(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    creds.write("jake", Credentials("jakeg", "hunter2"))
    await logout("canvas", False, user_id="jake", sessions=sessions, credentials=creds)
    assert creds.read("jake") is not None


async def test_logout_forget_password_deletes_credentials(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    creds.write("jake", Credentials("jakeg", "hunter2"))
    await logout("canvas", True, user_id="jake", sessions=sessions, credentials=creds)
    assert creds.read("jake") is None


async def test_logout_all_services(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    await logout(None, False, user_id="jake", sessions=sessions, credentials=creds)
    assert sessions.load("jake", "canvas") is None


# --- ubc_login: the registered tool's own error handling ---


async def test_ubc_login_unknown_service_returns_message_without_raising():
    out = await ubc_login(service="not_a_real_service")
    assert "Unknown service" in out
    assert "not_a_real_service" in out


async def test_ubc_login_reports_ubcautherror_as_its_message(monkeypatch):
    async def fake_ensure_session(*args, **kwargs):
        raise DuoNotApproved("Duo push was denied.")

    monkeypatch.setattr(server_module, "ensure_session", fake_ensure_session)
    out = await ubc_login(service="canvas", ctx=None)
    assert out == "Duo push was denied."


async def test_ubc_login_does_not_swallow_an_unrelated_keyerror(monkeypatch):
    """Regression test for the KeyError handler being scoped to the service
    lookup only, not to the whole login flow."""

    async def fake_ensure_session(*args, **kwargs):
        raise KeyError("some_unrelated_key")

    monkeypatch.setattr(server_module, "ensure_session", fake_ensure_session)
    with pytest.raises(KeyError):
        await ubc_login(service="canvas", ctx=None)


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
