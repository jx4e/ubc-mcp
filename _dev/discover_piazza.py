"""Find out whether the Canvas session can sign in to Piazza, and how.

    uv run python _dev/discover_piazza.py            # headless
    uv run python _dev/discover_piazza.py --headed   # watch it happen

UBC students reach Piazza through a link in Canvas: Canvas signs a launch
request and Piazza logs the student in from it. This walks that same path
with the saved CWL session, so no Piazza password is involved. It answers:

  1. how Piazza is attached to each course (which Canvas tab, which tool id)
  2. whether a student may call Canvas's sessionless_launch API, which hands
     back a launch URL without opening Canvas in a browser
  3. the chain of pages from Canvas to Piazza, and which steps are form
     POSTs — this decides whether the module can do the launch in plain HTTP
     or needs a headless browser
  4. which cookies Piazza sets and how long they last (names and expiries,
     never values)
  5. whether piazza.com/logic/api answers with those cookies, and the shape
     of user.status and network.get_my_feed

Uses the same saved session as the server (~/.ubc-mcp), signing in again
only if it has expired. Writes _dev/fixtures/piazza/discovery.json, which is
gitignored. Every string from Piazza's API is replaced by its length, so the
output shows structure and never post text, names or emails.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.async_api import async_playwright

from ubc_mcp.auth.errors import ServiceUnreachable
from ubc_mcp.auth.flow import CHROMIUM_ARGS, ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS, host_matches
from ubc_mcp.canvas.client import CanvasClient
from ubc_mcp.server import current_user_id

OUT = Path(__file__).parent / "fixtures" / "piazza"
PIAZZA_HOST = "piazza.com"
PIAZZA_API = "https://piazza.com/logic/api"
LAUNCH_TIMEOUT_MS = 60_000


def say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def where(url: str) -> str:
    """Host and path only: query strings on this path carry launch tokens."""
    parts = urlsplit(url)
    return f"{parts.hostname}{parts.path}"


def shape(value):
    """Structure without content: strings become their length."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        # Three items show the shape; the rest are more of the same.
        return [shape(v) for v in value[:3]] + (
            [f"<{len(value) - 3} more>"] if len(value) > 3 else []
        )
    if isinstance(value, str):
        return f"<str:{len(value)}>"
    return value


class LoudSurface:
    def __init__(self) -> None:
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        say(f"\n>>> The Canvas session expired. OPEN THIS TO SIGN IN: {handle.url}\n")
        return handle


async def find_piazza_tabs(client: CanvasClient) -> list[dict]:
    """Every active course with a Piazza tab, and that tab's tool id."""
    courses = await client.paginate("/api/v1/courses", enrollment_state="active")
    found = []
    for course in courses:
        try:
            tabs = await client.get(f"/api/v1/courses/{course['id']}/tabs")
        except ServiceUnreachable:
            continue  # some courses hide their tab list from students
        for tab in tabs:
            if "piazza" not in (tab.get("label") or "").lower():
                continue
            tab_id = tab.get("id", "")
            tool_id = tab_id.removeprefix("context_external_tool_")
            found.append({
                "course_id": course["id"],
                "course_code": course.get("course_code"),
                "tab_id": tab_id,
                "tab_type": tab.get("type"),
                "tool_id": tool_id if tool_id != tab_id else None,
                "tab_url": tab.get("full_url") or tab.get("html_url"),
            })
    return found


async def try_sessionless(client: CanvasClient, course_id, tool_id) -> dict:
    """Ask Canvas for a launch URL directly. Returns what happened."""
    path = f"/api/v1/courses/{course_id}/external_tools/sessionless_launch"
    try:
        data = await client.get(path, id=tool_id)
    except Exception as exc:  # the answer we want is "does this work at all"
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "url": data.get("url"), "keys": sorted(data)}


async def launch(storage_state: dict, url: str, headed: bool) -> dict:
    """Open the launch URL in a browser seeded with the Canvas cookies and
    follow it until Piazza shows a class page."""
    steps: list[dict] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not headed, args=CHROMIUM_ARGS)
        try:
            context = await browser.new_context(storage_state=storage_state)

            def record(request):
                if request.is_navigation_request():
                    steps.append({"method": request.method, "to": where(request.url)})

            context.on("request", record)
            page = await context.new_page()
            # Piazza may open in a new tab rather than the current one.
            pages = [page]

            def track(new_page):
                pages.append(new_page)

            context.on("page", track)

            await page.goto(url, wait_until="domcontentloaded")
            reached = None
            deadline = asyncio.get_running_loop().time() + LAUNCH_TIMEOUT_MS / 1000
            while asyncio.get_running_loop().time() < deadline:
                # The course tab loads the tool in an iframe, so check frames too.
                for pg in pages:
                    for frame in pg.frames:
                        host = urlsplit(frame.url).hostname or ""
                        if host_matches(host, PIAZZA_HOST) and "/class" in frame.url:
                            reached = pg
                            break
                    if reached:
                        break
                if reached:
                    break
                await asyncio.sleep(0.5)

            OUT.mkdir(parents=True, exist_ok=True)
            final = reached or pages[-1]
            await final.screenshot(path=str(OUT / "launch_final.png"))
            cookies = await context.cookies()
            return {
                "reached_piazza_class": reached is not None,
                "final_page": where(final.url),
                "frames": [where(f.url) for f in final.frames if f.url.startswith("http")],
                "steps": steps,
                "piazza_cookies": [
                    {
                        "name": c["name"],
                        "domain": c["domain"],
                        "expires": (
                            datetime.fromtimestamp(c["expires"], tz=UTC).isoformat()
                            if c.get("expires", -1) > 0 else "session"
                        ),
                        "httpOnly": c.get("httpOnly"),
                    }
                    for c in cookies
                    if host_matches(c["domain"].lstrip(".").lower(), PIAZZA_HOST)
                ],
                "_cookies": cookies,  # used below, never written out
            }
        finally:
            await browser.close()


async def call_piazza(cookies: list[dict], method: str, params: dict) -> dict:
    jar = httpx.Cookies()
    for c in cookies:
        if host_matches(c["domain"].lstrip(".").lower(), PIAZZA_HOST):
            jar.set(c["name"], c["value"], domain=c["domain"].lstrip("."), path=c.get("path", "/"))
    # Piazza's web app sends its session id back as a CSRF header.
    csrf = next((c["value"] for c in cookies if c["name"] == "session_id"), None)
    headers = {"CSRF-Token": csrf} if csrf else {}
    async with httpx.AsyncClient(cookies=jar, timeout=20.0) as http:
        r = await http.post(
            PIAZZA_API, params={"method": method},
            json={"method": method, "params": params}, headers=headers,
        )
    try:
        body = r.json()
    except ValueError:
        return {"status": r.status_code, "json": False, "sent_csrf": bool(csrf)}
    return {
        "status": r.status_code,
        "sent_csrf": bool(csrf),
        "error": body.get("error") if isinstance(body, dict) else None,
        "shape": shape(body.get("result") if isinstance(body, dict) else body),
        "_result": body.get("result") if isinstance(body, dict) else None,
    }


def public(d: dict) -> dict:
    """Drop the underscore keys that hold cookie values or raw content."""
    return {k: v for k, v in d.items() if not k.startswith("_")}


async def main(headed: bool) -> None:
    report: dict = {"run_at": datetime.now(UTC).isoformat()}
    try:
        await discover(report, headed)
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / "discovery.json"
        path.write_text(json.dumps(report, indent=2))
        say(f"\nWrote {path}")


async def discover(report: dict, headed: bool) -> None:
    session = await ensure_session(
        current_user_id(), CANVAS,
        sessions=FileSessionStore(),
        credentials=ChainCredentialProvider([
            EnvCredentialProvider(),
            FileCredentialProvider(FileCredentialStore()),
        ]),
        surface=LoudSurface(),
    )
    say("Canvas session is valid.")

    client = CanvasClient(session)
    try:
        tabs = await find_piazza_tabs(client)
        report["piazza_tabs"] = tabs
        say(f"Courses with a Piazza tab: {len(tabs)}")
        if not tabs:
            say("No course exposes a Piazza tab; nothing more to try.")
            return
        first = tabs[0]
        sessionless = {"ok": False, "error": "no tool id on the tab"}
        if first["tool_id"]:
            sessionless = await try_sessionless(client, first["course_id"], first["tool_id"])
        report["sessionless_launch"] = {k: v for k, v in sessionless.items() if k != "url"}
        say(f"sessionless_launch allowed: {sessionless['ok']}")
    finally:
        await client.aclose()

    url = sessionless.get("url") or first["tab_url"]
    say(f"Launching Piazza via {'sessionless_launch' if sessionless['ok'] else 'the course tab'}...")
    result = await launch(session.storage_state, url, headed)
    report["launch"] = public(result)
    say(f"Reached a Piazza class page: {result['reached_piazza_class']}")
    say(f"Piazza cookies: {[c['name'] for c in result['piazza_cookies']]}")

    if result["piazza_cookies"]:
        status = await call_piazza(result["_cookies"], "user.status", {})
        report["user.status"] = public(status)
        say(f"user.status -> HTTP {status['status']}, error={status.get('error')!r}")

        nets = (status.get("_result") or {}).get("networks") or []
        nid = nets[0].get("id") if nets and isinstance(nets[0], dict) else None
        if nid:
            feed = await call_piazza(result["_cookies"], "network.get_my_feed",
                                     {"nid": nid, "limit": 5, "offset": 0, "sort": "updated"})
            report["network.get_my_feed"] = public(feed)
            say(f"get_my_feed -> HTTP {feed['status']}, error={feed.get('error')!r}")



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--headed", action="store_true", help="show the browser")
    asyncio.run(main(parser.parse_args().headed))
