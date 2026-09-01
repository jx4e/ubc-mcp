import pytest

from ubc_mcp.auth.errors import CredentialsUnavailable
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
    PromptCredentialProvider,
)
from ubc_mcp.auth.stores import Credentials, FileCredentialStore


class FakeHandle:
    def __init__(self, creds):
        self._creds = creds
        self.statuses = []
        self.finished = None

    async def await_credentials(self):
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"


class FakeSurface:
    def __init__(self, creds):
        self._creds = creds
        self.opened = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        return FakeHandle(self._creds)


async def test_env_provider_reads_env(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    got = await EnvCredentialProvider().provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")


async def test_env_provider_unavailable_when_unset(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login")


async def test_env_provider_unavailable_when_only_username_set(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login")


async def test_env_provider_forget_is_a_noop(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    p = EnvCredentialProvider()
    await p.forget("jake")
    assert await p.provide("jake", "login") == Credentials("jakeg", "hunter2")


async def test_file_provider_returns_stored_without_opening_surface(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "hunter2"))
    surface = FakeSurface(Credentials("x", "y"))
    got = await FileCredentialProvider(store, surface).provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")
    assert surface.opened == []


async def test_file_provider_prompts_and_persists_on_miss(tmp_path):
    store = FileCredentialStore(tmp_path)
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    got = await FileCredentialProvider(store, surface).provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")
    assert surface.opened == [True]
    assert store.read("jake") == Credentials("jakeg", "hunter2")


async def test_file_provider_forget_deletes_stored(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "old"))
    provider = FileCredentialProvider(store, FakeSurface(Credentials("a", "b")))
    await provider.forget("jake")
    assert store.read("jake") is None


async def test_prompt_provider_never_persists(tmp_path):
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    provider = PromptCredentialProvider(surface)
    assert await provider.provide("jake", "login") == Credentials("jakeg", "hunter2")
    assert await provider.provide("jake", "login") == Credentials("jakeg", "hunter2")
    assert surface.opened == [True, True]
    assert not (tmp_path / "credentials.json").exists()


async def test_chain_prefers_env_over_file(tmp_path, monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "fromenv")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "envpw")
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    assert await chain.provide("jake", "login") == Credentials("fromenv", "envpw")


async def test_chain_falls_through_to_file_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    assert await chain.provide("jake", "login") == Credentials("fromfile", "filepw")


async def test_chain_raises_when_every_provider_is_unavailable(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    chain = ChainCredentialProvider([EnvCredentialProvider()])
    with pytest.raises(CredentialsUnavailable):
        await chain.provide("jake", "login")


async def test_chain_forget_forgets_every_member(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    await chain.forget("jake")
    assert store.read("jake") is None
