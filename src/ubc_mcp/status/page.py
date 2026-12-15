"""The local status page: what works, where ubc-mcp is installed, and the
buttons to sign in, sign out, forget this device, or make it available in
every Claude Code project.

One Starlette app per MCP server process, served by uvicorn on 127.0.0.1 at a
random port, started the first time a tool asks for the URL and kept until
the process ends. Every path lives under /status/<token>; anything else is
404. Action endpoints are POSTs that also need an Origin header that is
absent or equal to our own origin, so another site in the browser can't
press the buttons. Once a port is bound, the Host header must also be
127.0.0.1:<port>: a page opened as localhost:<port> is redirected there (its
POSTs would fail the Origin check), and any other Host is 404, which stops a
DNS-rebinding site from talking to us under its own name. Before a port is
bound (tests drive app() directly through ASGI) there is no "our origin", so
the Host isn't checked and any Origin header is refused.

The sign-in window only ever opens because the user clicked the button.
Nothing here logs, and no response carries a password, cookie value or
storage_state: /state is built from snapshot.build_status, which only
reports dates and states.
"""

from __future__ import annotations

import asyncio
import secrets
import time
import webbrowser
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from ..auth.errors import ServiceUnreachable, SignInInProgress, UbcAuthError
from ..auth.flow import probe_session
from ..auth.manual import SIGN_IN_TIMEOUT, SignInLock, SignInWindow, forget_device, sign_in
from ..auth.stores import SessionStore
from ..auth.targets import CANVAS
from .installs import ConfigChanged, detect_installs, enable_user_scope, this_server_entry
from .snapshot import build_status

REOPEN_AFTER = 300.0  # seconds between unforced auto-opens
PROBE_CACHE_FOR = 30.0  # the page polls every 1.5 s; Canvas needn't hear about it

ELSEWHERE_MESSAGE = "Sign-in already in progress in another window."
RUNNING_MESSAGE = "A window opened on UBC's login page. Sign in and approve Duo there."
DOWNLOADING_MESSAGE = (
    "Downloading the browser to sign in with. This happens once and takes "
    "about a minute."
)
OK_MESSAGE = "You're signed in. You can close this page and go back to Claude."
GENERIC_ERROR = "Something went wrong signing in. Try again."
SCOPE_DONE = "Done. Restart Claude Code to use it in every project."
SCOPE_CHANGED = "Claude Code's settings changed while saving. Try again."
SCOPE_FAILED = "Couldn't update Claude Code's settings."
START_FAILED = "Couldn't start the UBC status page."

_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",  # the URL carries the token
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def _json(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=_HEADERS)


def _not_found(*_args) -> Response:
    return Response("Not found", status_code=404, headers=_HEADERS)


class StatusPage:
    def __init__(
        self,
        *,
        user_id: str,
        sessions: SessionStore,
        root: Path,
        claude_json: Path,
        desktop_json: Path,
        window: SignInWindow,
        open_browser: Callable[[str], bool] = webbrowser.open,
        clock: Callable[[], float] = time.monotonic,
        probe=probe_session,
        sign_in_timeout: float = SIGN_IN_TIMEOUT,
    ) -> None:
        self._user_id = user_id
        self._sessions = sessions
        self._root = Path(root)
        self._claude_json = Path(claude_json)
        self._desktop_json = Path(desktop_json)
        self._window = window
        if hasattr(window, "on_event"):
            window.on_event = self._on_window_event
        self._open_browser = open_browser
        self._clock = clock
        self._probe = probe
        self._timeout = sign_in_timeout
        self._lock = SignInLock(self._root / "sign-in.lock")

        self.token = secrets.token_urlsafe(32)
        self.port: int | None = None  # set once uvicorn binds; defines our Origin
        self._server: uvicorn.Server | None = None
        self._serve_task: asyncio.Task | None = None
        self._starting = asyncio.Lock()

        self.sign_in_task: asyncio.Task | None = None
        self._state = "idle"
        self._message = ""

        self._last_open: float | None = None
        self._finished_since_open = False

        # (session created_at, result, when) for the Canvas probe. The result
        # is a bool or the ServiceUnreachable it raised: an outage is cached
        # too, so an offline page doesn't retry Canvas every 1.5 s.
        self._probe_cache: tuple[object, bool | ServiceUnreachable, float] | None = None
        self._probe_lock = asyncio.Lock()

    @property
    def _base(self) -> str:
        return f"/status/{self.token}"

    # --- lifecycle ---

    async def url(self) -> str:
        async with self._starting:
            if self._server is None:
                await self._start()
        return f"http://127.0.0.1:{self.port}{self._base}"

    @staticmethod
    async def _serve(server: uvicorn.Server) -> BaseException | None:
        """uvicorn calls sys.exit(1) inside serve() when it can't bind, and a
        SystemExit escaping a task would take the whole event loop down with
        it. Hand any failure back as a value instead."""
        try:
            await server.serve()
        except asyncio.CancelledError:
            raise
        except BaseException as exc:  # noqa: BLE001 - includes SystemExit
            return exc
        return None

    async def _start(self) -> None:
        config = uvicorn.Config(
            self.app(), host="127.0.0.1", port=0,
            log_level="critical", access_log=False,
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(self._serve(server))
        self._server, self._serve_task = server, task
        try:
            while not server.started:
                if task.done():  # failed, or returned without ever starting
                    raise UbcAuthError(START_FAILED)
                await asyncio.sleep(0.01)
            self.port = server.servers[0].sockets[0].getsockname()[1]
        except BaseException:
            # Leave nothing half-started, so the next call tries again.
            server.should_exit = True
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._server = self._serve_task = None
            self.port = None
            raise

    async def open(self, *, force: bool) -> str:
        url = await self.url()
        now = self._clock()
        due = (
            force
            or self._last_open is None
            or now - self._last_open >= REOPEN_AFTER
            or self._finished_since_open
        )
        if due:
            # Claim the open before awaiting the browser, so a concurrent
            # unforced open sees it and doesn't open a second tab.
            previous = (self._last_open, self._finished_since_open)
            self._last_open, self._finished_since_open = now, False
            opened = False
            try:
                opened = await asyncio.to_thread(self._open_browser, url)
            finally:
                if not opened:
                    # Only a successful open counts. Keep a finish that
                    # landed while we were waiting.
                    self._last_open = previous[0]
                    self._finished_since_open = previous[1] or self._finished_since_open
        return url

    async def aclose(self) -> None:
        if self.sign_in_task is not None and not self.sign_in_task.done():
            self.sign_in_task.cancel()
            await asyncio.gather(self.sign_in_task, return_exceptions=True)
        if self._server is not None:
            self._server.should_exit = True
        if self._serve_task is not None:
            try:
                await asyncio.wait_for(self._serve_task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._serve_task.cancel()

    # --- app ---

    def app(self) -> Starlette:
        base = "/status/{token}"
        return Starlette(
            routes=[
                Route(base, self._page),
                Route(base + "/state", self._get_state),
                Route(base + "/sign-in", self._post_sign_in, methods=["POST"]),
                Route(base + "/sign-out", self._post_sign_out, methods=["POST"]),
                Route(base + "/forget-device", self._post_forget, methods=["POST"]),
                Route(base + "/enable-user-scope", self._post_enable, methods=["POST"]),
            ],
            exception_handlers={404: _not_found, 405: _not_found},
        )

    def _check(self, request: Request, *, action: bool = False) -> Response | None:
        if self.port is not None:
            host = request.headers.get("host", "").lower()
            if host == f"localhost:{self.port}" and not action:
                target = f"http://127.0.0.1:{self.port}{request.url.path}"
                if request.url.query:
                    target += "?" + request.url.query
                return RedirectResponse(target, status_code=307, headers=_HEADERS)
            if host != f"127.0.0.1:{self.port}":
                return _not_found()  # DNS rebinding: someone else's name for us
        if not secrets.compare_digest(
            request.path_params["token"].encode(), self.token.encode()
        ):
            return _not_found()
        if action:
            origin = request.headers.get("origin")
            ours = f"http://127.0.0.1:{self.port}" if self.port is not None else None
            if origin is not None and origin != ours:
                return Response("Forbidden", status_code=403, headers=_HEADERS)
        return None

    # --- probe cache ---

    async def _cached_probe(self, session, target) -> bool:
        async with self._probe_lock:
            now = self._clock()
            cached = self._probe_cache
            if cached and cached[0] == session.created_at and now - cached[2] < PROBE_CACHE_FOR:
                result = cached[1]
            else:
                try:
                    result = await self._probe(session, target)
                except ServiceUnreachable as exc:
                    result = exc
                self._probe_cache = (session.created_at, result, now)
            if isinstance(result, ServiceUnreachable):
                raise ServiceUnreachable(str(result))
            return result

    def _invalidate(self) -> None:
        self._probe_cache = None

    # --- routes ---

    async def _page(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        text = (files("ubc_mcp.status") / "page.html").read_text(encoding="utf-8")
        return HTMLResponse(text.replace("__BASE_PATH__", self._base), headers=_HEADERS)

    async def _get_state(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        status = await build_status(
            self._user_id,
            sessions=self._sessions,
            root=self._root,
            installs=lambda: detect_installs(self._claude_json, self._desktop_json),
            probe=self._cached_probe,
        )
        working = status["canvas"]["state"] == "working"
        if self._state == "elsewhere":
            if working:
                self._set("ok", OK_MESSAGE)
            elif not self._lock.held_elsewhere():
                self._set("idle", "")
        elif self._state == "ok" and not working:
            self._set("idle", "")  # signed out or ran out since
        status["sign_in"] = {"state": self._state, "message": self._message}
        return _json(status)

    def _set(self, state: str, message: str) -> None:
        self._state, self._message = state, message

    def _on_window_event(self, name: str) -> None:
        if not self._running():
            return
        if name == "downloading":
            self._set("downloading", DOWNLOADING_MESSAGE)
        elif name == "opened":
            self._set("running", RUNNING_MESSAGE)

    def _running(self) -> bool:
        return self.sign_in_task is not None and not self.sign_in_task.done()

    def sign_in_busy(self) -> bool:
        """A sign-in is running here or in another process. Cheap: never
        starts the server."""
        return self._running() or self._lock.held_elsewhere()

    async def _post_sign_in(self, request: Request) -> Response:
        if (bad := self._check(request, action=True)) is not None:
            return bad
        if self._running():
            return _json({"error": "in_progress"}, 409)
        if self._lock.held_elsewhere():
            self._set("elsewhere", ELSEWHERE_MESSAGE)
            return _json({"error": "elsewhere"}, 409)
        self._set("running", RUNNING_MESSAGE)
        self.sign_in_task = asyncio.create_task(self._run_sign_in())
        return _json({"ok": True}, 202)

    async def _run_sign_in(self) -> None:
        try:
            await sign_in(
                self._user_id, CANVAS,
                sessions=self._sessions, window=self._window, root=self._root,
                probe=self._probe, timeout=self._timeout,
            )
            self._set("ok", OK_MESSAGE)
        except SignInInProgress:
            self._set("elsewhere", ELSEWHERE_MESSAGE)
        except UbcAuthError as exc:
            self._set("error", str(exc))
        except asyncio.CancelledError:
            self._set("idle", "")
            raise
        except Exception:  # noqa: BLE001 - never show a raw Playwright message
            self._set("error", GENERIC_ERROR)
        finally:
            self._invalidate()
            self._finished_since_open = True

    def _sign_out(self) -> None:
        for service in (CANVAS.name, "piazza"):
            self._sessions.delete(self._user_id, service)
        self._invalidate()
        if not self._running():
            self._set("idle", "")

    async def _post_sign_out(self, request: Request) -> Response:
        if (bad := self._check(request, action=True)) is not None:
            return bad
        self._sign_out()
        return _json({"ok": True, "message": "Signed out."})

    async def _post_forget(self, request: Request) -> Response:
        if (bad := self._check(request, action=True)) is not None:
            return bad
        if self.sign_in_busy():
            return _json(
                {"error": "in_progress",
                 "message": "Finish or close the sign-in window first."},
                409,
            )
        self._sign_out()
        forget_device(self._root)
        return _json({"ok": True, "message": "Signed out and forgot this device."})

    async def _post_enable(self, request: Request) -> Response:
        if (bad := self._check(request, action=True)) is not None:
            return bad
        try:
            enable_user_scope(self._claude_json, this_server_entry())
        except ConfigChanged:
            return _json({"message": SCOPE_CHANGED}, 409)
        except (ValueError, RecursionError, OSError):
            return _json({"message": SCOPE_FAILED}, 500)
        return _json({"ok": True, "message": SCOPE_DONE})
