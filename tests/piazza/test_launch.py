import json

import httpx
import pytest

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.piazza.errors import PiazzaError
from ubc_mcp.piazza.launch import sign_in

LAUNCH_URL = "https://canvas.ubc.ca/courses/2/external_tools/sessionless_launch?verifier=v1"

LAUNCH_PAGE = """<html><body>
<form action="https://piazza.com/basic_lti" method="POST" id="tool_form">
  <input type="hidden" name="oauth_signature" value="sig">
  <input type="hidden" name="user_id" value="u1">
</form><script>document.getElementById('tool_form').submit()</script>
</body></html>"""

CONNECT_PAGE = """<html><script>
  var lti = {};
  lti.auth = "tok.en-123";
  lti.info = {};
</script></html>"""


class FakeCanvas:
    """Replays Canvas API responses by path; records calls."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    async def paginate(self, path, **params):
        self.calls.append((path, params))
        return self.pages[path]

    async def get(self, path, **params):
        self.calls.append((path, params))
        value = self.pages[path]
        if isinstance(value, Exception):
            raise value
        return value


def _canvas(tabs_by_course=None):
    tabs_by_course = tabs_by_course or {
        1: [{"id": "home", "label": "Home", "type": "internal"}],
        2: [{"id": "context_external_tool_201", "label": "Piazza", "type": "external"}],
    }
    pages = {"/api/v1/courses": [{"id": cid} for cid in tabs_by_course]}
    for cid, tabs in tabs_by_course.items():
        pages[f"/api/v1/courses/{cid}/tabs"] = tabs
    pages["/api/v1/courses/2/external_tools/sessionless_launch"] = {
        "id": 201, "name": "Piazza", "url": LAUNCH_URL,
    }
    return FakeCanvas(pages)


def _piazza(*, launch_page=LAUNCH_PAGE, connect_page=CONNECT_PAGE, login_body=None, seen=None):
    seen = seen if seen is not None else {}
    login_body = login_body or {"result": {"auth": "a", "info": {}}, "error": None}

    def handler(request):
        url = str(request.url)
        if url == LAUNCH_URL:
            seen["launch_cookie"] = request.headers.get("cookie")
            return httpx.Response(200, html=launch_page)
        if url == "https://piazza.com/basic_lti":
            seen["lti_form"] = dict(httpx.QueryParams(request.content.decode()))
            return httpx.Response(302, headers={
                "location": "https://piazza.com/connect",
                "set-cookie": "session_id=sid-1; Domain=piazza.com; Path=/",
            })
        if url == "https://piazza.com/connect":
            return httpx.Response(200, html=connect_page)
        if url.startswith("https://piazza.com/logic/api"):
            seen["login_request"] = json.loads(request.content)
            seen["login_csrf"] = request.headers.get("csrf-token")
            return httpx.Response(200, json=login_body, headers={
                "set-cookie": "piazza_session=ps-1; Domain=piazza.com; Path=/",
            })
        raise AssertionError(f"unexpected request {url}")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)


async def test_sign_in_returns_a_piazza_session_with_its_cookies():
    session = await sign_in(_canvas(), "jake", http=_piazza())
    assert session.service == "piazza"
    assert session.user_id == "jake"
    names = {c["name"] for c in session.storage_state["cookies"]}
    assert {"session_id", "piazza_session"} <= names
    assert all(c["domain"].endswith("piazza.com") for c in session.storage_state["cookies"])


async def test_sign_in_launches_the_first_course_with_a_piazza_tab():
    canvas = _canvas()
    await sign_in(canvas, "jake", http=_piazza())
    assert ("/api/v1/courses/2/external_tools/sessionless_launch", {"id": "201"}) in canvas.calls


async def test_sign_in_replays_the_form_then_logs_in_with_the_page_token():
    seen = {}
    await sign_in(_canvas(), "jake", http=_piazza(seen=seen))
    assert seen["launch_cookie"] is None  # the verifier is the credential, not Canvas cookies
    assert seen["lti_form"] == {"oauth_signature": "sig", "user_id": "u1"}
    assert seen["login_request"] == {"method": "user.lti_login", "params": {"lti_auth": "tok.en-123"}}
    assert seen["login_csrf"] == "sid-1"


async def test_no_piazza_tab_anywhere_is_a_clear_error():
    canvas = _canvas({1: [{"id": "home", "label": "Home", "type": "internal"}]})
    with pytest.raises(PiazzaError, match="None of your Canvas courses links to Piazza"):
        await sign_in(canvas, "jake", http=_piazza())


async def test_a_course_whose_tabs_cannot_be_read_is_skipped():
    canvas = _canvas()
    canvas.pages["/api/v1/courses/1/tabs"] = ServiceUnreachable("hidden")
    session = await sign_in(canvas, "jake", http=_piazza())
    assert session.service == "piazza"


async def test_launch_page_without_a_form_names_the_step():
    with pytest.raises(PiazzaError, match="launch form"):
        await sign_in(_canvas(), "jake", http=_piazza(launch_page="<html>nothing</html>"))


async def test_connect_page_without_a_token_names_the_step():
    with pytest.raises(PiazzaError, match="sign-in token"):
        await sign_in(_canvas(), "jake", http=_piazza(connect_page="<html>no token</html>"))


async def test_lti_login_error_names_the_step():
    body = {"result": None, "error": "LTI login failed"}
    with pytest.raises(PiazzaError, match="LTI login failed"):
        await sign_in(_canvas(), "jake", http=_piazza(login_body=body))
