import pytest

from ubc_mcp.auth.errors import CredentialsUnavailable, LoginCancelled
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
    PromptCredentialProvider,
)
from ubc_mcp.auth.stores import Credentials, FileCredentialStore


class FakeHandle:
    def __init__(self, creds, raise_on_credentials=False):
        self._creds = creds
        self._raise_on_credentials = raise_on_credentials
        self.statuses = []
        self.finished = None
        self.closed = False

    async def await_credentials(self):
        if self._raise_on_credentials:
            raise LoginCancelled()
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"

    async def aclose(self):
        self.closed = True


class FakeSurface:
    def __init__(self, creds, raise_on_credentials=False):
        self._creds = creds
        self._raise_on_credentials = raise_on_credentials
        self.opened = []
        self.handles = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        handle = FakeHandle(self._creds, raise_on_credentials=self._raise_on_credentials)
        self.handles.append(handle)
        return handle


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


async def test_chain_forget_only_forgets_the_provider_that_served(tmp_path, monkeypatch):
    """A rejected env password must not destroy an untried, possibly-good
    file password: forget() should only ever act on whichever provider
    actually served the credential that was just rejected."""
    monkeypatch.setenv("UBC_CWL_USERNAME", "fromenv")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "envpw")
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    await chain.provide("jake", "login")  # env serves
    await chain.forget("jake")
    assert store.read("jake") == Credentials("fromfile", "filepw")


async def test_chain_forget_after_file_served_deletes_it(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    await chain.provide("jake", "login")  # env unavailable, file serves
    await chain.forget("jake")
    assert store.read("jake") is None


async def test_chain_forget_before_anything_served_is_a_noop(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    await chain.forget("jake")  # nothing has been provide()d yet
    assert store.read("jake") == Credentials("fromfile", "filepw")


async def test_file_provider_closes_handle_on_success(tmp_path):
    store = FileCredentialStore(tmp_path)
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    await FileCredentialProvider(store, surface).provide("jake", "login")
    assert len(surface.handles) == 1
    assert surface.handles[0].closed is True


async def test_prompt_provider_closes_handle_on_success(tmp_path):
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    await PromptCredentialProvider(surface).provide("jake", "login")
    assert len(surface.handles) == 1
    assert surface.handles[0].closed is True


async def test_file_provider_closes_handle_on_cancellation(tmp_path):
    store = FileCredentialStore(tmp_path)
    surface = FakeSurface(Credentials("jakeg", "hunter2"), raise_on_credentials=True)
    provider = FileCredentialProvider(store, surface)
    with pytest.raises(LoginCancelled):
        await provider.provide("jake", "login")
    assert len(surface.handles) == 1
    assert surface.handles[0].closed is True


async def test_prompt_provider_closes_handle_on_cancellation(tmp_path):
    surface = FakeSurface(Credentials("jakeg", "hunter2"), raise_on_credentials=True)
    provider = PromptCredentialProvider(surface)
    with pytest.raises(LoginCancelled):
        await provider.provide("jake", "login")
    assert len(surface.handles) == 1
    assert surface.handles[0].closed is True


async def test_file_provider_does_not_persist_on_cancellation(tmp_path):
    store = FileCredentialStore(tmp_path)
    surface = FakeSurface(Credentials("jakeg", "hunter2"), raise_on_credentials=True)
    provider = FileCredentialProvider(store, surface)
    with pytest.raises(LoginCancelled):
        await provider.provide("jake", "login")
    assert store.read("jake") is None
