"""The MCP server. Thin: every tool delegates to ubc_mcp.auth.

No tool return value may contain a password, a cookie value, or a
storage_state. The status tool below reports only names, dates, and counts.
"""

import getpass
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .auth.errors import SessionExpired, SignInRequired, UbcAuthError
from .auth.flow import probe_session
from .auth.manual import PlaywrightWindow, SignInLock, forget_device as forget_device_record
from .auth.stores import FileSessionStore, SessionStore, default_root, remove_legacy_credentials
from .auth.targets import TARGETS, get_target
from .canvas import tools as canvas_tools
from .canvas.client import CanvasClient
from . import digest
from .piazza import tools as piazza_tools
from .piazza.client import PiazzaClient
from .piazza.errors import PiazzaError
from .piazza.launch import sign_in as piazza_sign_in
from .sites import tools as site_tools
from .sites.dates import Term
from .sites.errors import SiteError
from .sites.fetch import SiteFetcher
from .status.installs import desktop_config_path, detect_installs
from .status.page import StatusPage
from .status.snapshot import build_status, summary_text

@asynccontextmanager
async def _lifespan(_app):
    try:
        yield
    finally:
        if _page is not None:
            await _page.aclose()


server = MCPServer(
    name="ubc",
    lifespan=_lifespan,
    instructions=(
        "Unofficial access to UBC services behind CWL single sign-on. "
        "Signing in happens by hand on a local status page; when a tool says "
        "you are signed out, pass its link on to the user and ask again once "
        "they have signed in."
    ),
)


# Piazza is not a CWL target: its session comes from a launch through
# Canvas, so it lives beside TARGETS rather than in it.
PIAZZA = "piazza"

SIGN_IN_EXPIRED = (
    "Your UBC sign-in has expired. I've opened your UBC status page \u2014 "
    "click Sign in with CWL, then ask me again. If it didn't open: {url}"
)
SIGN_IN_NEVER = (
    "You're not signed in to UBC yet. I've opened your UBC status page \u2014 "
    "click Sign in with CWL, then ask me again. If it didn't open: {url}"
)
SIGN_IN_BUSY = "A sign-in is in progress. Finish or close it, then try again."
STATUS_OPENED = (
    "I've opened your UBC status page \u2014 click Sign in with CWL, then ask "
    "me again. If it didn't open: {url}"
)


def current_user_id() -> str:
    """Identifies the local OS user. Multi-user by construction: nothing in
    the auth package assumes a single user, so a hosted deployment supplies
    its own identity here."""
    return getpass.getuser()


def _default_sessions() -> SessionStore:
    return FileSessionStore()


_page: StatusPage | None = None


def _status_page() -> StatusPage:
    global _page
    if _page is None:
        _page = StatusPage(
            user_id=current_user_id(),
            sessions=_default_sessions(),
            root=default_root(),
            claude_json=Path.home() / ".claude.json",
            desktop_json=desktop_config_path(),
            window=PlaywrightWindow(),
        )
    return _page


def _installs():
    return detect_installs(Path.home() / ".claude.json", desktop_config_path())


async def sign_in_message(exc: SignInRequired) -> str:
    url = await _status_page().open(force=False)
    return (SIGN_IN_NEVER if exc.never else SIGN_IN_EXPIRED).format(url=url)


async def login(service: str, user_id: str | None = None) -> str:
    """Tool body, separated from registration so it is testable directly."""
    target = get_target(service)
    user_id = user_id or current_user_id()
    session = _default_sessions().load(user_id, target.name)
    if session is not None and await probe_session(session, target):
        return f"Already signed in to {service}."
    url = await _status_page().open(force=True)
    return STATUS_OPENED.format(url=url)


async def auth_status(
    user_id: str | None = None,
    sessions: SessionStore | None = None,
    root: Path | None = None,
    installs=None,
) -> str:
    status = await build_status(
        user_id or current_user_id(),
        sessions=sessions or _default_sessions(),
        root=root or default_root(),
        installs=installs or _installs,
    )
    return summary_text(status)


def _sign_in_busy(root: Path) -> bool:
    """Same guard as the page's Forget button. Only a page that already
    exists can be running a sign-in in this process, so none is created (and
    no server started) just to ask."""
    if _page is not None and _page.sign_in_busy():
        return True
    return SignInLock(Path(root) / "sign-in.lock").held_elsewhere()


async def logout(
    service: str | None = None,
    forget_device: bool = False,
    user_id: str | None = None,
    sessions: SessionStore | None = None,
    root: Path | None = None,
) -> str:
    sessions = sessions or _default_sessions()
    user_id = user_id or current_user_id()
    root = root or default_root()
    if forget_device and _sign_in_busy(root):
        # Deleting the profile under an open sign-in window would break it.
        return SIGN_IN_BUSY
    names = [service] if service else [*sorted(TARGETS), PIAZZA]
    for name in names:
        sessions.delete(user_id, name)
    message = f"Signed out of {', '.join(names)}."
    if forget_device:
        forget_device_record(root)
        message += " This device is forgotten; Duo will ask next time."
    return message


def _unknown_service_message(service: str) -> str:
    return f"Unknown service '{service}'. Known: {', '.join(sorted(TARGETS))}."


def _unknown_logout_service_message(service: str) -> str:
    return (
        f"Unknown service '{service}'. "
        f"Known: {', '.join([*sorted(TARGETS), PIAZZA])}."
    )


@server.tool(name="ubc_login")
async def ubc_login(service: str = "canvas") -> str:
    """Check the UBC sign-in; if it isn't working, open the status page so the user can sign in."""
    try:
        get_target(service)
    except KeyError:
        return _unknown_service_message(service)
    try:
        return await login(service)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_status")
async def ubc_status() -> str:
    """Open the UBC status page in the browser: where ubc-mcp is installed, whether you're signed in, and a button to sign in."""
    status = await build_status(
        current_user_id(), sessions=_default_sessions(),
        root=default_root(), installs=_installs,
    )
    url = await _status_page().open(force=True)
    return summary_text(status) + "\n\nStatus page: " + url


@server.tool(name="ubc_auth_status")
async def ubc_auth_status() -> str:
    """Report whether UBC services are signed in and how long Duo remembers this device."""
    return await auth_status()


@server.tool(name="ubc_logout")
async def ubc_logout(service: str | None = None, forget_device: bool = False) -> str:
    """Delete saved UBC sessions, and optionally forget this device so Duo asks again."""
    if service is not None and service != PIAZZA:
        try:
            get_target(service)
        except KeyError:
            return _unknown_logout_service_message(service)
    return await logout(service, forget_device)


async def with_canvas(fn, user_id: str | None = None):
    """Run `fn(client)` against Canvas with the stored session.

    Never signs in: that is the user's click on the status page. With no
    session, or one that fails its probe, or one that 401s mid-call (the
    session is deleted so it is not probed again), raises `SignInRequired`.
    When Canvas can't be reached at all, the probe's `ServiceUnreachable`
    propagates instead: the tools return its message and open nothing.
    """
    target = get_target("canvas")
    user_id = user_id or current_user_id()
    sessions = _default_sessions()
    session = sessions.load(user_id, target.name)
    if session is None:
        raise SignInRequired("Not signed in to Canvas.", never=True)
    if not await probe_session(session, target):
        raise SignInRequired("The Canvas sign-in has expired.", never=False)
    client = CanvasClient(session)
    try:
        return await fn(client)
    except SessionExpired:
        sessions.delete(user_id, target.name)
        raise SignInRequired("The Canvas sign-in has expired.", never=False)
    finally:
        await client.aclose()


async def with_piazza(fn, user_id: str | None = None):
    """Run `fn(client)` against Piazza, launching through Canvas if needed.

    There is no probe: Piazza reports an expired session in the body of the
    first call, which costs nothing extra. That `SessionExpired` earns one
    retry with the stored session deleted, so the retry relaunches from
    Canvas (raising SignInRequired if Canvas has lapsed too).
    """
    user_id = user_id or current_user_id()
    sessions = _default_sessions()

    for attempt in (1, 2):
        session = sessions.load(user_id, PIAZZA)
        if session is None:
            session = await with_canvas(
                lambda canvas: piazza_sign_in(canvas, user_id), user_id=user_id
            )
            sessions.save(session)
        client = PiazzaClient(session)
        try:
            return await fn(client)
        except SessionExpired:
            if attempt == 2:
                raise
            sessions.delete(user_id, PIAZZA)
        finally:
            await client.aclose()

    raise SessionExpired("The Piazza session could not be renewed.")


@server.tool(name="ubc_canvas_courses")
async def ubc_canvas_courses(
    active_only: bool = True, full: bool = False
) -> list[dict] | str:
    """List the user's Canvas courses. Needs a UBC sign-in; if there isn't one, opens the status page."""
    try:
        return await with_canvas(
            lambda c: canvas_tools.courses(c, active_only=active_only, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_assignments")
async def ubc_canvas_assignments(
    course_id: int, full: bool = False
) -> list[dict] | str:
    """List a course's assignments, with whether each has been submitted."""
    try:
        return await with_canvas(
            lambda c: canvas_tools.assignments(c, course_id, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_grades")
async def ubc_canvas_grades(
    course_id: int | None = None, full: bool = False
) -> list[dict] | str:
    """Coursework scores from Canvas, for one course or all of them.

    These are NOT official grades. UBC's official record lives in Workday; a
    Canvas current score reflects only what an instructor has marked so far and
    can omit whole assessments.
    """
    try:
        return await with_canvas(
            lambda c: canvas_tools.grades(c, course_id, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_announcements")
async def ubc_canvas_announcements(
    course_id: int | None = None, since_days: int = 14,
    full: bool = False
) -> list[dict] | str:
    """Recent Canvas announcements, for one course or all of them."""
    try:
        return await with_canvas(
            lambda c: canvas_tools.announcements(
                c, course_id, since_days=since_days, full=full
            ),
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_canvas_modules")
async def ubc_canvas_modules(
    course_id: int, full: bool = False
) -> list[dict] | str:
    """List a course's modules and the items inside them."""
    try:
        return await with_canvas(
            lambda c: canvas_tools.modules(c, course_id, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_whats_due")
async def ubc_whats_due(
    days: int = 14, full: bool = False
) -> dict | str:
    """Work due in the next `days` across every active course, from two
    sources: unsubmitted Canvas assignments, plus deadlines and exams read from
    the course websites of courses that keep coursework off Canvas (CPSC 340,
    CPSC 424, STAT 302). One list sorted by date; each row says its `source`.
    Site rows give a date but no time and cannot know whether you submitted.
    `unavailable` names any course website that could not be read — check it
    before concluding nothing is due for that course.
    """
    fetcher = SiteFetcher()
    try:
        return await with_canvas(
            lambda c: digest.whats_due(c, fetcher, days=days, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except (UbcAuthError, SiteError) as exc:
        return str(exc)
    finally:
        await fetcher.aclose()


@server.tool(name="ubc_course_schedule")
async def ubc_course_schedule(
    course: str, kind: str | None = None, term: str | None = None
) -> list[dict] | str:
    """Everything a course's public website says about the term, sorted by
    date: lectures with slides and readings, assignment releases and
    deadlines, exams, and notes. For courses that keep coursework off Canvas
    (CPSC 340, CPSC 424, STAT 302). No sign-in needed. `course` accepts
    "CPSC 340" or "cpsc340"; `kind` filters to one of lecture, release, due,
    exam, note; `term` like "2026W1" defaults to the current term.
    """
    try:
        parsed_term = Term.from_code(term) if term else None
    except ValueError:
        return f"Unknown term '{term}'. Use a code like 2026W1."
    fetcher = SiteFetcher()
    try:
        return await site_tools.schedule(fetcher, course, kind=kind, term=parsed_term)
    except (SiteError, UbcAuthError) as exc:
        return str(exc)
    finally:
        await fetcher.aclose()


@server.tool(name="ubc_piazza_classes")
async def ubc_piazza_classes(
    current_only: bool = True, full: bool = False
) -> list[dict] | str:
    """List your Piazza classes, this term's by default. Reaches Piazza
    through your Canvas sign-in; no Piazza password is involved."""
    try:
        return await with_piazza(
            lambda c: piazza_tools.classes(c, current_only=current_only, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except (UbcAuthError, PiazzaError) as exc:
        return str(exc)


@server.tool(name="ubc_piazza_feed")
async def ubc_piazza_feed(
    course: str, unread_only: bool = False, since_days: int = 7, limit: int = 30,
    full: bool = False
) -> list[dict] | str:
    """Recent Piazza posts for a course ("CPSC 340", "cpsc340", or a Canvas
    course code): those updated in the last `since_days`, pinned first, then
    newest. `unread_only` keeps posts you have not opened."""
    try:
        return await with_piazza(
            lambda c: piazza_tools.feed(
                c, course, unread_only=unread_only, since_days=since_days,
                limit=limit, full=full,
            ),
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except (UbcAuthError, PiazzaError) as exc:
        return str(exc)


@server.tool(name="ubc_piazza_post")
async def ubc_piazza_post(
    course: str, number: int, full: bool = False
) -> dict | str:
    """One Piazza post (@number) with its instructor and student answers and
    follow-up discussion. Reading a post marks it as read on Piazza, the same
    as opening it in a browser."""
    try:
        return await with_piazza(
            lambda c: piazza_tools.post(c, course, number, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except (UbcAuthError, PiazzaError) as exc:
        return str(exc)


@server.tool(name="ubc_piazza_search")
async def ubc_piazza_search(
    course: str, query: str, full: bool = False
) -> list[dict] | str:
    """Search a course's Piazza posts, e.g. to check whether a question was
    already asked."""
    try:
        return await with_piazza(
            lambda c: piazza_tools.search(c, course, query, full=full)
        )
    except SignInRequired as exc:
        return await sign_in_message(exc)
    except (UbcAuthError, PiazzaError) as exc:
        return str(exc)


def main() -> None:
    remove_legacy_credentials(default_root())
    server.run()


if __name__ == "__main__":
    main()
