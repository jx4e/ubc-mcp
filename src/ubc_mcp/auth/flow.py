"""Orchestration: probe first, browser only if needed, rotate a stale password
exactly once.

Everything that touches Playwright lives here, behind BrowserRunner, so the
state machine in cwl.py stays browserless and instantly testable.
"""

import asyncio
from datetime import UTC, datetime
from typing import Protocol

import httpx

from .cwl import Reporter, perform_cwl_login
from .errors import CredentialsRejected, ServiceUnreachable, UbcAuthError
from .providers import CredentialProvider, LoginHandle, LoginSurface
from .session import Session
from .stores import Credentials, SessionStore
from .targets import ServiceTarget

CHROMIUM_ARGS = ["--disable-blink-features=AutomationControlled"]
PROBE_TIMEOUT = 10.0


async def probe_session(
    session: Session,
    target: ServiceTarget,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """True when the stored session still works.

    Follows no redirects on purpose: UBC services bounce unauthenticated
    requests to the identity provider rather than returning 401, so a 302 is
    the usual expiry signal and following it would look like success.
    """
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=PROBE_TIMEOUT, follow_redirects=False)
    try:
        # Built as a request (rather than passing cookies= to client.get, which
        # httpx deprecates) so the jar's own domain matching decides which
        # cookies apply to this host, without mutating the client's cookie jar.
        request = client.build_request("GET", target.session_probe)
        session.cookies().set_cookie_header(request)
        response = await client.send(request, follow_redirects=False)
        return 200 <= response.status_code < 300
    except httpx.HTTPError:
        return False
    finally:
        if owns_client:
            await client.aclose()


class BrowserRunner(Protocol):
    async def run(
        self,
        target: ServiceTarget,
        creds: Credentials,
        report: Reporter | None,
        storage_state: dict | None,
    ) -> dict:
        """Perform one full login and return the resulting storage_state."""
        ...


class PlaywrightRunner:
    """The real browser. Headless, always."""

    async def run(
        self,
        target: ServiceTarget,
        creds: Credentials,
        report: Reporter | None,
        storage_state: dict | None,
    ) -> dict:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=CHROMIUM_ARGS)
            try:
                context = await browser.new_context(
                    storage_state=storage_state,
                    viewport={"width": 1400, "height": 900},
                )
                page = await context.new_page()
                try:
                    await page.goto(target.entry_url, wait_until="domcontentloaded")
                except Exception as exc:
                    raise ServiceUnreachable(
                        f"Could not reach {target.name}. Check your connection."
                    ) from exc
                await perform_cwl_login(_PlaywrightPage(page), target, creds, report)
                return await context.storage_state()
            finally:
                await browser.close()


class _PlaywrightPage:
    """Adapts a Playwright Page to the PageLike protocol cwl.py expects."""

    def __init__(self, page) -> None:
        self._page = page

    @property
    def url(self) -> str:
        return self._page.url

    async def goto(self, url: str) -> None:
        await self._page.goto(url, wait_until="domcontentloaded")

    async def fill(self, selector: str, value: str) -> None:
        await self._page.fill(selector, value)

    async def click(self, selector: str) -> None:
        await self._page.click(selector)

    async def is_visible(self, selector: str) -> bool:
        try:
            return await self._page.locator(selector).first.is_visible(timeout=300)
        except Exception:
            return False


async def ensure_session(
    user_id: str,
    target: ServiceTarget,
    *,
    sessions: SessionStore,
    credentials: CredentialProvider,
    surface: LoginSurface,
    browser: BrowserRunner | None = None,
) -> Session:
    """Return a working session, doing the least work that achieves one."""
    browser = browser or PlaywrightRunner()

    stored = sessions.load(user_id, target.name)
    if stored is not None and await probe_session(stored, target):
        return stored

    seed = stored.storage_state if stored is not None else None
    handle: LoginHandle | None = None

    async def report(msg: str) -> None:
        """Open the page only once there is something a human must see, so a
        fully silent re-login never flashes one up."""
        nonlocal handle
        if handle is None:
            handle = await surface.open(need_password=False)
        handle.status(msg)

    came_from_storage = True
    try:
        for attempt in (1, 2):
            creds = await credentials.provide(
                user_id, reason=f"sign in to {target.name}"
            )
            try:
                state = await browser.run(target, creds, report, seed)
            except CredentialsRejected:
                # The password that reached this point came from whichever
                # provider served it (env, file, or a fresh prompt) — the
                # `credentials` argument is typically a ChainCredentialProvider
                # (see providers.py) that tries them in order and remembers
                # only the one that actually answered. A rejection means that
                # provider's value is wrong, so `forget` is asked to act on
                # it alone: an env override that is wrong does not destroy a
                # perfectly good stored file password, and a stored password
                # that is wrong does get deleted so the retry can ask a human
                # for a current one. The retry runs at most once, so a
                # repeatedly wrong password cannot loop.
                if attempt == 2 or not came_from_storage:
                    raise
                await credentials.forget(user_id)
                came_from_storage = False
                continue

            session = Session(
                user_id=user_id,
                service=target.name,
                storage_state=state,
                created_at=datetime.now(UTC),
            )
            sessions.save(session)
            if handle is not None:
                handle.done(True, "Signed in. You can close this tab.")
                # The page polls every 800ms; give it one poll to show the
                # final message before the server goes away underneath it.
                await asyncio.sleep(1.0)
            return session

        raise CredentialsRejected("CWL rejected that username or password.")
    except UbcAuthError as exc:
        if handle is not None:
            try:
                # Reporting the failure to the page must never obscure the
                # failure itself: if done() (or the poll-visibility sleep)
                # raises, swallow it here rather than let it replace the
                # UbcAuthError we are already propagating.
                handle.done(False, str(exc))
                await asyncio.sleep(1.0)
            except Exception:
                pass
        raise
    finally:
        if handle is not None:
            await handle.aclose()
