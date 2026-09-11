"""Where credentials come from.

Providers are pure policy: the environment, the 0600 file, or the human
every time. None of them owns a login page. When a provider has nothing
stored it calls the `ask` callback the flow passed in, and the flow decides
what page that opens — which is how the password prompt and the Duo
progress end up on the same page.
"""

import os
from typing import Protocol, Sequence

from .errors import CredentialsUnavailable
from .stores import CredentialStore, Credentials
from .surface import AskHuman


class CredentialProvider(Protocol):
    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials: ...
    async def forget(self, user_id: str) -> None: ...


class EnvCredentialProvider:
    """UBC_CWL_USERNAME / UBC_CWL_PASSWORD. For Cowork and CI."""

    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials:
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

    def __init__(self, store: CredentialStore) -> None:
        self._store = store

    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials:
        stored = self._store.read(user_id)
        if stored is not None:
            return stored
        creds = await ask()
        self._store.write(user_id, creds)
        return creds

    async def forget(self, user_id: str) -> None:
        self._store.delete(user_id)


class PromptCredentialProvider:
    """Asks every time and never persists. For users who want no file."""

    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials:
        return await ask()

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

    async def provide(self, user_id: str, reason: str, ask: AskHuman) -> Credentials:
        last: CredentialsUnavailable | None = None
        for provider in self._providers:
            try:
                creds = await provider.provide(user_id, reason, ask)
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
