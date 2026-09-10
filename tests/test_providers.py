import pytest

from ubc_mcp.auth.errors import CredentialsUnavailable, LoginCancelled
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
    PromptCredentialProvider,
)
from ubc_mcp.auth.stores import Credentials, FileCredentialStore


class FakeAsk:
    """Stands in for the flow's ask-a-human callback: counts how often a
    provider actually turned to the human, and what it got back."""

    def __init__(self, creds, cancelled=False):
        self._creds = creds
        self._cancelled = cancelled
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        if self._cancelled:
            raise LoginCancelled("closed")
        return self._creds


def _never():
    return FakeAsk(Credentials("should", "not-be-used"))


async def test_env_provider_reads_env_without_asking(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    ask = _never()
    got = await EnvCredentialProvider().provide("jake", "login", ask)
    assert got == Credentials("jakeg", "hunter2")
    assert ask.calls == 0


async def test_env_provider_unavailable_when_unset(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login", _never())


async def test_env_provider_unavailable_when_only_username_set(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login", _never())


async def test_env_provider_forget_is_a_noop(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    p = EnvCredentialProvider()
    await p.forget("jake")
    assert await p.provide("jake", "login", _never()) == Credentials("jakeg", "hunter2")


async def test_file_provider_returns_stored_without_asking(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "hunter2"))
    ask = _never()
    got = await FileCredentialProvider(store).provide("jake", "login", ask)
    assert got == Credentials("jakeg", "hunter2")
    assert ask.calls == 0


async def test_file_provider_asks_and_persists_on_miss(tmp_path):
    store = FileCredentialStore(tmp_path)
    ask = FakeAsk(Credentials("jakeg", "hunter2"))
    got = await FileCredentialProvider(store).provide("jake", "login", ask)
    assert got == Credentials("jakeg", "hunter2")
    assert ask.calls == 1
    assert store.read("jake") == Credentials("jakeg", "hunter2")


async def test_file_provider_forget_deletes_stored(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "old"))
    await FileCredentialProvider(store).forget("jake")
    assert store.read("jake") is None


async def test_file_provider_does_not_persist_on_cancellation(tmp_path):
    store = FileCredentialStore(tmp_path)
    with pytest.raises(LoginCancelled):
        await FileCredentialProvider(store).provide(
            "jake", "login", FakeAsk(Credentials("a", "b"), cancelled=True)
        )
    assert store.read("jake") is None


async def test_prompt_provider_asks_every_time_and_never_persists(tmp_path):
    ask = FakeAsk(Credentials("jakeg", "hunter2"))
    provider = PromptCredentialProvider()
    assert await provider.provide("jake", "login", ask) == Credentials("jakeg", "hunter2")
    assert await provider.provide("jake", "login", ask) == Credentials("jakeg", "hunter2")
    assert ask.calls == 2
    assert not (tmp_path / "credentials.json").exists()


async def test_chain_prefers_env_over_file(tmp_path, monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "fromenv")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "envpw")
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    assert await chain.provide("jake", "login", _never()) == Credentials("fromenv", "envpw")


async def test_chain_falls_through_to_file_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    assert await chain.provide("jake", "login", _never()) == Credentials("fromfile", "filepw")


async def test_chain_hands_ask_to_the_provider_that_needs_it(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    ask = FakeAsk(Credentials("typed", "byhand"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    assert await chain.provide("jake", "login", ask) == Credentials("typed", "byhand")
    assert ask.calls == 1


async def test_chain_raises_when_every_provider_is_unavailable(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    chain = ChainCredentialProvider([EnvCredentialProvider()])
    with pytest.raises(CredentialsUnavailable):
        await chain.provide("jake", "login", _never())


async def test_chain_forget_only_forgets_the_provider_that_served(tmp_path, monkeypatch):
    """A rejected env password must not destroy an untried, possibly-good
    file password: forget() should only ever act on whichever provider
    actually served the credential that was just rejected."""
    monkeypatch.setenv("UBC_CWL_USERNAME", "fromenv")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "envpw")
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    await chain.provide("jake", "login", _never())  # env serves
    await chain.forget("jake")
    assert store.read("jake") == Credentials("fromfile", "filepw")


async def test_chain_forget_after_file_served_deletes_it(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    await chain.provide("jake", "login", _never())  # env unavailable, file serves
    await chain.forget("jake")
    assert store.read("jake") is None


async def test_chain_forget_before_anything_served_is_a_noop(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([EnvCredentialProvider(), FileCredentialProvider(store)])
    await chain.forget("jake")  # nothing has been provide()d yet
    assert store.read("jake") == Credentials("fromfile", "filepw")
