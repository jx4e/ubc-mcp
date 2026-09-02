"""The one thing a human ever sees.

A throwaway Starlette app on 127.0.0.1:0, reachable only at /login/<token>,
which collects the password (when needed) and then live-reports progress
through the Duo step. It shuts down as soon as the login resolves.

Access logging is off and no handler logs a form body: the POST here carries
a CWL password.
"""

import asyncio
import html
import secrets
import time

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .errors import LoginCancelled
from .stores import Credentials

_PAGE = """<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>UBC sign-in</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0;
         display: grid; place-items: center; min-height: 100vh; }}
  .card {{ width: min(380px, 90vw); padding: 2rem;
           border: 1px solid rgba(128,128,128,.35); border-radius: 12px; }}
  h1 {{ font-size: 1.1rem; margin: 0 0 1.25rem; }}
  label {{ display: block; font-size: .85rem; margin: .75rem 0 .25rem; }}
  input {{ width: 100%; padding: .55rem; font-size: 1rem; box-sizing: border-box;
           border: 1px solid rgba(128,128,128,.5); border-radius: 6px;
           background: transparent; color: inherit; }}
  button {{ width: 100%; margin-top: 1.25rem; padding: .6rem; font-size: 1rem;
            border: 0; border-radius: 6px; cursor: pointer;
            background: #0b5fff; color: #fff; }}
  #msg {{ margin-top: 1rem; font-size: .9rem; opacity: .85; }}
</style>
<div class="card">
  <h1>Sign in to UBC</h1>
  <form id="f" style="display:{form_display}">
    <label for="u">CWL username</label>
    <input id="u" name="username" autocomplete="username" autofocus>
    {password_field}
    <button type="submit">Sign in</button>
  </form>
  <div id="msg">{initial_message}</div>
</div>
<script>
const base = {base!r};
const form = document.getElementById('f');
const msg = document.getElementById('msg');
if (form) form.addEventListener('submit', async (e) => {{
  e.preventDefault();
  form.style.display = 'none';
  msg.textContent = 'Signing in\\u2026';
  await fetch(base + '/credentials', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/x-www-form-urlencoded'}},
    body: new URLSearchParams(new FormData(form)),
  }});
  msg.textContent = 'Password received. Sign-in continues \\u2014 you can close this tab.';
}});
setInterval(async () => {{
  try {{
    const r = await fetch(base + '/status');
    if (!r.ok) return;
    const s = await r.json();
    if (s.message) msg.textContent = s.message;
    if (s.state !== 'pending' && form) form.style.display = 'none';
  }} catch (_) {{}}
}}, 800);
</script>
"""


class LocalLoginHandle:
    def __init__(self, *, need_password: bool, ttl_seconds: float) -> None:
        self._need_password = need_password
        self._token = secrets.token_urlsafe(32)
        self._expires_at = time.monotonic() + ttl_seconds
        self._creds: asyncio.Future[Credentials] = asyncio.get_running_loop().create_future()
        # No production caller of open()/start() is guaranteed to ever await
        # await_credentials() (ensure_session's status-only handle is the
        # common case), so an expiry or an aclose() below may resolve this
        # future with nobody listening. Retrieve any exception ourselves so
        # asyncio never logs "Future exception was never retrieved".
        self._creds.add_done_callback(lambda f: f.cancelled() or f.exception())
        self._submitted = False
        self._state = "pending"
        self._message = (
            "" if need_password else "Waiting for Duo…"
        )
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None
        self._expiry_task: asyncio.Task | None = None
        self._port: int | None = None

    # --- LoginHandle protocol ---

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}/login/{self._token}"

    async def await_credentials(self) -> Credentials:
        return await self._creds

    def status(self, msg: str) -> None:
        self._message = msg

    def done(self, ok: bool, msg: str) -> None:
        self._state = "ok" if ok else "error"
        self._message = msg

    # --- lifecycle ---

    async def start(self) -> None:
        app = Starlette(routes=[
            Route("/login/{token}", self._page),
            Route("/login/{token}/credentials", self._post_credentials, methods=["POST"]),
            Route("/login/{token}/status", self._status),
        ])
        config = uvicorn.Config(
            app, host="127.0.0.1", port=0,
            log_level="critical", access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:
            await asyncio.sleep(0.01)
        self._port = self._server.servers[0].sockets[0].getsockname()[1]
        self._expiry_task = asyncio.create_task(self._expire())

    async def _expire(self) -> None:
        """Release await_credentials at the TTL even if nobody ever submits
        the form and nobody calls aclose(). Without this, a human who opens
        the page, walks away, and lets it 410 leaves the tool call — and
        whatever is blocked on await_credentials() — waiting forever."""
        remaining = self._expires_at - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)
        if not self._creds.done():
            self._creds.set_exception(
                LoginCancelled("This sign-in link expired before it was used.")
            )

    async def aclose(self) -> None:
        if self._expiry_task is not None:
            self._expiry_task.cancel()
            try:
                await self._expiry_task
            except asyncio.CancelledError:
                pass
        if not self._creds.done():
            self._creds.set_exception(LoginCancelled("The login page closed before sign-in finished."))
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()

    # --- routes ---

    def _check(self, request: Request) -> Response | None:
        if not secrets.compare_digest(
            request.path_params["token"].encode(), self._token.encode()
        ):
            return Response("Not found", status_code=404)
        if time.monotonic() > self._expires_at:
            return Response("This sign-in link has expired.", status_code=410)
        return None

    async def _page(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        password_field = (
            '<label for="p">CWL password</label>\n'
            '    <input id="p" name="password" type="password" autocomplete="current-password">'
            if self._need_password else ""
        )
        return HTMLResponse(_PAGE.format(
            form_display="block" if self._need_password else "none",
            initial_message=html.escape(self._message),
            password_field=password_field,
            base=f"/login/{self._token}",
        ))

    async def _post_credentials(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        if self._submitted:
            return JSONResponse({"error": "already submitted"}, status_code=409)
        self._submitted = True
        form = await request.form()
        if not self._creds.done():
            self._creds.set_result(
                Credentials(str(form.get("username", "")), str(form.get("password", "")))
            )
        self._message = "Signing in…"
        return JSONResponse({"ok": True})

    async def _status(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        return JSONResponse({
            "state": self._state,
            "message": self._message,
            "need_password": self._need_password and not self._submitted,
        })


class LocalLoginSurface:
    """LoginSurface backed by a loopback page. The only class that knows the
    human-facing surface is local."""

    def __init__(self, ttl_seconds: float = 300.0) -> None:
        self._ttl = ttl_seconds

    async def open(self, *, need_password: bool) -> LocalLoginHandle:
        handle = LocalLoginHandle(need_password=need_password, ttl_seconds=self._ttl)
        await handle.start()
        return handle
