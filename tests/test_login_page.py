"""The sign-in page as a human sees it, driven in headless Chromium.

test_login_ui.py covers the HTTP contract; this file covers what the page's
own script does with it: which of form / spinner / message is on screen in
each state, and that the page survives a wrong password without a new link.
"""

import asyncio
from contextlib import asynccontextmanager

from playwright.async_api import async_playwright, expect

from ubc_mcp.auth.login_ui import CHECKING_MESSAGE, LocalLoginSurface


@asynccontextmanager
async def _open(need_password: bool):
    handle = await LocalLoginSurface().open(need_password=need_password)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page()
                await page.goto(handle.url)
                yield handle, page
            finally:
                await browser.close()
    finally:
        await handle.aclose()


async def _submit(page, password="hunter2"):
    await page.fill("#u", "jakeg")
    await page.fill("#p", password)
    await page.click("button[type=submit]")


async def test_password_page_starts_with_the_form_and_no_spinner():
    async with _open(need_password=True) as (_, page):
        await expect(page.locator("#f")).to_be_visible()
        await expect(page.locator("#spin")).to_be_hidden()


async def test_submitting_shows_the_spinner_and_the_checking_message():
    async with _open(need_password=True) as (handle, page):
        waiter = asyncio.create_task(handle.await_credentials())
        await _submit(page)
        await waiter
        await expect(page.locator("#f")).to_be_hidden()
        await expect(page.locator("#spin")).to_be_visible()
        await expect(page.locator("#msg")).to_have_text(CHECKING_MESSAGE)


async def test_a_status_update_replaces_the_message_and_keeps_the_spinner():
    async with _open(need_password=True) as (handle, page):
        waiter = asyncio.create_task(handle.await_credentials())
        await _submit(page)
        await waiter
        handle.status("Check your phone and approve the Duo push.")
        await expect(page.locator("#msg")).to_have_text(
            "Check your phone and approve the Duo push."
        )
        await expect(page.locator("#spin")).to_be_visible()


async def test_done_stops_the_spinner_and_shows_the_outcome():
    async with _open(need_password=True) as (handle, page):
        waiter = asyncio.create_task(handle.await_credentials())
        await _submit(page)
        await waiter
        handle.done(True, "Signed in. You can close this tab.")
        await expect(page.locator("#msg")).to_have_text("Signed in. You can close this tab.")
        await expect(page.locator("#msg")).to_have_class("ok")
        await expect(page.locator("#spin")).to_be_hidden()
        await expect(page.locator("#f")).to_be_hidden()


async def test_reprompt_brings_the_form_back_with_the_reason_and_accepts_a_retry():
    async with _open(need_password=True) as (handle, page):
        waiter = asyncio.create_task(handle.await_credentials())
        await _submit(page, password="wrong")
        await waiter
        handle.reprompt("CWL rejected that username or password. Try again.")
        await expect(page.locator("#f")).to_be_visible()
        await expect(page.locator("#spin")).to_be_hidden()
        await expect(page.locator("#msg")).to_have_text(
            "CWL rejected that username or password. Try again."
        )
        await expect(page.locator("#p")).to_have_value("")

        waiter = asyncio.create_task(handle.await_credentials())
        await page.fill("#p", "right")
        await page.click("button[type=submit]")
        got = await asyncio.wait_for(waiter, timeout=5)
        assert got.password == "right"
        await expect(page.locator("#spin")).to_be_visible()


async def test_status_only_page_shows_the_spinner_and_no_form():
    async with _open(need_password=False) as (_, page):
        await expect(page.locator("#f")).to_be_hidden()
        await expect(page.locator("#spin")).to_be_visible()
        await expect(page.locator("#msg")).to_have_text("Waiting for Duo…")
