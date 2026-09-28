import pytest

from ubc_mcp.auth.errors import CredentialsRejected
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.setup_login import MAX_ATTEMPTS, setup

STATE = {"cookies": [{"name": "c", "value": "v", "domain": "canvas.ubc.ca",
                      "path": "/", "expires": -1}], "origins": []}


class FakeBrowser:
    def __init__(self, reject=0):
        self.reject = reject
        self.calls = []

    async def run(self, target, creds, report, storage_state):
        self.calls.append((creds, storage_state))
        if len(self.calls) <= self.reject:
            raise CredentialsRejected("CWL rejected that username or password.")
        await report("Approve the Duo push on your phone.")
        return STATE


def _prompts(*creds):
    seen = []
    queue = list(creds)

    def prompt(default_username):
        seen.append(default_username)
        return queue.pop(0)

    return prompt, seen


def _stores(tmp_path):
    return FileSessionStore(tmp_path), FileCredentialStore(tmp_path)


async def test_verified_setup_saves_credentials_and_session(tmp_path):
    sessions, creds = _stores(tmp_path)
    prompt, _ = _prompts(Credentials("jake", "pw"))
    messages = []
    await setup("jake", "canvas", verify=True, prompt=prompt, sessions=sessions,
                credentials=creds, browser=FakeBrowser(), say=messages.append)
    assert creds.read("jake") == Credentials("jake", "pw")
    assert sessions.load("jake", "canvas").storage_state == STATE
    assert "Approve the Duo push on your phone." in messages


async def test_rejected_password_reprompts_with_username_prefilled(tmp_path):
    sessions, creds = _stores(tmp_path)
    prompt, seen = _prompts(Credentials("jake", "wrong"), Credentials("jake", "right"))
    await setup("jake", "canvas", verify=True, prompt=prompt, sessions=sessions,
                credentials=creds, browser=FakeBrowser(reject=1), say=lambda m: None)
    assert creds.read("jake").password == "right"
    assert seen == [None, "jake"]


async def test_repeated_rejection_saves_nothing_and_keeps_old_password(tmp_path):
    sessions, creds = _stores(tmp_path)
    creds.write("jake", Credentials("jake", "old"))
    prompt, seen = _prompts(*[Credentials("jake", "bad")] * MAX_ATTEMPTS)
    with pytest.raises(CredentialsRejected):
        await setup("jake", "canvas", verify=True, prompt=prompt, sessions=sessions,
                    credentials=creds, browser=FakeBrowser(reject=MAX_ATTEMPTS),
                    say=lambda m: None)
    assert creds.read("jake").password == "old"
    assert sessions.load("jake", "canvas") is None
    assert seen[0] == "jake"  # the stored username is offered as the default


async def test_existing_session_seeds_the_browser(tmp_path):
    from datetime import UTC, datetime
    from ubc_mcp.auth.session import Session

    sessions, creds = _stores(tmp_path)
    sessions.save(Session(user_id="jake", service="canvas", storage_state=STATE,
                          created_at=datetime.now(UTC)))
    browser = FakeBrowser()
    prompt, _ = _prompts(Credentials("jake", "pw"))
    await setup("jake", "canvas", verify=True, prompt=prompt, sessions=sessions,
                credentials=creds, browser=browser, say=lambda m: None)
    assert browser.calls[0][1] == STATE


async def test_no_verify_saves_without_signing_in(tmp_path):
    sessions, creds = _stores(tmp_path)
    browser = FakeBrowser()
    prompt, _ = _prompts(Credentials("jake", "pw"))
    await setup("jake", "canvas", verify=False, prompt=prompt, sessions=sessions,
                credentials=creds, browser=browser, say=lambda m: None)
    assert creds.read("jake") == Credentials("jake", "pw")
    assert browser.calls == []
    assert sessions.load("jake", "canvas") is None
