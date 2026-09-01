from datetime import UTC, datetime, timedelta

import pytest

from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.server import auth_status, logout


def _duo_cookie(days):
    return {
        "name": "duo_trust",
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
