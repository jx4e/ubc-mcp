"""The MCP server. Thin: every tool delegates to ubc_mcp.auth.

No tool return value may contain a password, a cookie value, or a
storage_state. The status tool below reports only names, dates, and counts.
"""

import getpass
from datetime import UTC, datetime

from mcp.server.mcpserver import Context, MCPServer

from .auth.elicit import McpLoginSurface
from .auth.errors import UbcAuthError
from .auth.flow import ensure_session
from .auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from .auth.stores import (
    CredentialStore,
    FileCredentialStore,
    FileSessionStore,
    SessionStore,
)
from .auth.targets import TARGETS, get_target

server = MCPServer(
    name="ubc",
    instructions=(
        "Unofficial access to UBC services behind CWL single sign-on. "
        "Call ubc_login before other UBC tools; it is a no-op when a valid "
        "session already exists."
    ),
)


def current_user_id() -> str:
    """Identifies the local OS user. Multi-user by construction: nothing in
    the auth package assumes a single user, so a hosted deployment supplies
    its own identity here."""
    return getpass.getuser()


def _default_sessions() -> SessionStore:
    return FileSessionStore()


def _default_credentials() -> CredentialStore:
    return FileCredentialStore()


async def login(service: str, ctx: Context, user_id: str | None = None) -> str:
    """Tool body, separated from registration so it is testable directly."""
    target = get_target(service)
    user_id = user_id or current_user_id()
    surface = McpLoginSurface(ctx)
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(_default_credentials(), surface),
    ])
    await ensure_session(
        user_id,
        target,
        sessions=_default_sessions(),
        credentials=credentials,
        surface=surface,
    )
    return f"Signed in to {service}."


async def auth_status(
    user_id: str | None = None,
    sessions: SessionStore | None = None,
) -> str:
    sessions = sessions or _default_sessions()
    user_id = user_id or current_user_id()
    lines = []
    for name in sorted(TARGETS):
        session = sessions.load(user_id, name)
        if session is None:
            lines.append(f"{name}: never signed in")
            continue
        expires = session.duo_trust_expires_at()
        if expires is None:
            trust = "Duo trust not established (next sign-in will send a push)"
        else:
            days = max(0, (expires - datetime.now(UTC)).days)
            trust = f"Duo trust valid for {days} day(s)"
        lines.append(f"{name}: session saved {session.created_at:%Y-%m-%d}; {trust}")
    return "\n".join(lines)


async def logout(
    service: str | None = None,
    forget_password: bool = False,
    user_id: str | None = None,
    sessions: SessionStore | None = None,
    credentials: CredentialStore | None = None,
) -> str:
    sessions = sessions or _default_sessions()
    credentials = credentials or _default_credentials()
    user_id = user_id or current_user_id()
    names = [service] if service else sorted(TARGETS)
    for name in names:
        sessions.delete(user_id, name)
    message = f"Signed out of {', '.join(names)}."
    if forget_password:
        credentials.delete(user_id)
        message += " Stored CWL password deleted."
    return message


def _unknown_service_message(service: str) -> str:
    return f"Unknown service '{service}'. Known: {', '.join(sorted(TARGETS))}."


@server.tool(name="ubc_login")
async def ubc_login(service: str = "canvas", ctx: Context | None = None) -> str:
    """Ensure a valid UBC session, prompting for sign-in only if needed."""
    try:
        get_target(service)
    except KeyError:
        return _unknown_service_message(service)
    try:
        return await login(service, ctx)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_auth_status")
async def ubc_auth_status() -> str:
    """Report which UBC services have a saved session and Duo trust window."""
    return await auth_status()


@server.tool(name="ubc_logout")
async def ubc_logout(service: str | None = None, forget_password: bool = False) -> str:
    """Delete saved UBC sessions, and optionally the stored CWL password."""
    if service is not None:
        try:
            get_target(service)
        except KeyError:
            return _unknown_service_message(service)
    return await logout(service, forget_password)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
