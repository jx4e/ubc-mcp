"""Walk the Canvas CWL login once and capture what the auth module needs.

    uv run python _dev/discover_canvas.py

Headed on purpose — this is a developer tool, never imported by the package,
and watching the pages is the point. Prompts for your CWL password in your own
terminal, holds it in memory for one login, and writes it nowhere.

Answers the questions the module currently guesses at:
  1. the URL sequence from canvas.ubc.ca to an authenticated page
  2. which CWL form selectors actually match, and how many elements each
     comma-joined candidate list resolves to (Playwright's fill/click take the
     FIRST match, so a list matching 2+ elements is a latent bug)
  3. the Duo host and the exact "trust this browser" selector
  4. what distinguishes an authenticated page from the login page
  5. a session_probe endpoint, and CRITICALLY what it returns when NOT
     authenticated — if it answers 200 with an HTML login body, the module's
     probe would report dead sessions as live forever
  6. cookie names, domains and expiries (never values), including how long the
     CWL identity-provider session lasts

Output: _dev/fixtures/discovery.json plus per-stage HTML and screenshots.
"""

import asyncio
import getpass
import json
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

OUT = Path(__file__).parent / "fixtures"
ENTRY = "https://canvas.ubc.ca/"
IDP_HOST = "authentication.ubc.ca"
DUO_HOST = "duosecurity.com"

# The candidate lists the module currently ships. Discovery's job is to replace
# each with the single selector that actually matched.
CANDIDATES = {
    "username": ["input[name='username']", "input#username", "input[type='text']"],
    "password": ["input[name='password']", "input#password", "input[type='password']"],
    "submit": [
        "button[type='submit']",
        "input[type='submit']",
        "button[name='_eventId_proceed']",
        "#cwl-login-button",
    ],
    "duo_trust": [
        "#trust-browser-button",
        "button:has-text('Yes, this is my device')",
        "button:has-text('Trust browser')",
    ],
}

PROBE_CANDIDATES = [
    "https://canvas.ubc.ca/api/v1/users/self",
    "https://canvas.ubc.ca/api/v1/users/self/profile",
    "https://canvas.ubc.ca/api/v1/courses",
]


async def capture(page, tag: str, log: list) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{tag}.html").write_text(await page.content())
    try:
        await page.screenshot(path=str(OUT / f"{tag}.png"), full_page=True)
    except Exception:
        pass
    log.append({"tag": tag, "url": page.url, "title": await page.title()})
    print(f"  [{tag}] {page.url}")


async def selector_census(page, group: str) -> list:
    """How many elements each candidate matches, and whether it is visible.

    A candidate matching more than one element is exactly the hazard that makes
    comma-joined selector lists unsafe for fill/click.
    """
    rows = []
    for sel in CANDIDATES[group]:
        try:
            count = await page.locator(sel).count()
            visible = await page.locator(sel).first.is_visible() if count else False
        except Exception as exc:
            count, visible = -1, f"error: {exc}"
        rows.append({"selector": sel, "matches": count, "first_visible": visible})
        print(f"    {sel:45s} matches={count} visible={visible}")
    return rows


def cookie_inventory(cookies: list) -> list:
    """Names, domains and expiries only. Never values."""
    out = []
    for c in cookies:
        exp = c.get("expires", -1)
        out.append({
            "name": c["name"],
            "domain": c["domain"],
            "expires_epoch": exp,
            "expires_iso": (
                datetime.fromtimestamp(exp, tz=UTC).isoformat() if exp and exp > 0 else None
            ),
            "session_cookie": not exp or exp <= 0,
        })
    return out


async def probe(ctx, url: str, *, authenticated: bool) -> dict:
    """Fetch a candidate probe URL without following redirects."""
    try:
        r = await ctx.request.get(url, max_redirects=0)
        body = (await r.text())[:400]
        return {
            "url": url,
            "authenticated": authenticated,
            "status": r.status,
            "location": r.headers.get("location"),
            "content_type": r.headers.get("content-type"),
            "looks_like_html": body.lstrip()[:1].lower() == "<",
            "body_prefix": body,
        }
    except Exception as exc:
        return {"url": url, "authenticated": authenticated, "error": str(exc)}


async def main() -> None:
    print(__doc__.split("Output:")[0])
    username = input("CWL username: ").strip()
    password = getpass.getpass("CWL password (hidden, never stored): ")

    log: list = []
    findings: dict = {"captured_at": datetime.now(UTC).isoformat()}

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )

        # --- Unauthenticated probes first, in a clean context. This is the
        # question the module most needs answered: does an unauthenticated
        # request 401/302, or does it 200 with an HTML login page?
        print("\n0. Probing candidate endpoints WITHOUT a session...")
        anon = await browser.new_context()
        findings["probes_unauthenticated"] = [
            await probe(anon, u, authenticated=False) for u in PROBE_CANDIDATES
        ]
        for r in findings["probes_unauthenticated"]:
            print(f"   {r.get('status', 'ERR')}  html={r.get('looks_like_html')}  {r['url']}")
        await anon.close()

        ctx = await browser.new_context(viewport={"width": 1400, "height": 900})
        page = await ctx.new_page()

        print("\n1. Navigating to the Canvas entry point...")
        await page.goto(ENTRY, wait_until="domcontentloaded")
        await asyncio.sleep(2)
        await capture(page, "01_entry", log)
        findings["entry_landed_on_idp"] = IDP_HOST in page.url

        print("\n2. Census of username-field candidates on this page:")
        census_first = await selector_census(page, "username")
        if not any(r["matches"] for r in census_first):
            print("\n   No username field here — this is an interstitial page.")
            print("   Click through to the CWL form in the browser window.")
            input("   Press Enter once the password form is on screen...")
            await capture(page, "02_interstitial_resolved", log)
            census_first = await selector_census(page, "username")
        findings["interstitial_before_cwl"] = len(log) > 1

        print("\n3. Selector census on the CWL form:")
        findings["selectors"] = {
            "username": census_first,
            "password": await selector_census(page, "password"),
            "submit": await selector_census(page, "submit"),
        }

        print("\n4. Submitting CWL...")
        user_sel = next(r["selector"] for r in findings["selectors"]["username"] if r["matches"])
        pass_sel = next(r["selector"] for r in findings["selectors"]["password"] if r["matches"])
        subm_sel = next(r["selector"] for r in findings["selectors"]["submit"] if r["matches"])
        await page.fill(user_sel, username)
        await page.fill(pass_sel, password)
        await capture(page, "03_cwl_filled", log)
        await page.click(subm_sel)

        print("\n5. Waiting for Duo — APPROVE THE PUSH ON YOUR PHONE.")
        await asyncio.sleep(6)
        await capture(page, "04_after_cwl_submit", log)
        findings["duo_host_seen"] = DUO_HOST in page.url

        if DUO_HOST in page.url:
            print("\n6. On Duo. Waiting for the trust prompt to render...")
            print("   (an earlier version censused on a fixed timer and caught")
            print("    nothing, because the prompt only appears after you approve)")
            trust_seen = False
            deadline = asyncio.get_event_loop().time() + 180
            while asyncio.get_event_loop().time() < deadline:
                if "canvas.ubc.ca" in page.url and IDP_HOST not in page.url:
                    print("   Went straight through — no trust prompt shown.")
                    break
                for sel in CANDIDATES["duo_trust"]:
                    try:
                        if await page.locator(sel).count():
                            trust_seen = True
                            break
                    except Exception:
                        pass
                if trust_seen:
                    break
                await asyncio.sleep(1)
            if trust_seen:
                await capture(page, "04b_duo_trust_prompt", log)
                print("   Trust prompt is up. Census:")
                findings["selectors"]["duo_trust"] = await selector_census(page, "duo_trust")
                print("   Now click it in the browser window.")
            else:
                findings["selectors"]["duo_trust"] = []
        else:
            print("\n6. Never hit Duo — trust cookie may already be valid, or the")
            print("   prompt is an iframe rather than a redirect. Check 04_*.html.")
            findings["selectors"]["duo_trust"] = []

        deadline = asyncio.get_event_loop().time() + 180
        while asyncio.get_event_loop().time() < deadline:
            if "canvas.ubc.ca" in page.url and IDP_HOST not in page.url:
                break
            await asyncio.sleep(1)
        await capture(page, "05_post_duo", log)
        findings["reached_canvas"] = "canvas.ubc.ca" in page.url and IDP_HOST not in page.url

        print("\n7. Probing the same endpoints WITH the session...")
        findings["probes_authenticated"] = [
            await probe(ctx, u, authenticated=True) for u in PROBE_CANDIDATES
        ]
        for r in findings["probes_authenticated"]:
            print(f"   {r.get('status', 'ERR')}  html={r.get('looks_like_html')}  {r['url']}")

        print("\n8. Cookie inventory (names/domains/expiries only)...")
        cookies = await ctx.cookies()
        findings["cookies"] = cookie_inventory(cookies)
        idp = [c for c in findings["cookies"] if IDP_HOST in c["domain"]]
        duo = [c for c in findings["cookies"] if DUO_HOST in c["domain"]]
        print(f"   {len(findings['cookies'])} cookies; {len(idp)} on the IdP, {len(duo)} on Duo")
        for c in idp + duo:
            kind = "SESSION (dies with browser)" if c["session_cookie"] else c["expires_iso"]
            print(f"   {c['domain']:32s} {c['name']:28s} {kind}")

        findings["url_sequence"] = log
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "discovery.json").write_text(json.dumps(findings, indent=2))
        print(f"\nWrote {OUT}/discovery.json")
        print("NOTE: that file contains the first 400 bytes of AUTHENTICATED API")
        print("      responses, which include your own name and student data. It")
        print("      lives in the gitignored _dev/fixtures/. Strip those body")
        print("      prefixes before copying anything into tests/fixtures/.")
        print("Next: read it and fill in _dev/FINDINGS.md, then correct the")
        print("constants in src/ubc_mcp/auth/targets.py and cwl.py.")
        input("\nPress Enter to close the browser...")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
