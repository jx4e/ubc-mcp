"""Run one CWL login with a running commentary, outside pytest.

    uv run python _dev/diagnose_login.py

pytest buffers and captures output in ways that make a hanging login look
identical to a dead one. This drives the same code path directly, prints
every stage to stderr unbuffered with elapsed times, and hard-stops with a
stack dump instead of hanging forever.

Uses UBC_CWL_USERNAME/UBC_CWL_PASSWORD if set; otherwise prints a sign-in
URL for you to open. Writes nothing to ~/.ubc-mcp — it uses a temp dir.
"""

import asyncio
import faulthandler
import os
import sys
import tempfile
import time

from ubc_mcp.auth.flow import PlaywrightRunner, ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS

T0 = time.monotonic()
HARD_LIMIT = 240.0


def say(msg: str) -> None:
    print(f"[{time.monotonic() - T0:6.1f}s] {msg}", file=sys.stderr, flush=True)


class LoudSurface:
    def __init__(self) -> None:
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        say(f"surface.open(need_password={need_password}) — starting local page")
        handle = await self._inner.open(need_password=need_password)
        say("=" * 66)
        say(f"OPEN THIS: {handle.url}")
        say("=" * 66)
        return LoudHandle(handle)


class LoudHandle:
    def __init__(self, inner):
        self._inner = inner

    @property
    def url(self):
        return self._inner.url

    def reprompt(self, msg):
        say(f"page: asking for the password again — {msg}")
        self._inner.reprompt(msg)

    async def await_credentials(self):
        say("waiting for you to submit the form...")
        creds = await self._inner.await_credentials()
        say("form submitted")
        return creds

    def status(self, msg):
        say(f"page status: {msg}")
        self._inner.status(msg)

    def done(self, ok, msg):
        say(f"page done(ok={ok}): {msg}")
        self._inner.done(ok, msg)

    async def aclose(self):
        await self._inner.aclose()


class LoudRunner:
    def __init__(self) -> None:
        self._inner = PlaywrightRunner()

    async def run(self, target, creds, report, storage_state):
        seeded = bool((storage_state or {}).get("cookies"))
        say(f"launching headless Chromium (seeded={seeded}) — ~4s to start")
        t = time.monotonic()

        async def loud_report(msg):
            say(f"flow reports: {msg}")
            if report is not None:
                await report(msg)

        try:
            return await self._inner.run(target, creds, loud_report, storage_state)
        finally:
            say(f"browser closed after {time.monotonic() - t:.1f}s")


async def main() -> None:
    env_user = os.environ.get("UBC_CWL_USERNAME")
    env_pass = os.environ.get("UBC_CWL_PASSWORD")
    say(f"UBC_CWL_USERNAME set: {bool(env_user)}   UBC_CWL_PASSWORD set: {bool(env_pass)}")
    if env_user and env_pass:
        say("-> env credentials will be used; NO sign-in page is needed for the")
        say("   password, so the first output you see will be the Duo stage.")
    else:
        say("-> no env credentials; a sign-in URL will be printed in a moment.")

    d = tempfile.mkdtemp(prefix="ubc-diag-")
    say(f"scratch dir: {d}")
    surface = LoudSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(d)),
    ])

    say("calling ensure_session...")
    session = await ensure_session(
        "diagnose", CANVAS,
        sessions=FileSessionStore(d),
        credentials=credentials,
        surface=surface,
        browser=LoudRunner(),
    )
    say(f"SUCCESS — {len(session.storage_state['cookies'])} cookies captured")
    say(f"Duo trust expires: {session.duo_trust_expires_at()}")


if __name__ == "__main__":
    faulthandler.enable(file=sys.stderr)
    faulthandler.dump_traceback_later(HARD_LIMIT, exit=True, file=sys.stderr)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        say("interrupted")
    except Exception as exc:
        say(f"FAILED: {type(exc).__name__}: {exc}")
        raise
