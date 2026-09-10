"""Bridges the local login page to the MCP client via URL-mode elicitation.

Form-mode elicitation is forbidden for secrets by the MCP spec, because form
content may be copied into the model's context. URL mode exists precisely for
this: the client opens the page out of band and cannot inspect it.
"""

import secrets

from mcp.server.mcpserver import Context

from .errors import LoginCancelled
from .login_ui import LocalLoginSurface
from .surface import LoginHandle, LoginSurface

_MESSAGE = (
    "Sign in to UBC with your CWL account. This opens a local page on your own "
    "computer; your password is never sent to the assistant."
)


class _ElicitedHandle:
    """Wraps the local handle so completing the flow notifies the client."""

    def __init__(self, inner, ctx: Context, elicitation_id: str) -> None:
        self._inner = inner
        self._ctx = ctx
        self._id = elicitation_id

    @property
    def url(self) -> str:
        return self._inner.url

    async def await_credentials(self):
        return await self._inner.await_credentials()

    def status(self, msg: str) -> None:
        self._inner.status(msg)

    def reprompt(self, msg: str) -> None:
        self._inner.reprompt(msg)

    def done(self, ok: bool, msg: str) -> None:
        self._inner.done(ok, msg)

    async def aclose(self) -> None:
        try:
            await self._ctx.session.send_elicit_complete(self._id)
        except Exception:
            pass  # the client may not track this elicitation; not fatal
        await self._inner.aclose()


class McpLoginSurface:
    """LoginSurface that asks the MCP client to open the local page."""

    def __init__(self, ctx: Context, inner: LoginSurface | None = None) -> None:
        self._ctx = ctx
        self._inner = inner or LocalLoginSurface()

    async def open(self, *, need_password: bool) -> LoginHandle:
        handle = await self._inner.open(need_password=need_password)
        elicitation_id = secrets.token_urlsafe(16)
        try:
            result = await self._ctx.elicit_url(
                message=_MESSAGE,
                url=handle.url,
                elicitation_id=elicitation_id,
            )
        except Exception:
            # No URL-mode elicitation on this client. Degrade to telling the
            # user where to go, rather than failing the login outright.
            await self._ctx.info(f"Open this link to sign in to UBC: {handle.url}")
            return _ElicitedHandle(handle, self._ctx, elicitation_id)

        if result.action != "accept":
            await handle.aclose()
            raise LoginCancelled("Sign-in was cancelled, so nothing was changed.")

        return _ElicitedHandle(handle, self._ctx, elicitation_id)
