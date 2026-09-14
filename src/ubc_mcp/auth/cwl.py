"""The CWL + Duo state machine.

Depends on a narrow PageLike protocol rather than Playwright, and takes its
clock and sleep as arguments, so every branch here is testable in
milliseconds with no browser. Task 9 supplies the real Playwright page.
"""

import asyncio
import time
from typing import Awaitable, Callable, Protocol

from .errors import CredentialsRejected, DuoCodeVariantUnsupported, DuoNotApproved
from .stores import Credentials
from .targets import ServiceTarget

Reporter = Callable[[str], Awaitable[None]]

# Verified against the live CWL page 2026-09-09 — see _dev/FINDINGS.md.
# Single selectors, not comma lists: Playwright's fill/click take the FIRST
# DOM match from a list, so a list is only ever as safe as its ordering. The
# real fields are Shibboleth's j_username/j_password, which is why the old
# `input[name='username']` candidate matched nothing at all.
USERNAME_SELECTORS = "input#username"
PASSWORD_SELECTORS = "input#password"
SUBMIT_SELECTORS = "button[name='_eventId_proceed']"
DUO_TRUST_SELECTORS = ["#trust-browser-button", "button:has-text('Yes, this is my device')"]
DUO_CODE_SELECTORS = [".verification-code", "[data-testid='verification-code']"]

PUSH_SENT_MESSAGE = "Push sent — approve it on your phone."


class PageLike(Protocol):
    @property
    def url(self) -> str: ...
    async def goto(self, url: str) -> None: ...
    async def fill(self, selector: str, value: str) -> None: ...
    async def click(self, selector: str) -> None: ...
    async def is_visible(self, selector: str) -> bool: ...


async def _any_visible(page: PageLike, selectors: list[str]) -> str | None:
    for selector in selectors:
        if await page.is_visible(selector):
            return selector
    return None


async def perform_cwl_login(
    page: PageLike,
    target: ServiceTarget,
    creds: Credentials,
    report: Reporter | None = None,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    reject_timeout: float = 12.0,
    duo_timeout: float = 180.0,
    poll_interval: float = 0.5,
) -> None:
    """Drive `page` from wherever it is to an authenticated service page.

    Assumes the caller has already navigated to `target.entry_url`. Returns
    normally on success; the caller captures storage_state afterwards.
    """
    async def say(msg: str) -> None:
        if report is not None:
            await report(msg)

    if target.is_authenticated(page.url):
        return  # the seeded session carried us all the way

    await page.fill(USERNAME_SELECTORS, creds.username)
    await page.fill(PASSWORD_SELECTORS, creds.password)
    await page.click(SUBMIT_SELECTORS)

    # Fast rejection: a correct submit advances to Duo or to the service within
    # seconds. If we are still on the IdP with a password field showing when the
    # window closes, CWL refused us — say so now rather than after a 3-minute
    # Duo wait that was never going to resolve.
    deadline = monotonic() + reject_timeout
    while monotonic() < deadline:
        if target.is_duo(page.url) or target.is_authenticated(page.url):
            break
        await sleep(poll_interval)
    else:
        # The password field still on screen means CWL refused us, rather
        # than a redirect merely being slow. Safe as a single selector now
        # that discovery pinned the real field; when this was a comma list it
        # needed splitting, because fill/click/is_visible all take the first
        # DOM match rather than any-of.
        if await page.is_visible(PASSWORD_SELECTORS):
            raise CredentialsRejected(
                "CWL rejected that username or password."
            )
        # Still on the IdP but no form: a slow redirect. Fall through.

    if target.is_authenticated(page.url):
        return  # Duo trust cookie was still valid; no push was sent

    await say(PUSH_SENT_MESSAGE)
    trusted = False
    deadline = monotonic() + duo_timeout
    while monotonic() < deadline:
        if target.is_authenticated(page.url):
            return

        if (code_sel := await _any_visible(page, DUO_CODE_SELECTORS)) is not None:
            raise DuoCodeVariantUnsupported(
                "Duo asked for an on-screen verification code, which this "
                "server cannot display. Sign in to the service once in your "
                "own browser to reset the Duo prompt, then try again."
            )

        if not trusted and (trust_sel := await _any_visible(page, DUO_TRUST_SELECTORS)) is not None:
            await say("Approved. Remembering this device.")
            await page.click(trust_sel)
            trusted = True
            # Do NOT return here. Clicking "trust this device" only starts the
            # redirect chain back through the IdP to Canvas; Canvas sets the
            # authenticated session cookie (and Duo sets its device-trust
            # cookie) partway through that chain. Returning now would let the
            # caller capture storage_state while the page is still on Duo,
            # saving a pre-login session that 401s on the first API call. Keep
            # polling until the URL lands back on an authenticated Canvas page.

        await sleep(poll_interval)

    raise DuoNotApproved(
        "The Duo push was not approved in time. Check your phone and try again."
    )
