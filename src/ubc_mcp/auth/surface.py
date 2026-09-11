"""The seam between the flow and the human.

`LoginSurface` is the only abstraction that knows human interaction happens
on a local page. A hosted deployment replaces this one protocol and nothing
else changes. `ensure_session` owns exactly one page per call, and hands
credential providers an `AskHuman` callback rather than the surface itself,
so the password prompt and the Duo progress share that one page.
"""

from typing import Awaitable, Callable, Protocol

from .stores import Credentials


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

    def reprompt(self, msg: str) -> None:
        """Show the form again on the same page, with `msg` as the reason,
        and arm await_credentials() for the next submission."""
        ...

    def done(self, ok: bool, msg: str) -> None:
        """Terminal state; the page stops polling."""
        ...

    async def aclose(self) -> None:
        """Release the surface. Safe to call more than once."""
        ...


class LoginSurface(Protocol):
    async def open(self, *, need_password: bool) -> LoginHandle: ...


# What a provider calls when it has nothing stored and must ask the human.
# Supplied by the flow; opens (or re-arms) the flow's page and blocks until
# the form is submitted.
AskHuman = Callable[[], Awaitable[Credentials]]
