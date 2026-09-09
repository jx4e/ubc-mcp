"""The MCP server. Thin: every tool delegates to ubc_mcp.auth.

No tool return value may contain a password, a cookie value, or a
storage_state. The status tool below reports only names, dates, and counts.
"""

import getpass
from datetime import UTC, datetime

from mcp.server.mcpserver import Context, MCPServer

from .auth.elicit import McpLoginSurface
from .auth.errors import SessionExpired, UbcAuthError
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
from .canvas import tools as canvas_tools
from .canvas.client import CanvasClient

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


async def with_canvas(ctx: Context, fn, user_id: str | None = None):
    """Run `fn(client)` against Canvas, signing in first if needed.

    Authentication is transparent: with a valid session this costs a ~100ms
    probe and no browser. Without one, the sign-in flow runs, which is why
    these tools take `ctx` — the page reaches the user through URL-mode
    elicitation.

    A session can pass its probe and still 401 moments later, so a
    `SessionExpired` from the call itself earns exactly one retry: the stored
    session is deleted so the retry cannot re-probe the same dead one, and a
    genuinely broken session raises rather than looping.
    """
    target = get_target("canvas")
    user_id = user_id or current_user_id()
    sessions = _default_sessions()
    surface = McpLoginSurface(ctx)
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(_default_credentials(), surface),
    ])

    for attempt in (1, 2):
        session = await ensure_session(
            user_id, target, sessions=sessions,
            credentials=credentials, surface=surface,
        )
        client = CanvasClient(session)
        try:
            return await fn(client)
        except SessionExpired:
            if attempt == 2:
                raise
            sessions.delete(user_id, target.name)
        finally:
            await client.aclose()

    raise SessionExpired("The Canvas session could not be renewed.")


@server.tool(name="ubc_canvas_courses")
async def ubc_canvas_courses(
    active_only: bool = True, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List the user's Canvas courses. Signs in automatically if needed."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.courses(c, active_only=active_only, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_assignments")
async def ubc_canvas_assignments(
    course_id: int, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List a course's assignments, with whether each has been submitted."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.assignments(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_grades")
async def ubc_canvas_grades(
    course_id: int | None = None, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """Coursework scores from Canvas, for one course or all of them.

    These are NOT official grades. UBC's official record lives in Workday; a
    Canvas current score reflects only what an instructor has marked so far and
    can omit whole assessments.
    """
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.grades(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_announcements")
async def ubc_canvas_announcements(
    course_id: int | None = None, since_days: int = 14,
    full: bool = False, ctx: Context | None = None,
) -> list[dict] | str:
    """Recent Canvas announcements, for one course or all of them."""
    try:
        return await with_canvas(
            ctx,
            lambda c: canvas_tools.announcements(
                c, course_id, since_days=since_days, full=full
            ),
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_modules")
async def ubc_canvas_modules(
    course_id: int, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """List a course's modules and the items inside them."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.modules(c, course_id, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_whats_due")
async def ubc_canvas_whats_due(
    days: int = 14, full: bool = False, ctx: Context | None = None
) -> list[dict] | str:
    """Unsubmitted work due in the next `days`, across every active course,
    sorted by due date."""
    try:
        return await with_canvas(
            ctx, lambda c: canvas_tools.whats_due(c, days=days, full=full)
        )
    except UbcAuthError as exc:
        return str(exc)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
