"""Sign in to Piazza by replaying the launch that Canvas's Piazza link does.

UBC students have no Piazza password in practice: Canvas signs an LTI 1.1
launch and Piazza logs them in from it. Discovery (_dev/FINDINGS.md) showed
the launch works in plain HTTP, so no browser is involved:

    Canvas sessionless_launch -> launch page (auto-submit form)
      -> POST piazza.com/basic_lti -> /connect (embeds lti.auth)
      -> logic/api user.lti_login {lti_auth} -> signed in

One launch signs in to every Piazza class the student belongs to.
"""

import re
from datetime import UTC, datetime

import httpx
from bs4 import BeautifulSoup

from ..auth.errors import ServiceUnreachable
from ..auth.session import Session
from ..auth.targets import host_matches
from .client import API_URL
from .errors import PiazzaError

PIAZZA_HOST = "piazza.com"
REQUEST_TIMEOUT = 20.0
TOOL_TAB_PREFIX = "context_external_tool_"
LTI_AUTH = re.compile(r'lti\.auth\s*=\s*"([^"]+)"')


async def _find_piazza_tool(canvas) -> tuple[int, str]:
    """The first active course with a Piazza tab, and that tab's tool id."""
    courses = await canvas.paginate("/api/v1/courses", enrollment_state="active")
    for course in courses:
        try:
            tabs = await canvas.get(f"/api/v1/courses/{course['id']}/tabs")
        except ServiceUnreachable:
            continue  # some courses hide their tab list from students
        for tab in tabs:
            tab_id = tab.get("id") or ""
            if "piazza" in (tab.get("label") or "").lower() and tab_id.startswith(TOOL_TAB_PREFIX):
                return course["id"], tab_id.removeprefix(TOOL_TAB_PREFIX)
    raise PiazzaError(
        "None of your Canvas courses links to Piazza, so there is no way to sign in to it."
    )


def _form(html: str) -> tuple[str, dict[str, str]]:
    form = BeautifulSoup(html, "html.parser").find("form")
    if form is None or not form.get("action"):
        raise PiazzaError("The Piazza launch changed: Canvas sent no launch form.")
    fields = {
        field["name"]: field.get("value", "")
        for field in form.find_all("input")
        if field.get("name")
    }
    return form["action"], fields


def _piazza_cookies(jar: httpx.Cookies) -> list[dict]:
    """The jar's Piazza cookies, in Playwright storage_state form."""
    return [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain.lstrip("."),
            "path": c.path or "/",
            "expires": c.expires if c.expires is not None else -1,
        }
        for c in jar.jar
        if host_matches(c.domain.lstrip(".").lower(), PIAZZA_HOST)
    ]


async def sign_in(canvas, user_id: str, *, http: httpx.AsyncClient | None = None) -> Session:
    """Launch Piazza from Canvas and return the resulting Piazza session."""
    course_id, tool_id = await _find_piazza_tool(canvas)
    launch = await canvas.get(
        f"/api/v1/courses/{course_id}/external_tools/sessionless_launch", id=tool_id
    )

    owns_http = http is None
    http = http or httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True)
    try:
        # No Canvas cookies here: the launch URL's verifier is the credential.
        page = await http.get(launch["url"])
        action, fields = _form(page.text)
        connect = await http.post(action, data=fields)
        token = LTI_AUTH.search(connect.text)
        if token is None:
            raise PiazzaError("The Piazza launch changed: no sign-in token on its page.")

        csrf = next((c.value for c in http.cookies.jar if c.name == "session_id"), "")
        reply = await http.post(
            API_URL,
            params={"method": "user.lti_login"},
            json={"method": "user.lti_login", "params": {"lti_auth": token.group(1)}},
            headers={"CSRF-Token": csrf},
        )
        body = reply.json()
        if body.get("error"):
            raise PiazzaError(f"Piazza sign-in failed: {body['error']}")
        return Session(
            user_id=user_id,
            service="piazza",
            storage_state={"cookies": _piazza_cookies(http.cookies), "origins": []},
            created_at=datetime.now(UTC),
        )
    except httpx.HTTPError as exc:
        raise ServiceUnreachable("Could not reach Piazza. Check your connection.") from exc
    except ValueError as exc:
        raise PiazzaError("The Piazza launch changed: its sign-in reply was not JSON.") from exc
    finally:
        if owns_http:
            await http.aclose()
