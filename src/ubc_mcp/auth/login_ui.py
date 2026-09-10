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

# Shown the moment the password is submitted. The browser launch and the
# CWL submit take several seconds before the flow knows whether Duo will
# be involved, so the page says so rather than sitting silent.
CHECKING_MESSAGE = "Signing in… checking whether Duo is needed."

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
  [hidden] {{ display: none !important; }}
  #spin {{ width: 1.5rem; height: 1.5rem; margin: .25rem auto 0; border-radius: 50%;
           border: 3px solid rgba(128,128,128,.3); border-top-color: #0b5fff;
           animation: turn .9s linear infinite; }}
  @keyframes turn {{ to {{ transform: rotate(360deg); }} }}
  @media (prefers-reduced-motion: reduce) {{ #spin {{ animation-duration: 2s; }} }}
  #msg {{ margin-top: 1rem; font-size: .9rem; opacity: .85; text-align: center;
          min-height: 1.5em; }}
  #msg.ok {{ color: #1a7f37; opacity: 1; }}
  #msg.error {{ color: #c62828; opacity: 1; }}
  #msg.ok::before {{ content: "\\2713\\00a0 "; }}
  #msg.error::before {{ content: "\\2717\\00a0 "; }}
</style>
<div class="card">
  <h1>Sign in to UBC</h1>
  <form id="f"{form_hidden}>
    <label for="u">CWL username</label>
    <input id="u" name="username" autocomplete="username" autofocus>
    <label for="p">CWL password</label>
    <input id="p" name="password" type="password" autocomplete="current-password">
    <button type="submit">Sign in</button>
  </form>
  <div id="spin"{spin_hidden}></div>
  <div id="msg">{initial_message}</div>
</div>
<script>
const base = {base!r};
const form = document.getElementById('f');
const pw = document.getElementById('p');
const spin = document.getElementById('spin');
const msg = document.getElementById('msg');
let timer = null;
let inflight = false;

// One function decides what is on screen, from one status object. The
// page never reasons about history: the server's /status is the truth,
// and the only local render is the optimistic one right after submit.
function render(s) {{
  const pending = s.state === 'pending';
  const showForm = pending && s.need_password;
  if (showForm && form.hidden) {{ pw.value = ''; pw.focus(); }}
  form.hidden = !showForm;
  spin.hidden = !pending || showForm;
  msg.textContent = s.message;
  msg.className = pending ? '' : s.state;
  if (!pending && timer) {{ clearInterval(timer); timer = null; }}
}}

form.addEventListener('submit', async (e) => {{
  e.preventDefault();
  const body = new URLSearchParams(new FormData(form));
  inflight = true;  // a poll landing before the POST would re-show the form
  render({{state: 'pending', need_password: false, message: {checking!r}}});
  try {{
    await fetch(base + '/credentials', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/x-www-form-urlencoded'}},
      body,
    }});
  }} catch (_) {{}}
  inflight = false;
}});

timer = setInterval(async () => {{
  if (inflight) return;
  try {{
    const r = await fetch(base + '/status');
    if (!r.ok) return;
    render(await r.json());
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

    def reprompt(self, msg: str) -> None:
        """Ask for the password again on this same page. Re-arms the form,
        shows `msg` as the reason, and replaces the waiter so the next
        await_credentials() blocks on the next submission."""
        self._need_password = True
        self._submitted = False
        self._message = msg
        self._creds = asyncio.get_running_loop().create_future()
        self._creds.add_done_callback(lambda f: f.cancelled() or f.exception())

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
        # The form is always in the page (a reprompt may need it later); the
        # server only decides what is visible on first paint. After that the
        # page's own script renders from /status.
        return HTMLResponse(_PAGE.format(
            form_hidden="" if self._need_password else " hidden",
            spin_hidden=" hidden" if self._need_password else "",
            initial_message=html.escape(self._message),
            base=f"/login/{self._token}",
            checking=CHECKING_MESSAGE,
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
        self._message = CHECKING_MESSAGE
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
