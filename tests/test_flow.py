from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import CredentialsRejected
from ubc_mcp.auth.flow import ensure_session, probe_session
from ubc_mcp.auth.providers import FileCredentialProvider
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS


def _session(user="jake"):
    return Session(
        user_id=user,
        service="canvas",
        storage_state={"cookies": [], "origins": []},
        created_at=datetime.now(UTC),
    )


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_probe_true_on_2xx():
    async with _client(lambda r: httpx.Response(200, json={"id": 1})) as c:
        assert await probe_session(_session(), CANVAS, client=c) is True


async def test_probe_false_on_redirect_to_idp():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://authentication.ubc.ca/idp"})

    async with _client(handler) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_false_on_401():
    async with _client(lambda r: httpx.Response(401)) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_false_on_network_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    async with _client(handler) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


class FakeRunner:
    """Stands in for Playwright. Replays a scripted outcome and records how
    many browser launches happened."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.launches = 0
        self.seeded_states = []

    async def run(self, target, creds, report, storage_state):
        self.launches += 1
        self.seeded_states.append(storage_state)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeHandle:
    def __init__(self, creds):
        self._creds = creds
        self.statuses = []
        self.finished = None

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"

    async def await_credentials(self):
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    async def aclose(self):
        pass


class FakeSurface:
    def __init__(self, creds):
        self._creds = creds
        self.opened = []
        self.handles = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        h = FakeHandle(self._creds)
        self.handles.append(h)
        return h


async def test_valid_stored_session_short_circuits(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    runner = FakeRunner([])
    monkeypatch.setattr(
        "ubc_mcp.auth.flow.probe_session",
        lambda *a, **k: _true(),
    )
    surface = FakeSurface(Credentials("a", "b"))
    got = await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(FileCredentialStore(tmp_path), surface),
        surface=surface,
        browser=runner,
    )
    assert got.user_id == "jake"
    assert runner.launches == 0
    assert surface.opened == []


async def _true():
    return True


async def _false():
    return False


async def test_expired_session_triggers_one_browser_login(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    new_state = {"cookies": [{"name": "canvas_session", "value": "x",
                              "domain": "canvas.ubc.ca", "path": "/",
                              "expires": -1}], "origins": []}
    runner = FakeRunner([new_state])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("a", "b"))

    got = await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.launches == 1
    assert got.storage_state == new_state
    assert sessions.load("jake", "canvas").storage_state == new_state


async def test_stale_stored_password_is_forgotten_and_retried_once(tmp_path, monkeypatch):
    """The rotation path: CWL rejects a stored password, so it is deleted and
    the human is asked for a current one exactly once."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "OLD"))
    good_state = {"cookies": [], "origins": []}
    runner = FakeRunner([CredentialsRejected("nope"), good_state])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("jakeg", "NEW"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.launches == 2
    assert surface.opened == [True]          # asked exactly once
    assert creds_store.read("jake") == Credentials("jakeg", "NEW")


async def test_wrong_password_is_retried_once_then_raises(tmp_path, monkeypatch):
    """A wrong password (typed fresh, then persisted by the file provider
    before CWL ever validates it) is retried exactly once — the user is
    asked again inside the same tool call — and only raises if the retry is
    wrong too. It must not loop past that single retry."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    runner = FakeRunner([CredentialsRejected("nope"), CredentialsRejected("nope")])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("jakeg", "WRONG"))

    with pytest.raises(CredentialsRejected):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=FileCredentialProvider(creds_store, surface),
            surface=surface,
            browser=runner,
        )
    assert runner.launches == 2                     # exactly one retry
    assert surface.opened == [True, True]            # initial prompt, then re-prompt


async def test_previous_storage_state_is_seeded_into_the_browser(tmp_path, monkeypatch):
    """The Duo trust cookie only survives if the old state is handed back."""
    sessions = FileSessionStore(tmp_path)
    old = _session()
    sessions.save(old)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    runner = FakeRunner([{"cookies": [], "origins": []}])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("a", "b"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.seeded_states == [old.storage_state]
