"""Where credentials come from, and the LoginSurface seam they may ask.

`LoginSurface` is the only abstraction that knows human interaction happens
on a local page. A hosted deployment replaces this one protocol and nothing
else changes.
"""

import os
from typing import Protocol, Sequence

from .errors import CredentialsUnavailable
from .stores import CredentialStore, Credentials


class LoginHandle(Protocol):
    @property
    def url(self) -> str:
        """Where the human should be sent."""
        ...

    async def await_credentials(self) -> Credentials:
        """Block until the human submits the form. Raises LoginCancelled."""
        ...

    def status(self, msg: str) -> None:
        """Update what the page displays. Never pass secrets."""
        ...

    def done(self, ok: bool, msg: str) -> None:
        """Terminal state; the page stops polling."""
        ...

    async def aclose(self) -> None:
        """Release the surface. Safe to call more than once."""
        ...


class LoginSurface(Protocol):
    async def open(self, *, need_password: bool) -> LoginHandle: ...


class CredentialProvider(Protocol):
    async def provide(self, user_id: str, reason: str) -> Credentials: ...
    async def forget(self, user_id: str) -> None: ...


class EnvCredentialProvider:
    """UBC_CWL_USERNAME / UBC_CWL_PASSWORD. For Cowork and CI."""

    async def provide(self, user_id: str, reason: str) -> Credentials:
        username = os.environ.get("UBC_CWL_USERNAME")
        password = os.environ.get("UBC_CWL_PASSWORD")
        if not username or not password:
            raise CredentialsUnavailable("UBC_CWL_USERNAME/UBC_CWL_PASSWORD not set")
        return Credentials(username, password)

    async def forget(self, user_id: str) -> None:
        return None  # not ours to delete


class FileCredentialProvider:
    """The default: read the 0600 file, and on a miss ask the human once and
    persist what they give us."""

    def __init__(self, store: CredentialStore, surface: LoginSurface) -> None:
        self._store = store
        self._surface = surface

    async def provide(self, user_id: str, reason: str) -> Credentials:
        stored = self._store.read(user_id)
        if stored is not None:
            return stored
        handle = await self._surface.open(need_password=True)
        try:
            creds = await handle.await_credentials()
            self._store.write(user_id, creds)
            return creds
        finally:
            await handle.aclose()

    async def forget(self, user_id: str) -> None:
        self._store.delete(user_id)


class PromptCredentialProvider:
    """Asks every time and never persists. For users who want no file."""

    def __init__(self, surface: LoginSurface) -> None:
        self._surface = surface

    async def provide(self, user_id: str, reason: str) -> Credentials:
        handle = await self._surface.open(need_password=True)
        try:
            return await handle.await_credentials()
        finally:
            await handle.aclose()

    async def forget(self, user_id: str) -> None:
        return None  # nothing was kept


class ChainCredentialProvider:
    """Tries each provider in order, skipping those with nothing to offer.

    Only the provider that actually served the last credential is a
    candidate to forget it: the others never handed anything out, so a
    rejection tells us nothing about whether their values (if any) are
    good or bad.
    """

    def __init__(self, providers: Sequence[CredentialProvider]) -> None:
        self._providers = list(providers)
        self._last: CredentialProvider | None = None

    async def provide(self, user_id: str, reason: str) -> Credentials:
        last: CredentialsUnavailable | None = None
        for provider in self._providers:
            try:
                creds = await provider.provide(user_id, reason)
                self._last = provider
                return creds
            except CredentialsUnavailable as exc:
                last = exc
        raise last or CredentialsUnavailable("no credential provider is configured")

    async def forget(self, user_id: str) -> None:
        if self._last is None:
            return  # nothing has been served yet; no one to blame
        provider, self._last = self._last, None
        await provider.forget(user_id)
