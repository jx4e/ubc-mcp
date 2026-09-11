import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import CredentialsRejected, DuoNotApproved, LoginCancelled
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


def _session_with_cookies(user="jake"):
    return Session(
        user_id=user,
        service="canvas",
        storage_state={
            "cookies": [
                {"name": "canvas_session", "value": "canvas-secret",
                 "domain": "canvas.ubc.ca", "path": "/", "expires": -1},
                {"name": "idp_session", "value": "idp-secret",
                 "domain": "authentication.ubc.ca", "path": "/", "expires": -1},
            ],
            "origins": [],
        },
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


async def test_probe_sends_the_canvas_cookie_but_not_the_idp_cookie():
    """Every _session() elsewhere in this file has cookies: [], so an empty
    cookie jar would pass all the probe tests above just as well as a
    correctly scoped one. This test actually inspects what left the wire."""
    captured = {}

    def handler(request):
        assert str(request.url) == CANVAS.session_probe
        captured["cookie_header"] = request.headers.get("cookie", "")
        return httpx.Response(200, json={"id": 1})

    async with _client(handler) as c:
        result = await probe_session(_session_with_cookies(), CANVAS, client=c)

    assert result is True
    cookie_header = captured["cookie_header"]
    assert "canvas_session=canvas-secret" in cookie_header
    assert "idp_session" not in cookie_header


class FakeRunner:
    """Stands in for Playwright. Replays a scripted outcome and records how
    many browser launches happened."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.launches = 0
        self.seeded_states = []
        self.creds_used = []

    async def run(self, target, creds, report, storage_state):
        self.launches += 1
        self.seeded_states.append(storage_state)
        self.creds_used.append(creds)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeHandle:
    def __init__(self, creds, cancelled=False):
        self._creds = creds
        self._cancelled = cancelled
        self.statuses = []
        self.reprompted = []
        self.finished = None
        self.closed = False

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"

    async def await_credentials(self):
        if self._cancelled:
            raise LoginCancelled("This sign-in link expired before it was used.")
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def reprompt(self, msg):
        self.reprompted.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    async def aclose(self):
        self.closed = True


class ReportingRunner:
    """Like FakeRunner, but awaits report(...) one or more times before
    resolving — exercising ensure_session's lazy status-handle: opened only
    once something needs to be shown, opened at most once, and closed
    whichever way the login ends."""

    def __init__(self, outcome, messages=("Push sent",)):
        self._outcome = outcome
        self._messages = messages
        self.launches = 0

    async def run(self, target, creds, report, storage_state):
        self.launches += 1
        if report is not None:
            for msg in self._messages:
                await report(msg)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class FakeSurface:
    def __init__(self, creds, cancelled=False):
        self._creds = creds
        self._cancelled = cancelled
        self.opened = []
        self.handles = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        h = FakeHandle(self._creds, cancelled=self._cancelled)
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
        credentials=FileCredentialProvider(FileCredentialStore(tmp_path)),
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
        credentials=FileCredentialProvider(creds_store),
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
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )
    assert runner.launches == 2
    assert surface.opened == [True]          # asked exactly once
    assert surface.handles[0].statuses[0] == (
        "CWL rejected your saved password. Enter your current one."
    )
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
            credentials=FileCredentialProvider(creds_store),
            surface=surface,
            browser=runner,
        )
    assert runner.launches == 2                     # exactly one retry
    assert surface.opened == [True]                  # one page for both asks
    handle = surface.handles[0]
    assert handle.reprompted == ["CWL rejected that username or password. Try again."]
    assert handle.finished == (False, "nope")
    assert handle.closed is True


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
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )
    assert runner.seeded_states == [old.storage_state]


async def test_env_password_rejection_does_not_destroy_the_file_password(tmp_path, monkeypatch):
    """End-to-end reproduction of the reviewer's Important-1 repro: a wrong
    UBC_CWL_PASSWORD must not cause the untried, good file password to be
    forgotten, even though the retry (with the same wrong env value, since
    nothing clears the environment) still fails and never asks the human."""
    from ubc_mcp.auth.providers import ChainCredentialProvider, EnvCredentialProvider

    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "WRONG-ENV-PASSWORD")
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "good-file-password"))
    runner = FakeRunner([CredentialsRejected("nope"), CredentialsRejected("nope")])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("should", "not-be-used"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(creds_store),
    ])

    with pytest.raises(CredentialsRejected):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=chain,
            surface=surface,
            browser=runner,
        )

    assert runner.launches == 2
    assert [c.password for c in runner.creds_used] == [
        "WRONG-ENV-PASSWORD", "WRONG-ENV-PASSWORD",
    ]
    assert surface.opened == []  # the human is never asked; env keeps winning
    assert creds_store.read("jake") == Credentials("jakeg", "good-file-password")


async def _no_sleep(_seconds):
    return None


async def test_status_handle_opens_once_on_first_report_and_marks_success(tmp_path, monkeypatch):
    """The most intricate code on the branch — lazy open-on-first-report,
    then the success done(True) path — had zero coverage before this: every
    other test's `report` is passed to FakeRunner.run and never called, so
    `handle` stayed None throughout."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    good_state = {"cookies": [], "origins": []}
    runner = ReportingRunner(
        good_state, messages=("Push sent", "Approved. Remembering this device.")
    )
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("a", "b"))

    got = await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )

    assert surface.opened == [False]  # opened once, and never asked for a password
    assert len(surface.handles) == 1
    handle = surface.handles[0]
    assert handle.statuses == ["Push sent", "Approved. Remembering this device."]
    assert handle.finished == (True, "Signed in. You can close this tab.")
    assert handle.closed is True
    assert got.storage_state == good_state


async def test_status_handle_never_opened_for_a_fully_silent_login(tmp_path, monkeypatch):
    """A fully silent re-login (valid Duo trust, no push needed) must never
    flash a page: report() is never called, so the surface must never open."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    good_state = {"cookies": [], "origins": []}
    runner = ReportingRunner(good_state, messages=())  # never calls report
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("a", "b"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )

    assert surface.opened == []
    assert surface.handles == []


async def test_status_handle_marks_failure_and_closes_when_runner_raises(tmp_path, monkeypatch):
    """The guarded done(False, ...) path: a UbcAuthError raised after a
    status page was already opened must still report the failure to the
    page (rather than blow up trying) and must still close the handle."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    failure = DuoNotApproved(
        "The Duo push was not approved in time. Check your phone and try again."
    )
    runner = ReportingRunner(failure)
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("a", "b"))

    with pytest.raises(DuoNotApproved):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=FileCredentialProvider(creds_store),
            surface=surface,
            browser=runner,
        )

    assert len(surface.handles) == 1
    handle = surface.handles[0]
    assert handle.finished == (False, str(failure))
    assert handle.closed is True


async def test_duo_progress_lands_on_the_password_page(tmp_path, monkeypatch):
    """The whole point of one page per sign-in: the human types a password,
    and the Duo status then appears on that same page rather than on a
    second page nobody was told about."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)  # empty: the human is asked
    good_state = {"cookies": [], "origins": []}
    runner = ReportingRunner(good_state, messages=("Push sent",))
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("jakeg", "typed"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )

    assert surface.opened == [True]
    assert len(surface.handles) == 1
    handle = surface.handles[0]
    assert handle.statuses == ["Push sent"]
    assert handle.finished == (True, "Signed in. You can close this tab.")
    assert handle.closed is True


async def test_password_page_is_finished_and_closed_after_a_silent_duo(tmp_path, monkeypatch):
    """Duo trust still valid after a fresh password: nothing is reported,
    but the page the human typed on must still be told it worked and then
    closed — the provider no longer does either."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    runner = FakeRunner([{"cookies": [], "origins": []}])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("jakeg", "typed"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store),
        surface=surface,
        browser=runner,
    )

    assert surface.opened == [True]
    handle = surface.handles[0]
    assert handle.finished == (True, "Signed in. You can close this tab.")
    assert handle.closed is True


async def test_password_page_shows_the_failure_when_login_fails(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    failure = DuoNotApproved("The Duo push was not approved in time.")
    runner = FakeRunner([failure])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("jakeg", "typed"))

    with pytest.raises(DuoNotApproved):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=FileCredentialProvider(creds_store),
            surface=surface,
            browser=runner,
        )

    handle = surface.handles[0]
    assert handle.finished == (False, str(failure))
    assert handle.closed is True


async def test_cancelled_password_prompt_propagates_and_closes_the_page(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    runner = FakeRunner([])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    monkeypatch.setattr("ubc_mcp.auth.flow.asyncio.sleep", _no_sleep)
    surface = FakeSurface(Credentials("jakeg", "typed"), cancelled=True)

    with pytest.raises(LoginCancelled):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=FileCredentialProvider(creds_store),
            surface=surface,
            browser=runner,
        )

    assert runner.launches == 0
    assert surface.handles[0].closed is True
    assert creds_store.read("jake") is None
