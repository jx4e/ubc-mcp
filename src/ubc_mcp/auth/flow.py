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
from .providers import CredentialProvider
from .surface import LoginHandle, LoginSurface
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

    async def inner_text(self, selector: str) -> str | None:
        try:
            return await self._page.locator(selector).first.inner_text(timeout=300)
        except Exception:
            return None


REJECTED_TYPED_MESSAGE = "CWL rejected that username or password. Try again."
REJECTED_SAVED_MESSAGE = "CWL rejected your saved password. Enter your current one."
SIGNED_IN_MESSAGE = "Signed in. You can close this tab."


class _OnePage:
    """The single login page an ensure_session call may open.

    Shared by the password prompt and the Duo progress, so whatever the
    human is looking at is where every later message lands. Opened lazily
    by whichever needs it first — a fully silent re-login never flashes
    one up — and closed exactly once, by the flow, at the end.
    """

    def __init__(self, surface: LoginSurface) -> None:
        self._surface = surface
        self.handle: LoginHandle | None = None
        self._asked = False
        self.rejected = False  # the flow sets this when CWL refused a password

    async def ask(self) -> Credentials:
        """AskHuman for the credential providers."""
        reason = None
        if self.rejected:
            # A password the human typed here gets "try again"; one that came
            # from the file or the environment was never seen by them.
            reason = REJECTED_TYPED_MESSAGE if self._asked else REJECTED_SAVED_MESSAGE
        if self.handle is None:
            self.handle = await self._surface.open(need_password=True)
            if reason is not None:
                self.handle.status(reason)
        else:
            self.handle.reprompt(reason or "Enter your CWL password.")
        self._asked = True
        return await self.handle.await_credentials()

    async def report(self, msg: str) -> None:
        """Reporter for cwl.py: progress the human must see."""
        if self.handle is None:
            self.handle = await self._surface.open(need_password=False)
        self.handle.status(msg)

    async def finish(self, ok: bool, msg: str) -> None:
        if self.handle is None:
            return
        self.handle.done(ok, msg)
        # The page polls every 800ms; give it one poll to show the final
        # message before the server goes away underneath it.
        await asyncio.sleep(1.0)

    async def aclose(self) -> None:
        if self.handle is not None:
            await self.handle.aclose()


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
    page = _OnePage(surface)
    try:
        for attempt in (1, 2):
            creds = await credentials.provide(
                user_id, f"sign in to {target.name}", page.ask
            )
            try:
                state = await browser.run(target, creds, page.report, seed)
            except CredentialsRejected:
                # Whichever provider served this password is asked to forget
                # it (see ChainCredentialProvider), then the flow asks once
                # more — on the same page, if one is open. The retry runs at
                # most once, so a repeatedly wrong password cannot loop.
                if attempt == 2:
                    raise
                await credentials.forget(user_id)
                page.rejected = True
                continue

            session = Session(
                user_id=user_id,
                service=target.name,
                storage_state=state,
                created_at=datetime.now(UTC),
            )
            sessions.save(session)
            await page.finish(True, SIGNED_IN_MESSAGE)
            return session

        raise CredentialsRejected("CWL rejected that username or password.")
    except UbcAuthError as exc:
        try:
            # Reporting the failure to the page must never obscure the
            # failure itself: if done() (or the poll-visibility sleep)
            # raises, swallow it here rather than let it replace the
            # UbcAuthError we are already propagating.
            await page.finish(False, str(exc))
        except Exception:
            pass
        raise
    finally:
        await page.aclose()
