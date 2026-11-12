"""The CWL + Duo state machine.

Depends on a narrow PageLike protocol rather than Playwright, and takes its
clock and sleep as arguments, so every branch here is testable in
milliseconds with no browser. Task 9 supplies the real Playwright page.
"""

import asyncio
import re
import time
from typing import Awaitable, Callable, Protocol

from .errors import CredentialsRejected, DuoNotApproved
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
# Duo Verified Push: the prompt shows a short number that has to be typed
# into Duo Mobile before the push can be approved. Tried in order; the body
# text is the fallback in case Duo renames the element.
DUO_CODE_SELECTORS = [".verification-code", "[data-testid='verification-code']"]
DUO_CODE_PATTERN = re.compile(r"\b(\d{3,8})\b")
# "Enter code in Duo Mobile" followed (within a line or two) by the number.
DUO_CODE_TEXT_PATTERN = re.compile(
    r"enter (?:the |this )?code[^\n]*\n(?:[^\n\d]*\n){0,2}\s*(\d{3,8})\b",
    re.IGNORECASE,
)

PUSH_SENT_MESSAGE = "Push sent — approve it on your phone."


def code_message(code: str) -> str:
    return f"Duo code: {code} — enter it in Duo Mobile on your phone to approve."


class PageLike(Protocol):
    @property
    def url(self) -> str: ...
    async def goto(self, url: str) -> None: ...
    async def fill(self, selector: str, value: str) -> None: ...
    async def click(self, selector: str) -> None: ...
    async def is_visible(self, selector: str) -> bool: ...
    async def inner_text(self, selector: str) -> str | None: ...


async def _any_visible(page: PageLike, selectors: list[str]) -> str | None:
    for selector in selectors:
        if await page.is_visible(selector):
            return selector
    return None


async def _duo_code(page: PageLike) -> str | None:
    """The Verified Push code on screen, or None if Duo is not showing one."""
    for selector in DUO_CODE_SELECTORS:
        if await page.is_visible(selector):
            text = await page.inner_text(selector) or ""
            if (m := DUO_CODE_PATTERN.search(text)) is not None:
                return m.group(1)
    body = await page.inner_text("body") or ""
    if (m := DUO_CODE_TEXT_PATTERN.search(body)) is not None:
        return m.group(1)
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
    shown_code: str | None = None
    deadline = monotonic() + duo_timeout
    while monotonic() < deadline:
        if target.is_authenticated(page.url):
            return

        # Duo may show a fresh code if the push is resent, so report each
        # distinct one rather than only the first.
        if not trusted and (code := await _duo_code(page)) is not None and code != shown_code:
            await say(code_message(code))
            shown_code = code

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
