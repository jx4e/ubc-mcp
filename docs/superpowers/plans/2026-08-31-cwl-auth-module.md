# UBC CWL Authentication Module — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `ubc_mcp.auth`, a service-agnostic CWL + Duo login module that hands any UBC service module an authenticated session, exposed through three MCP tools.

**Architecture:** A pure state machine (`cwl.py`) drives the CWL identity provider and Duo through a narrow `PageLike` protocol, so all flow logic is testable without a browser. `flow.py` wraps it with real headless Playwright, an httpx session probe, and credential rotation. Human interaction happens on one local `127.0.0.1` page, reached via MCP URL-mode elicitation, behind a `LoginSurface` seam that a hosted deployment could later replace.

**Tech Stack:** Python 3.12+, `uv`, `mcp` 2.1.1 (`MCPServer`), Playwright (async API), httpx, Starlette + uvicorn, pytest + pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-08-31-cwl-auth-design.md`

## Global Constraints

- **Python 3.12+.** `requires-python = ">=3.12"`.
- **`mcp` 2.1.1+.** In mcp 2.x, `FastMCP` was renamed — import `MCPServer` from `mcp.server.mcpserver`. The spec says "FastMCP"; that name is obsolete and `MCPServer` is correct. Verified against the installed package.
- **Playwright async API only.** `playwright.async_api`. The sync API cannot run inside the server's event loop.
- **No OS keystore.** No `keyring`, no `security` CLI, no Keychain.
- **Credentials on disk:** `~/.ubc-mcp/credentials.json`, file mode `0600`, parent directories `0700`.
- **Sessions on disk:** `~/.ubc-mcp/sessions/<user_id>/<service>.json`, file mode `0600`, parent directories `0700`.
- **Nothing sensitive reaches the model.** No tool return value, log line, or exception message may contain a password, a cookie value, or `storage_state`.
- **Headless only.** Product code launches Chromium with `headless=True` and `args=["--disable-blink-features=AutomationControlled"]`. The one exception is the discovery script in `_dev/`, which is a developer tool and never imported by the package.
- **No terminal prompts.** No `input()`, no `getpass` anywhere in `src/`.

## Verified API reference

These signatures were confirmed by introspecting `mcp` 2.1.1. Use them exactly.

```python
from mcp.server.mcpserver import MCPServer, Context

# Context methods:
await ctx.elicit_url(message: str, url: str, elicitation_id: str) -> UrlElicitationResult
await ctx.session.send_elicit_complete(elicitation_id: str) -> None
await ctx.info(data: Any) -> None
await ctx.report_progress(progress: float, total: float | None = None, message: str | None = None) -> None

# UrlElicitationResult = AcceptedUrlElicitation | DeclinedElicitation | CancelledElicitation
# Discriminate on `.action`, which is "accept" | "decline" | "cancel".
```

---

### Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `src/ubc_mcp/__init__.py`
- Create: `src/ubc_mcp/auth/__init__.py`
- Create: `tests/__init__.py`
- Create: `tests/test_scaffold.py`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: nothing.
- Produces: an importable `ubc_mcp` package and a working `pytest` invocation. Every later task depends on `uv run pytest` working.

- [ ] **Step 1: Install `uv`**

`uv` is not present on this machine. Install it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then confirm: `uv --version`. If you would rather not use `uv`, every `uv run X` command in this plan can be replaced by creating a venv (`python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`) and running `.venv/bin/X`. Pick one and stay consistent.

- [ ] **Step 2: Write `pyproject.toml`**

```toml
[project]
name = "ubc-mcp"
version = "0.1.0"
description = "Unofficial MCP servers for UBC services"
requires-python = ">=3.12"
dependencies = [
    "mcp>=2.1.1",
    "playwright>=1.40",
    "httpx>=0.27",
    "starlette>=0.37",
    "uvicorn>=0.30",
    "beautifulsoup4>=4.12",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/ubc_mcp"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
markers = [
    "live: hits real CWL and Duo; requires UBC_LIVE_TESTS=1 and a human to approve a Duo push",
]
```

- [ ] **Step 3: Create the package skeleton**

```bash
mkdir -p src/ubc_mcp/auth tests _dev
touch src/ubc_mcp/__init__.py src/ubc_mcp/auth/__init__.py tests/__init__.py
```

- [ ] **Step 4: Extend `.gitignore`**

Append these lines to the existing `.gitignore`:

```
.venv/
_dev/fixtures/
*.egg-info/
dist/
```

- [ ] **Step 5: Write the scaffold test**

Create `tests/test_scaffold.py`:

```python
def test_package_imports():
    import ubc_mcp
    import ubc_mcp.auth

    assert ubc_mcp is not None
    assert ubc_mcp.auth is not None
```

- [ ] **Step 6: Install and run**

```bash
uv sync --extra dev
uv run playwright install chromium
uv run pytest tests/test_scaffold.py -v
```

Expected: 1 passed. The `playwright install` downloads ~150MB and is needed from Task 9 onward; doing it now avoids a surprise later.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml src tests .gitignore
git commit -m "chore: scaffold ubc-mcp package with pytest and playwright"
```

---

### Task 2: Canvas login discovery

**Files:**
- Create: `_dev/discover_canvas.py`
- Create: `_dev/FINDINGS.md`
- Create: `tests/fixtures/` (sanitized captures)

**Interfaces:**
- Consumes: nothing.
- Produces: `_dev/FINDINGS.md` containing the concrete values Tasks 3 and 8 depend on — the URL sequence, CWL form selectors, the Duo trust-button selector, the authenticated success marker, and a working `session_probe` URL with its unauthenticated response.

> **This task needs a human.** It performs a real CWL login and you must approve a Duo push on your phone. It runs headed on purpose: this is a developer tool in `_dev/`, never imported by the package, and seeing the pages is the entire point. Jake runs this himself — do not ask him for his password; the script prompts for it in his own terminal and never writes it anywhere.

- [ ] **Step 1: Write the discovery script**

Create `_dev/discover_canvas.py`:

```python
"""Walk the Canvas CWL login once and capture what the module needs to know.

Run:  python3 _dev/discover_canvas.py
Headed on purpose. Prompts for the password; never stores it.
"""

import asyncio
import getpass
import json
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

OUT = Path(__file__).parent / "fixtures"
ENTRY = "https://canvas.ubc.ca/"


async def capture(page, tag: str, log: list) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{tag}.html").write_text(await page.content())
    await page.screenshot(path=str(OUT / f"{tag}.png"), full_page=True)
    entry = {"tag": tag, "url": page.url, "title": await page.title()}
    log.append(entry)
    print(f"  [{tag}] {page.url}")


async def main() -> None:
    username = input("CWL username: ").strip()
    password = getpass.getpass("CWL password (hidden, not stored): ")
    log: list = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx = await browser.new_context(viewport={"width": 1400, "height": 900})
        page = await ctx.new_page()

        print("\n1. Navigating to Canvas entry point...")
        await page.goto(ENTRY, wait_until="domcontentloaded")
        await asyncio.sleep(2)
        await capture(page, "01_entry", log)

        print("\n2. Looking for a CWL form (or an interstitial button)...")
        for sel in ["input[name='username']", "input#username", "input[type='text']"]:
            if await page.locator(sel).count():
                print(f"   username field found via: {sel}")
                break
        else:
            print("   NO username field — this is probably an interstitial page.")
            print("   Inspect 01_entry.html and click through manually in the window.")
            input("   Press Enter once you are on the CWL password form...")
            await capture(page, "02_interstitial_resolved", log)

        print("\n3. Filling CWL...")
        await page.fill("input[name='username'], input#username, input[type='text']", username)
        await page.fill("input[name='password'], input#password, input[type='password']", password)
        await capture(page, "03_cwl_filled", log)
        await page.click(
            "button[type='submit'], input[type='submit'], "
            "button[name='_eventId_proceed'], #cwl-login-button"
        )

        print("\n4. Waiting for Duo (APPROVE THE PUSH ON YOUR PHONE)...")
        await asyncio.sleep(5)
        await capture(page, "04_after_cwl_submit", log)

        deadline = asyncio.get_event_loop().time() + 180
        while asyncio.get_event_loop().time() < deadline:
            if "canvas.ubc.ca" in page.url and "authentication.ubc.ca" not in page.url:
                break
            await asyncio.sleep(1)
        await capture(page, "05_post_duo", log)

        print("\n5. Probing candidate authenticated endpoints...")
        probes = {}
        for url in [
            "https://canvas.ubc.ca/api/v1/users/self",
            "https://canvas.ubc.ca/api/v1/users/self/profile",
            "https://canvas.ubc.ca/api/v1/courses",
        ]:
            r = await ctx.request.get(url, max_redirects=0)
            body = (await r.text())[:200]
            probes[url] = {"status": r.status, "body_prefix": body}
            print(f"   {r.status}  {url}")

        print("\n6. Recording cookies (names and domains only — no values)...")
        cookies = await ctx.cookies()
        cookie_meta = [
            {
                "name": c["name"],
                "domain": c["domain"],
                "expires": c.get("expires"),
                "expires_iso": (
                    datetime.fromtimestamp(c["expires"]).isoformat()
                    if c.get("expires", -1) > 0
                    else None
                ),
            }
            for c in cookies
        ]

        (OUT / "discovery.json").write_text(
            json.dumps(
                {"url_sequence": log, "probes": probes, "cookies": cookie_meta},
                indent=2,
            )
        )
        print(f"\nWrote {OUT}/discovery.json")
        input("Press Enter to close the browser...")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 2: Run it**

```bash
uv run python _dev/discover_canvas.py
```

Approve the Duo push when your phone buzzes. If the script reports no username field at step 2, click through the interstitial manually in the open window, then press Enter.

- [ ] **Step 3: Write up `_dev/FINDINGS.md`**

Read `_dev/fixtures/discovery.json` and the captured HTML, and record — with actual observed values, not guesses:

1. **URL sequence** from entry to authenticated Canvas, in order. Note specifically whether `canvas.ubc.ca` hit `authentication.ubc.ca` directly or showed an interstitial first.
2. **CWL form selectors** that actually matched: username field, password field, submit button. Copy them from the HTML, do not assume the ones in the script were right.
3. **Duo**: the URL host Duo ran on, and the exact selector of the "trust this browser" button in `04_after_cwl_submit.html` or `05_post_duo.html`. Search the HTML for `trust` and for "this is my device".
4. **Success marker**: what distinguishes authenticated Canvas from the login page — the URL pattern, plus a DOM marker if the URL alone is ambiguous.
5. **`session_probe`**: which candidate returned 2xx while authenticated. Record its unauthenticated behaviour too — run `curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' <url>` with no cookies and record whether it 401s or 302s to the identity provider.
6. **Cookies**: the names and domains of the cookies on `duosecurity.com` and their expiry dates. Identify which one carries the ~30-day device trust. Also record the `authentication.ubc.ca` cookie and whether it has a real expiry or is a browser-session cookie (`expires: -1`).

- [ ] **Step 4: Commit sanitized fixtures**

```bash
mkdir -p tests/fixtures
cp _dev/fixtures/discovery.json tests/fixtures/canvas_discovery.json
```

Open `tests/fixtures/canvas_discovery.json` and **delete every cookie value and any query-string token** before committing. The file should contain URLs, statuses, cookie names, and expiry timestamps only. `_dev/fixtures/` stays gitignored.

```bash
git add _dev/discover_canvas.py _dev/FINDINGS.md tests/fixtures/canvas_discovery.json
git commit -m "docs: capture Canvas CWL login discovery findings"
```

---

### Task 3: Errors and service targets

**Files:**
- Create: `src/ubc_mcp/auth/errors.py`
- Create: `src/ubc_mcp/auth/targets.py`
- Test: `tests/test_targets.py`

**Interfaces:**
- Consumes: URL values from `_dev/FINDINGS.md` (Task 2).
- Produces:
  - `UbcAuthError`, `CredentialsRejected`, `CredentialsUnavailable`, `DuoNotApproved`, `DuoCodeVariantUnsupported`, `LoginCancelled`, `SessionExpired`, `ServiceUnreachable`
  - `ServiceTarget(name, entry_url, authenticated_host, session_probe)` with methods `is_authenticated(url)`, `is_idp(url)`, `is_duo(url)`
  - `CANVAS: ServiceTarget`, `TARGETS: dict[str, ServiceTarget]`, `get_target(name) -> ServiceTarget`

- [ ] **Step 1: Write `errors.py`**

```python
"""Exception hierarchy. Every message must be a sentence a user can act on,
and must never contain a password, cookie value, or storage_state."""


class UbcAuthError(Exception):
    """Base for every authentication failure in this package."""


class CredentialsRejected(UbcAuthError):
    """CWL refused the username/password."""


class CredentialsUnavailable(UbcAuthError):
    """A provider has no credentials to offer. Internal control flow: a
    provider chain catches this and tries the next provider."""


class DuoNotApproved(UbcAuthError):
    """The Duo push was ignored, denied, or timed out."""


class DuoCodeVariantUnsupported(UbcAuthError):
    """Duo asked for an on-screen verification code. UBC's configuration is
    push-approve only, so this is unexpected and cannot be handled headlessly."""


class LoginCancelled(UbcAuthError):
    """The user declined the elicitation or closed the login page."""


class SessionExpired(UbcAuthError):
    """A stored session failed its probe and could not be refreshed."""


class ServiceUnreachable(UbcAuthError):
    """Network failure, or the UBC service is down."""
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_targets.py`. **Before running it, replace the URLs below with the real ones from `_dev/FINDINGS.md`.** The values here are the expected shape, not verified fact.

```python
import pytest

from ubc_mcp.auth.targets import CANVAS, TARGETS, ServiceTarget, get_target


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://canvas.ubc.ca/", True),
        ("https://canvas.ubc.ca/courses/12345", True),
        ("https://canvas.ubc.ca/api/v1/users/self", True),
        ("https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO", False),
        ("https://api-abc123.duosecurity.com/frame/prompt", False),
        ("https://example.com/canvas.ubc.ca", False),
    ],
)
def test_is_authenticated(url, expected):
    assert CANVAS.is_authenticated(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO", True),
        ("https://authentication.ubc.ca/", True),
        ("https://canvas.ubc.ca/", False),
        ("https://api-abc123.duosecurity.com/frame/prompt", False),
    ],
)
def test_is_idp(url, expected):
    assert CANVAS.is_idp(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api-abc123.duosecurity.com/frame/prompt", True),
        ("https://duosecurity.com/", True),
        ("https://canvas.ubc.ca/", False),
        ("https://evil-duosecurity.com.attacker.net/", False),
    ],
)
def test_is_duo(url, expected):
    assert CANVAS.is_duo(url) is expected


def test_host_matching_is_not_substring_matching():
    """A host check must not match a lookalike domain that merely contains it."""
    target = ServiceTarget(
        name="t",
        entry_url="https://good.example/",
        authenticated_host="good.example",
        session_probe="https://good.example/probe",
    )
    assert target.is_authenticated("https://good.example.attacker.net/") is False
    assert target.is_authenticated("https://sub.good.example/x") is True


def test_get_target_known_and_unknown():
    assert get_target("canvas") is CANVAS
    assert "canvas" in TARGETS
    with pytest.raises(KeyError):
        get_target("nope")
```

- [ ] **Step 3: Run it to verify it fails**

Run: `uv run pytest tests/test_targets.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.targets'`

- [ ] **Step 4: Write `targets.py`**

Replace `entry_url` and `session_probe` with the verified values from `_dev/FINDINGS.md`.

```python
"""Per-service records. Driving CWL and Duo is identical everywhere; only
these four fields differ, so adding Workday or SSC is a new record, not new
code."""

from dataclasses import dataclass
from urllib.parse import urlsplit

IDP_HOST = "authentication.ubc.ca"
DUO_HOST = "duosecurity.com"


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _host_matches(host: str, domain: str) -> bool:
    """True when host is `domain` or a subdomain of it.

    Deliberately not a substring test: `good.example.attacker.net` contains
    `good.example` but must not match it.
    """
    return host == domain or host.endswith("." + domain)


@dataclass(frozen=True)
class ServiceTarget:
    name: str
    entry_url: str
    authenticated_host: str
    session_probe: str

    def is_idp(self, url: str) -> bool:
        return _host_matches(_host(url), IDP_HOST)

    def is_duo(self, url: str) -> bool:
        return _host_matches(_host(url), DUO_HOST)

    def is_authenticated(self, url: str) -> bool:
        """On the service's own host, and not parked on the IdP or Duo."""
        if self.is_idp(url) or self.is_duo(url):
            return False
        return _host_matches(_host(url), self.authenticated_host)


CANVAS = ServiceTarget(
    name="canvas",
    entry_url="https://canvas.ubc.ca/",
    authenticated_host="canvas.ubc.ca",
    session_probe="https://canvas.ubc.ca/api/v1/users/self",
)

TARGETS: dict[str, ServiceTarget] = {CANVAS.name: CANVAS}


def get_target(name: str) -> ServiceTarget:
    """Raises KeyError for an unknown service name."""
    return TARGETS[name]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_targets.py -v`
Expected: PASS, 15 tests.

- [ ] **Step 6: Commit**

```bash
git add src/ubc_mcp/auth/errors.py src/ubc_mcp/auth/targets.py tests/test_targets.py
git commit -m "feat: add error hierarchy and service target records"
```

---

### Task 4: Session

**Files:**
- Create: `src/ubc_mcp/auth/session.py`
- Test: `tests/test_session.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `Session(user_id, service, storage_state, created_at)` with `cookies() -> httpx.Cookies`, `duo_trust_expires_at() -> datetime | None`, `to_json() -> dict`, `Session.from_json(dict) -> Session`.

A Playwright `storage_state` looks like:

```python
{
  "cookies": [
    {"name": "canvas_session", "value": "...", "domain": "canvas.ubc.ca",
     "path": "/", "expires": 1788000000.0, "httpOnly": True,
     "secure": True, "sameSite": "Lax"}
  ],
  "origins": [],
}
```

A cookie with `expires` of `-1` is a browser-session cookie with no expiry.

- [ ] **Step 1: Write the failing test**

Create `tests/test_session.py`:

```python
from datetime import UTC, datetime, timedelta

from ubc_mcp.auth.session import Session


def _state(cookies):
    return {"cookies": cookies, "origins": []}


def _cookie(name, domain, expires=-1, value="v"):
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": "/",
        "expires": expires,
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


def _session(cookies):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state=_state(cookies),
        created_at=datetime(2026, 8, 31, tzinfo=UTC),
    )


def test_cookies_are_exposed_with_domain_and_path():
    s = _session([_cookie("canvas_session", "canvas.ubc.ca", value="abc")])
    jar = s.cookies()
    assert jar.get("canvas_session", domain="canvas.ubc.ca", path="/") == "abc"


def test_cookies_from_multiple_domains_all_present():
    s = _session([
        _cookie("canvas_session", "canvas.ubc.ca", value="a"),
        _cookie("shib_idp_session", "authentication.ubc.ca", value="b"),
    ])
    jar = s.cookies()
    assert jar.get("canvas_session", domain="canvas.ubc.ca", path="/") == "a"
    assert jar.get("shib_idp_session", domain="authentication.ubc.ca", path="/") == "b"


def test_leading_dot_domains_are_normalised():
    """Playwright emits '.example.com'; httpx wants no leading dot."""
    s = _session([_cookie("x", ".canvas.ubc.ca", value="a")])
    assert s.cookies().get("x", domain="canvas.ubc.ca", path="/") == "a"


def test_duo_trust_expiry_is_the_latest_future_duo_cookie():
    soon = (datetime.now(UTC) + timedelta(days=3)).timestamp()
    later = (datetime.now(UTC) + timedelta(days=30)).timestamp()
    s = _session([
        _cookie("a", "api-x.duosecurity.com", expires=soon),
        _cookie("b", "api-x.duosecurity.com", expires=later),
        _cookie("c", "canvas.ubc.ca", expires=later + 99999),
    ])
    got = s.duo_trust_expires_at()
    assert got is not None
    assert abs(got.timestamp() - later) < 1


def test_duo_trust_expiry_ignores_expired_and_session_cookies():
    past = (datetime.now(UTC) - timedelta(days=1)).timestamp()
    s = _session([
        _cookie("a", "api-x.duosecurity.com", expires=past),
        _cookie("b", "api-x.duosecurity.com", expires=-1),
    ])
    assert s.duo_trust_expires_at() is None


def test_duo_trust_expiry_is_none_without_duo_cookies():
    assert _session([_cookie("x", "canvas.ubc.ca")]).duo_trust_expires_at() is None


def test_json_round_trip():
    s = _session([_cookie("x", "canvas.ubc.ca", value="a")])
    back = Session.from_json(s.to_json())
    assert back == s


def test_repr_does_not_leak_cookie_values():
    s = _session([_cookie("x", "canvas.ubc.ca", value="SUPERSECRET")])
    assert "SUPERSECRET" not in repr(s)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_session.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.session'`

- [ ] **Step 3: Write `session.py`**

```python
"""The authenticated session: a Playwright storage_state, plus the two views
of it that consumers actually want — an httpx cookie jar for browserless
requests, and the Duo trust expiry."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from .targets import DUO_HOST, _host_matches


@dataclass(frozen=True)
class Session:
    user_id: str
    service: str
    storage_state: dict = field(repr=False)  # never repr: contains cookie values
    created_at: datetime

    def cookies(self) -> httpx.Cookies:
        """The session as an httpx cookie jar, so service modules can hit JSON
        endpoints directly without launching a browser."""
        jar = httpx.Cookies()
        for c in self.storage_state.get("cookies", []):
            jar.set(
                name=c["name"],
                value=c["value"],
                domain=c["domain"].lstrip("."),
                path=c.get("path", "/"),
            )
        return jar

    def duo_trust_expires_at(self) -> datetime | None:
        """When the Duo device-trust window lapses, or None if no unexpired
        Duo cookie is present.

        Takes the latest future expiry across all duosecurity.com cookies
        rather than matching a cookie name: Duo's trust cookie name is an
        implementation detail that has changed between prompt versions, and
        the latest expiry is what actually governs whether a push is skipped.
        """
        now = datetime.now(UTC).timestamp()
        expiries = [
            c["expires"]
            for c in self.storage_state.get("cookies", [])
            if _host_matches(c["domain"].lstrip(".").lower(), DUO_HOST)
            and c.get("expires", -1) > now
        ]
        if not expiries:
            return None
        return datetime.fromtimestamp(max(expiries), tz=UTC)

    def to_json(self) -> dict:
        return {
            "user_id": self.user_id,
            "service": self.service,
            "storage_state": self.storage_state,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_json(cls, data: dict) -> "Session":
        return cls(
            user_id=data["user_id"],
            service=data["service"],
            storage_state=data["storage_state"],
            created_at=datetime.fromisoformat(data["created_at"]),
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_session.py -v`
Expected: PASS, 8 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/auth/session.py tests/test_session.py
git commit -m "feat: add Session with cookie jar and Duo trust expiry"
```

---

### Task 5: Session and credential file stores

**Files:**
- Create: `src/ubc_mcp/auth/stores.py`
- Test: `tests/test_stores.py`

**Interfaces:**
- Consumes: `Session` (Task 4), `CredentialsUnavailable` (Task 3).
- Produces:
  - `Credentials(username, password)` — `password` excluded from `repr`
  - `SessionStore` Protocol: `load(user_id, service)`, `save(session)`, `delete(user_id, service)`
  - `FileSessionStore(root: Path)`
  - `CredentialStore` Protocol: `read(user_id)`, `write(user_id, creds)`, `delete(user_id)`
  - `FileCredentialStore(root: Path)`
  - `default_root() -> Path` returning `~/.ubc-mcp`

- [ ] **Step 1: Write the failing test**

Create `tests/test_stores.py`:

```python
import json
import stat
from datetime import UTC, datetime

from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import (
    Credentials,
    FileCredentialStore,
    FileSessionStore,
    default_root,
)


def _session(user="jake", service="canvas"):
    return Session(
        user_id=user,
        service=service,
        storage_state={"cookies": [], "origins": []},
        created_at=datetime(2026, 8, 31, tzinfo=UTC),
    )


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_session_round_trip(tmp_path):
    store = FileSessionStore(tmp_path)
    s = _session()
    store.save(s)
    assert store.load("jake", "canvas") == s


def test_session_load_missing_returns_none(tmp_path):
    assert FileSessionStore(tmp_path).load("jake", "canvas") is None


def test_session_delete_is_idempotent(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session())
    store.delete("jake", "canvas")
    store.delete("jake", "canvas")
    assert store.load("jake", "canvas") is None


def test_sessions_are_isolated_per_user_and_service(tmp_path):
    store = FileSessionStore(tmp_path)
    store.save(_session("jake", "canvas"))
    store.save(_session("other", "canvas"))
    store.delete("other", "canvas")
    assert store.load("jake", "canvas") is not None


def test_session_file_is_0600_and_dirs_are_0700(tmp_path):
    store = FileSessionStore(tmp_path / "root")
    store.save(_session())
    path = tmp_path / "root" / "sessions" / "jake" / "canvas.json"
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    assert _mode(path.parent.parent) == 0o700


def test_credentials_round_trip(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "hunter2"))
    assert store.read("jake") == Credentials("jakeg", "hunter2")


def test_credentials_read_missing_returns_none(tmp_path):
    assert FileCredentialStore(tmp_path).read("jake") is None


def test_credentials_delete_removes_only_that_user(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    store.write("other", Credentials("b", "2"))
    store.delete("jake")
    assert store.read("jake") is None
    assert store.read("other") == Credentials("b", "2")


def test_credentials_file_is_0600(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    path = tmp_path / "credentials.json"
    assert _mode(path) == 0o600
    assert _mode(tmp_path) == 0o700


def test_credentials_file_survives_corruption(tmp_path):
    """A hand-edited or truncated file must not crash the server."""
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("a", "1"))
    (tmp_path / "credentials.json").write_text("{not json")
    assert store.read("jake") is None


def test_credentials_password_not_in_repr():
    assert "hunter2" not in repr(Credentials("jakeg", "hunter2"))


def test_default_root_is_under_home():
    assert default_root().name == ".ubc-mcp"
    assert default_root().parent == default_root().parent.expanduser()
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_stores.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.stores'`

- [ ] **Step 3: Write `stores.py`**

```python
"""On-disk persistence. Everything here takes a root path so tests never
touch the real home directory, and nothing here knows about MCP.

Credentials are stored as plaintext under 0600. This is a deliberate,
documented choice — see the "Credential storage" section of the design spec.
Do not add encryption here: with no OS keystore the key would live beside the
ciphertext, which would mislead users rather than protect them.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .session import Session

DIR_MODE = 0o700
FILE_MODE = 0o600


def default_root() -> Path:
    return Path.home() / ".ubc-mcp"


@dataclass(frozen=True)
class Credentials:
    username: str
    password: str = field(repr=False)


def _mkdir_private(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, DIR_MODE)
    for parent in path.parents:
        if parent.name == ".ubc-mcp" or parent == path:
            os.chmod(parent, DIR_MODE)


def _write_private(path: Path, payload: dict) -> None:
    """Write 0600 without ever leaving a world-readable window: create the
    file with restrictive permissions, then write into it."""
    _mkdir_private(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "w") as fh:
        json.dump(payload, fh)
    os.chmod(path, FILE_MODE)


class SessionStore(Protocol):
    def load(self, user_id: str, service: str) -> Session | None: ...
    def save(self, session: Session) -> None: ...
    def delete(self, user_id: str, service: str) -> None: ...


class FileSessionStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    def _path(self, user_id: str, service: str) -> Path:
        return self.root / "sessions" / user_id / f"{service}.json"

    def load(self, user_id: str, service: str) -> Session | None:
        path = self._path(user_id, service)
        if not path.exists():
            return None
        try:
            return Session.from_json(json.loads(path.read_text()))
        except (json.JSONDecodeError, KeyError, ValueError):
            return None

    def save(self, session: Session) -> None:
        _write_private(self._path(session.user_id, session.service), session.to_json())

    def delete(self, user_id: str, service: str) -> None:
        self._path(user_id, service).unlink(missing_ok=True)


class CredentialStore(Protocol):
    def read(self, user_id: str) -> Credentials | None: ...
    def write(self, user_id: str, creds: Credentials) -> None: ...
    def delete(self, user_id: str) -> None: ...


class FileCredentialStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    @property
    def path(self) -> Path:
        return self.root / "credentials.json"

    def _all(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text())
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def read(self, user_id: str) -> Credentials | None:
        entry = self._all().get(user_id)
        if not isinstance(entry, dict):
            return None
        try:
            return Credentials(entry["username"], entry["password"])
        except KeyError:
            return None

    def write(self, user_id: str, creds: Credentials) -> None:
        data = self._all()
        data[user_id] = {"username": creds.username, "password": creds.password}
        _write_private(self.path, data)

    def delete(self, user_id: str) -> None:
        data = self._all()
        if data.pop(user_id, None) is not None:
            _write_private(self.path, data)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_stores.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/auth/stores.py tests/test_stores.py
git commit -m "feat: add 0600 file stores for sessions and credentials"
```

---

### Task 6: Credential providers

**Files:**
- Create: `src/ubc_mcp/auth/providers.py`
- Test: `tests/test_providers.py`

**Interfaces:**
- Consumes: `Credentials`, `FileCredentialStore` (Task 5); `CredentialsUnavailable`, `LoginCancelled` (Task 3).
- Produces:
  - `CredentialProvider` Protocol: `async provide(user_id, reason) -> Credentials`, `async forget(user_id) -> None`
  - `EnvCredentialProvider()`, `FileCredentialProvider(store, surface)`, `PromptCredentialProvider(surface)`, `ChainCredentialProvider(providers)`
  - `LoginSurface` / `LoginHandle` Protocols (defined here; implemented in Task 7)

> **Deviation from the spec, deliberate:** the spec's file list puts providers in `stores.py`. They are split out because providers depend on `LoginSurface` while stores must not — keeping `stores.py` free of that dependency is what lets Task 5's tests run with no async machinery at all.

- [ ] **Step 1: Write the failing test**

Create `tests/test_providers.py`:

```python
import pytest

from ubc_mcp.auth.errors import CredentialsUnavailable
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
    PromptCredentialProvider,
)
from ubc_mcp.auth.stores import Credentials, FileCredentialStore


class FakeHandle:
    def __init__(self, creds):
        self._creds = creds
        self.statuses = []
        self.finished = None

    async def await_credentials(self):
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"


class FakeSurface:
    def __init__(self, creds):
        self._creds = creds
        self.opened = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        return FakeHandle(self._creds)


async def test_env_provider_reads_env(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    got = await EnvCredentialProvider().provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")


async def test_env_provider_unavailable_when_unset(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login")


async def test_env_provider_unavailable_when_only_username_set(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    with pytest.raises(CredentialsUnavailable):
        await EnvCredentialProvider().provide("jake", "login")


async def test_env_provider_forget_is_a_noop(monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "jakeg")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "hunter2")
    p = EnvCredentialProvider()
    await p.forget("jake")
    assert await p.provide("jake", "login") == Credentials("jakeg", "hunter2")


async def test_file_provider_returns_stored_without_opening_surface(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "hunter2"))
    surface = FakeSurface(Credentials("x", "y"))
    got = await FileCredentialProvider(store, surface).provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")
    assert surface.opened == []


async def test_file_provider_prompts_and_persists_on_miss(tmp_path):
    store = FileCredentialStore(tmp_path)
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    got = await FileCredentialProvider(store, surface).provide("jake", "login")
    assert got == Credentials("jakeg", "hunter2")
    assert surface.opened == [True]
    assert store.read("jake") == Credentials("jakeg", "hunter2")


async def test_file_provider_forget_deletes_stored(tmp_path):
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("jakeg", "old"))
    provider = FileCredentialProvider(store, FakeSurface(Credentials("a", "b")))
    await provider.forget("jake")
    assert store.read("jake") is None


async def test_prompt_provider_never_persists(tmp_path):
    surface = FakeSurface(Credentials("jakeg", "hunter2"))
    provider = PromptCredentialProvider(surface)
    assert await provider.provide("jake", "login") == Credentials("jakeg", "hunter2")
    assert await provider.provide("jake", "login") == Credentials("jakeg", "hunter2")
    assert surface.opened == [True, True]
    assert not (tmp_path / "credentials.json").exists()


async def test_chain_prefers_env_over_file(tmp_path, monkeypatch):
    monkeypatch.setenv("UBC_CWL_USERNAME", "fromenv")
    monkeypatch.setenv("UBC_CWL_PASSWORD", "envpw")
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    assert await chain.provide("jake", "login") == Credentials("fromenv", "envpw")


async def test_chain_falls_through_to_file_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    assert await chain.provide("jake", "login") == Credentials("fromfile", "filepw")


async def test_chain_raises_when_every_provider_is_unavailable(monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    chain = ChainCredentialProvider([EnvCredentialProvider()])
    with pytest.raises(CredentialsUnavailable):
        await chain.provide("jake", "login")


async def test_chain_forget_forgets_every_member(tmp_path, monkeypatch):
    monkeypatch.delenv("UBC_CWL_USERNAME", raising=False)
    monkeypatch.delenv("UBC_CWL_PASSWORD", raising=False)
    store = FileCredentialStore(tmp_path)
    store.write("jake", Credentials("fromfile", "filepw"))
    chain = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(store, FakeSurface(Credentials("a", "b"))),
    ])
    await chain.forget("jake")
    assert store.read("jake") is None
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_providers.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.providers'`

- [ ] **Step 3: Write `providers.py`**

```python
"""Where credentials come from, and the LoginSurface seam they may ask.

`LoginSurface` is the only abstraction that knows human interaction happens
on a local page. A hosted deployment replaces this one protocol and nothing
else changes.
"""

import os
from typing import Protocol, Sequence

from .errors import CredentialsUnavailable
from .stores import CredentialStore, Credentials


class LoginHandle(Protocol):
    @property
    def url(self) -> str:
        """Where the human should be sent."""
        ...

    async def await_credentials(self) -> Credentials:
        """Block until the human submits the form. Raises LoginCancelled."""
        ...

    def status(self, msg: str) -> None:
        """Update what the page displays. Never pass secrets."""
        ...

    def done(self, ok: bool, msg: str) -> None:
        """Terminal state; the page stops polling."""
        ...


class LoginSurface(Protocol):
    async def open(self, *, need_password: bool) -> LoginHandle: ...


class CredentialProvider(Protocol):
    async def provide(self, user_id: str, reason: str) -> Credentials: ...
    async def forget(self, user_id: str) -> None: ...


class EnvCredentialProvider:
    """UBC_CWL_USERNAME / UBC_CWL_PASSWORD. For Cowork and CI."""

    async def provide(self, user_id: str, reason: str) -> Credentials:
        username = os.environ.get("UBC_CWL_USERNAME")
        password = os.environ.get("UBC_CWL_PASSWORD")
        if not username or not password:
            raise CredentialsUnavailable("UBC_CWL_USERNAME/UBC_CWL_PASSWORD not set")
        return Credentials(username, password)

    async def forget(self, user_id: str) -> None:
        return None  # not ours to delete


class FileCredentialProvider:
    """The default: read the 0600 file, and on a miss ask the human once and
    persist what they give us."""

    def __init__(self, store: CredentialStore, surface: LoginSurface) -> None:
        self._store = store
        self._surface = surface

    async def provide(self, user_id: str, reason: str) -> Credentials:
        stored = self._store.read(user_id)
        if stored is not None:
            return stored
        handle = await self._surface.open(need_password=True)
        creds = await handle.await_credentials()
        self._store.write(user_id, creds)
        return creds

    async def forget(self, user_id: str) -> None:
        self._store.delete(user_id)


class PromptCredentialProvider:
    """Asks every time and never persists. For users who want no file."""

    def __init__(self, surface: LoginSurface) -> None:
        self._surface = surface

    async def provide(self, user_id: str, reason: str) -> Credentials:
        handle = await self._surface.open(need_password=True)
        return await handle.await_credentials()

    async def forget(self, user_id: str) -> None:
        return None  # nothing was kept


class ChainCredentialProvider:
    """Tries each provider in order, skipping those with nothing to offer."""

    def __init__(self, providers: Sequence[CredentialProvider]) -> None:
        self._providers = list(providers)

    async def provide(self, user_id: str, reason: str) -> Credentials:
        last: CredentialsUnavailable | None = None
        for provider in self._providers:
            try:
                return await provider.provide(user_id, reason)
            except CredentialsUnavailable as exc:
                last = exc
        raise last or CredentialsUnavailable("no credential provider is configured")

    async def forget(self, user_id: str) -> None:
        for provider in self._providers:
            await provider.forget(user_id)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_providers.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/auth/providers.py tests/test_providers.py
git commit -m "feat: add credential providers with env-over-file precedence"
```

---

### Task 7: Local login page

**Files:**
- Create: `src/ubc_mcp/auth/login_ui.py`
- Test: `tests/test_login_ui.py`

**Interfaces:**
- Consumes: `LoginSurface`/`LoginHandle` Protocols, `Credentials` (Tasks 5–6), `LoginCancelled` (Task 3).
- Produces: `LocalLoginSurface(ttl_seconds=300)` implementing `LoginSurface`, whose `open()` returns a `LocalLoginHandle` with `.url`, `await_credentials()`, `status()`, `done()`, and `aclose()`.

Page contract: `GET /login/{token}` serves HTML; `POST /login/{token}/credentials` accepts the form once; `GET /login/{token}/status` returns `{"state": ..., "message": ..., "need_password": ...}` for the page to poll.

- [ ] **Step 1: Write the failing test**

Create `tests/test_login_ui.py`:

```python
import asyncio

import httpx
import pytest

from ubc_mcp.auth.errors import LoginCancelled
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.stores import Credentials


async def test_url_is_loopback_with_a_token():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        assert handle.url.startswith("http://127.0.0.1:")
        assert "/login/" in handle.url
        token = handle.url.rsplit("/", 1)[-1]
        assert len(token) >= 32
    finally:
        await handle.aclose()


async def test_page_renders_password_field_when_needed():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url)).text
        assert 'type="password"' in body
    finally:
        await handle.aclose()


async def test_page_omits_password_field_when_not_needed():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url)).text
        assert 'type="password"' not in body
    finally:
        await handle.aclose()


async def test_submitting_credentials_resolves_the_waiter():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        waiter = asyncio.create_task(handle.await_credentials())
        async with httpx.AsyncClient() as client:
            r = await client.post(
                handle.url + "/credentials",
                data={"username": "jakeg", "password": "hunter2"},
            )
        assert r.status_code == 200
        assert await asyncio.wait_for(waiter, timeout=2) == Credentials("jakeg", "hunter2")
    finally:
        await handle.aclose()


async def test_credentials_can_only_be_submitted_once():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        asyncio.create_task(handle.await_credentials())
        async with httpx.AsyncClient() as client:
            first = await client.post(
                handle.url + "/credentials",
                data={"username": "a", "password": "b"},
            )
            second = await client.post(
                handle.url + "/credentials",
                data={"username": "c", "password": "d"},
            )
        assert first.status_code == 200
        assert second.status_code == 409
    finally:
        await handle.aclose()


async def test_wrong_token_404s():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    try:
        base = handle.url.rsplit("/login/", 1)[0]
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{base}/login/not-the-real-token")
        assert r.status_code == 404
    finally:
        await handle.aclose()


async def test_expired_token_410s():
    surface = LocalLoginSurface(ttl_seconds=0)
    handle = await surface.open(need_password=True)
    try:
        await asyncio.sleep(0.05)
        async with httpx.AsyncClient() as client:
            r = await client.get(handle.url)
        assert r.status_code == 410
    finally:
        await handle.aclose()


async def test_status_endpoint_reflects_status_calls():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        handle.status("Push sent - approve on your phone")
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url + "/status")).json()
        assert body["state"] == "pending"
        assert body["message"] == "Push sent - approve on your phone"
    finally:
        await handle.aclose()


async def test_done_marks_terminal_state():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=False)
    try:
        handle.done(True, "Signed in.")
        async with httpx.AsyncClient() as client:
            body = (await client.get(handle.url + "/status")).json()
        assert body["state"] == "ok"
        assert body["message"] == "Signed in."
    finally:
        await handle.aclose()


async def test_await_credentials_raises_when_handle_closes_first():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    waiter = asyncio.create_task(handle.await_credentials())
    await asyncio.sleep(0.05)
    await handle.aclose()
    with pytest.raises(LoginCancelled):
        await asyncio.wait_for(waiter, timeout=2)


async def test_server_stops_listening_after_close():
    surface = LocalLoginSurface()
    handle = await surface.open(need_password=True)
    url = handle.url
    await handle.aclose()
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.ConnectError):
            await client.get(url)


async def test_two_handles_get_different_ports_and_tokens():
    surface = LocalLoginSurface()
    a = await surface.open(need_password=True)
    b = await surface.open(need_password=True)
    try:
        assert a.url != b.url
    finally:
        await a.aclose()
        await b.aclose()
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_login_ui.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.login_ui'`

- [ ] **Step 3: Write `login_ui.py`**

```python
"""The one thing a human ever sees.

A throwaway Starlette app on 127.0.0.1:0, reachable only at /login/<token>,
which collects the password (when needed) and then live-reports progress
through the Duo step. It shuts down as soon as the login resolves.

Access logging is off and no handler logs a form body: the POST here carries
a CWL password.
"""

import asyncio
import json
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
    <label for="p">CWL password</label>
    <input id="p" name="password" type="password" autocomplete="current-password">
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
        self._submitted = False
        self._state = "pending"
        self._message = (
            "" if need_password else "Waiting for Duo…"
        )
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None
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

    async def aclose(self) -> None:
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
        if not secrets.compare_digest(request.path_params["token"], self._token):
            return Response("Not found", status_code=404)
        if time.monotonic() > self._expires_at:
            return Response("This sign-in link has expired.", status_code=410)
        return None

    async def _page(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        return HTMLResponse(_PAGE.format(
            form_display="block" if self._need_password else "none",
            initial_message=self._message,
            base=f"/login/{self._token}",
        ))

    async def _post_credentials(self, request: Request) -> Response:
        if (bad := self._check(request)) is not None:
            return bad
        if self._submitted:
            return JSONResponse({"error": "already submitted"}, status_code=409)
        form = await request.form()
        self._submitted = True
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_login_ui.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/auth/login_ui.py tests/test_login_ui.py
git commit -m "feat: add loopback login page with token-scoped access"
```

---

### Task 8: CWL + Duo state machine

**Files:**
- Create: `src/ubc_mcp/auth/cwl.py`
- Test: `tests/test_cwl.py`

**Interfaces:**
- Consumes: `ServiceTarget` (Task 3), `Credentials` (Task 5), `LoginHandle` (Task 6), errors (Task 3).
- Produces:
  - `PageLike` Protocol
  - `USERNAME_SELECTORS`, `PASSWORD_SELECTORS`, `SUBMIT_SELECTORS`, `DUO_TRUST_SELECTORS`, `DUO_CODE_SELECTORS` (str constants)
  - `async perform_cwl_login(page, target, creds, handle=None, *, sleep=asyncio.sleep, monotonic=time.monotonic, reject_timeout=12.0, duo_timeout=180.0, poll_interval=0.5) -> None`

This is where every real decision lives. It touches no browser and no network — `page` is a protocol, and `sleep`/`monotonic` are injected so timeout tests finish instantly.

**Before writing the test, replace the selector constants with the ones recorded in `_dev/FINDINGS.md`.**

- [ ] **Step 1: Write the failing test**

Create `tests/test_cwl.py`:

```python
import pytest

from ubc_mcp.auth.cwl import perform_cwl_login
from ubc_mcp.auth.errors import (
    CredentialsRejected,
    DuoCodeVariantUnsupported,
    DuoNotApproved,
)
from ubc_mcp.auth.stores import Credentials
from ubc_mcp.auth.targets import CANVAS

CREDS = Credentials("jakeg", "hunter2")

CANVAS_URL = "https://canvas.ubc.ca/?login_success=1"
IDP_URL = "https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO"
DUO_URL = "https://api-abc123.duosecurity.com/frame/prompt"


class FakePage:
    """A scripted page. `script` maps an action to the URL it lands on;
    `url_after_polls` advances the URL as the flow polls, which is how a Duo
    approval arriving late is simulated."""

    def __init__(self, *, start_url, on_submit=None, visible=(), url_after_polls=None):
        self._url = start_url
        self._on_submit = on_submit
        self._visible = set(visible)
        self._url_after_polls = url_after_polls or {}
        self.polls = 0
        self.filled: dict[str, str] = {}
        self.clicked: list[str] = []
        self.goto_urls: list[str] = []

    @property
    def url(self) -> str:
        return self._url

    async def goto(self, url: str) -> None:
        self.goto_urls.append(url)
        self._url = url

    async def fill(self, selector: str, value: str) -> None:
        self.filled[selector] = value

    async def click(self, selector: str) -> None:
        self.clicked.append(selector)
        if self._on_submit is not None and selector not in self._visible:
            self._url = self._on_submit

    async def is_visible(self, selector: str) -> bool:
        return selector in self._visible

    def hide(self, selector: str) -> None:
        self._visible.discard(selector)

    def tick(self) -> None:
        self.polls += 1
        if self.polls in self._url_after_polls:
            self._url = self._url_after_polls[self.polls]


def make_clock(page):
    """A monotonic clock that advances one second per call and ticks the page,
    so polling loops make progress without real time passing."""
    t = {"now": 0.0}

    async def sleep(_seconds):
        page.tick()

    def monotonic():
        t["now"] += 1.0
        return t["now"]

    return sleep, monotonic


class RecordingHandle:
    def __init__(self):
        self.statuses = []
        self.finished = None

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"

    async def await_credentials(self):
        raise AssertionError("state machine must not ask for credentials")

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)


async def test_already_authenticated_on_arrival_does_nothing():
    page = FakePage(start_url=CANVAS_URL)
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic)
    assert page.filled == {}
    assert page.clicked == []


async def test_straight_through_when_duo_trust_still_valid():
    """CWL submit lands directly on Canvas: trust cookie was good, no push."""
    page = FakePage(start_url=IDP_URL, on_submit=CANVAS_URL)
    sleep, monotonic = make_clock(page)
    handle = RecordingHandle()
    await perform_cwl_login(page, CANVAS, CREDS, handle, sleep=sleep, monotonic=monotonic)
    assert page.filled  # credentials were entered
    assert not any("phone" in s.lower() for s in handle.statuses)


async def test_push_then_approval_then_trust_button():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=["#trust-browser-button"],
        url_after_polls={3: DUO_URL},
    )
    sleep, monotonic = make_clock(page)
    handle = RecordingHandle()
    await perform_cwl_login(page, CANVAS, CREDS, handle, sleep=sleep, monotonic=monotonic)
    assert "#trust-browser-button" in page.clicked
    assert any("phone" in s.lower() for s in handle.statuses)


async def test_approval_without_trust_prompt_still_succeeds():
    """Some Duo configs skip the trust prompt and go straight to the service."""
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL, url_after_polls={2: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic)
    assert "#trust-browser-button" not in page.clicked


async def test_wrong_password_rejected_fast():
    """Never leaves the IdP and the password field is still on screen."""
    page = FakePage(
        start_url=IDP_URL,
        on_submit=IDP_URL,
        visible=["input[name='password']"],
    )
    sleep, monotonic = make_clock(page)
    with pytest.raises(CredentialsRejected):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                reject_timeout=5.0)


async def test_slow_but_valid_login_is_not_reported_as_rejected():
    """Still on the IdP when the reject window closes, but no password field:
    that is a slow redirect, not a rejection."""
    page = FakePage(start_url=IDP_URL, on_submit=IDP_URL, url_after_polls={8: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                            reject_timeout=5.0)


async def test_push_never_approved_raises_duo_not_approved():
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL)
    sleep, monotonic = make_clock(page)
    with pytest.raises(DuoNotApproved):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                duo_timeout=10.0)


async def test_duo_code_variant_raises_a_specific_error():
    page = FakePage(
        start_url=IDP_URL,
        on_submit=DUO_URL,
        visible=[".verification-code"],
    )
    sleep, monotonic = make_clock(page)
    with pytest.raises(DuoCodeVariantUnsupported):
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                duo_timeout=10.0)


async def test_no_secret_appears_in_any_status_message():
    page = FakePage(start_url=IDP_URL, on_submit=DUO_URL, url_after_polls={2: CANVAS_URL})
    sleep, monotonic = make_clock(page)
    handle = RecordingHandle()
    await perform_cwl_login(page, CANVAS, CREDS, handle, sleep=sleep, monotonic=monotonic)
    joined = " ".join(handle.statuses)
    assert "hunter2" not in joined
    assert "jakeg" not in joined


async def test_credentials_rejected_message_has_no_password():
    page = FakePage(start_url=IDP_URL, on_submit=IDP_URL, visible=["input[name='password']"])
    sleep, monotonic = make_clock(page)
    with pytest.raises(CredentialsRejected) as exc:
        await perform_cwl_login(page, CANVAS, CREDS, None, sleep=sleep, monotonic=monotonic,
                                reject_timeout=5.0)
    assert "hunter2" not in str(exc.value)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_cwl.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.cwl'`

- [ ] **Step 3: Write `cwl.py`**

Replace the selector constants with the values recorded in `_dev/FINDINGS.md`.

```python
"""The CWL + Duo state machine.

Depends on a narrow PageLike protocol rather than Playwright, and takes its
clock and sleep as arguments, so every branch here is testable in
milliseconds with no browser. Task 9 supplies the real Playwright page.
"""

import asyncio
import time
from typing import Awaitable, Callable, Protocol

from .errors import CredentialsRejected, DuoCodeVariantUnsupported, DuoNotApproved
from .providers import LoginHandle
from .stores import Credentials
from .targets import ServiceTarget

# Confirm these against _dev/FINDINGS.md before trusting them.
USERNAME_SELECTORS = "input[name='username'], input#username, input[type='text']"
PASSWORD_SELECTORS = "input[name='password'], input#password, input[type='password']"
SUBMIT_SELECTORS = (
    "button[type='submit'], input[type='submit'], "
    "button[name='_eventId_proceed'], #cwl-login-button"
)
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
    handle: LoginHandle | None = None,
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
    def say(msg: str) -> None:
        if handle is not None:
            handle.status(msg)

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
        if await page.is_visible(PASSWORD_SELECTORS):
            raise CredentialsRejected(
                "CWL rejected that username or password."
            )
        # Still on the IdP but no form: a slow redirect. Fall through.

    if target.is_authenticated(page.url):
        return  # Duo trust cookie was still valid; no push was sent

    say(PUSH_SENT_MESSAGE)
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

        if (trust_sel := await _any_visible(page, DUO_TRUST_SELECTORS)) is not None:
            say("Approved. Remembering this device.")
            await page.click(trust_sel)
            return

        await sleep(poll_interval)

    raise DuoNotApproved(
        "The Duo push was not approved in time. Check your phone and try again."
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_cwl.py -v`
Expected: PASS, 10 tests.

- [ ] **Step 5: Commit**

```bash
git add src/ubc_mcp/auth/cwl.py tests/test_cwl.py
git commit -m "feat: add CWL and Duo state machine with browserless tests"
```

---

### Task 9: Session probe, browser lifecycle, and rotation

**Files:**
- Create: `src/ubc_mcp/auth/flow.py`
- Test: `tests/test_flow.py`

**Interfaces:**
- Consumes: everything from Tasks 3–8.
- Produces:
  - `async probe_session(session, target, *, client=None) -> bool`
  - `async ensure_session(user_id, target, *, sessions, credentials, surface, browser=None) -> Session`
  - `BrowserRunner` Protocol and `PlaywrightRunner` implementing it

> **Deviation from the spec, deliberate:** the spec puts `ensure_session` in `cwl.py`. It lives in `flow.py` instead so `cwl.py` stays a pure state machine with no Playwright import — which is what makes Task 8's tests browserless. Same public function, different file.

- [ ] **Step 1: Write the failing test**

Create `tests/test_flow.py`:

```python
from datetime import UTC, datetime

import httpx
import pytest

from ubc_mcp.auth.errors import CredentialsRejected
from ubc_mcp.auth.flow import ensure_session, probe_session
from ubc_mcp.auth.providers import FileCredentialProvider
from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS


def _session(user="jake"):
    return Session(
        user_id=user,
        service="canvas",
        storage_state={"cookies": [], "origins": []},
        created_at=datetime.now(UTC),
    )


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_probe_true_on_2xx():
    async with _client(lambda r: httpx.Response(200, json={"id": 1})) as c:
        assert await probe_session(_session(), CANVAS, client=c) is True


async def test_probe_false_on_redirect_to_idp():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://authentication.ubc.ca/idp"})

    async with _client(handler) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_false_on_401():
    async with _client(lambda r: httpx.Response(401)) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


async def test_probe_false_on_network_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    async with _client(handler) as c:
        assert await probe_session(_session(), CANVAS, client=c) is False


class FakeRunner:
    """Stands in for Playwright. Replays a scripted outcome and records how
    many browser launches happened."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.launches = 0
        self.seeded_states = []

    async def run(self, target, creds, handle, storage_state):
        self.launches += 1
        self.seeded_states.append(storage_state)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeHandle:
    def __init__(self, creds):
        self._creds = creds
        self.statuses = []
        self.finished = None

    @property
    def url(self):
        return "http://127.0.0.1:1/login/tok"

    async def await_credentials(self):
        return self._creds

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    async def aclose(self):
        pass


class FakeSurface:
    def __init__(self, creds):
        self._creds = creds
        self.opened = []
        self.handles = []

    async def open(self, *, need_password: bool):
        self.opened.append(need_password)
        h = FakeHandle(self._creds)
        self.handles.append(h)
        return h


async def test_valid_stored_session_short_circuits(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    runner = FakeRunner([])
    monkeypatch.setattr(
        "ubc_mcp.auth.flow.probe_session",
        lambda *a, **k: _true(),
    )
    surface = FakeSurface(Credentials("a", "b"))
    got = await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(FileCredentialStore(tmp_path), surface),
        surface=surface,
        browser=runner,
    )
    assert got.user_id == "jake"
    assert runner.launches == 0
    assert surface.opened == []


async def _true():
    return True


async def _false():
    return False


async def test_expired_session_triggers_one_browser_login(tmp_path, monkeypatch):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    new_state = {"cookies": [{"name": "canvas_session", "value": "x",
                              "domain": "canvas.ubc.ca", "path": "/",
                              "expires": -1}], "origins": []}
    runner = FakeRunner([new_state])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("a", "b"))

    got = await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.launches == 1
    assert got.storage_state == new_state
    assert sessions.load("jake", "canvas").storage_state == new_state


async def test_stale_stored_password_is_forgotten_and_retried_once(tmp_path, monkeypatch):
    """The rotation path: CWL rejects a stored password, so it is deleted and
    the human is asked for a current one exactly once."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "OLD"))
    good_state = {"cookies": [], "origins": []}
    runner = FakeRunner([CredentialsRejected("nope"), good_state])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("jakeg", "NEW"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.launches == 2
    assert surface.opened == [True]          # asked exactly once
    assert creds_store.read("jake") == Credentials("jakeg", "NEW")


async def test_hand_entered_wrong_password_does_not_loop(tmp_path, monkeypatch):
    """No stored password to blame, so a rejection surfaces immediately."""
    sessions = FileSessionStore(tmp_path)
    creds_store = FileCredentialStore(tmp_path)
    runner = FakeRunner([CredentialsRejected("nope"), CredentialsRejected("nope")])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("jakeg", "WRONG"))

    with pytest.raises(CredentialsRejected):
        await ensure_session(
            "jake", CANVAS,
            sessions=sessions,
            credentials=FileCredentialProvider(creds_store, surface),
            surface=surface,
            browser=runner,
        )
    assert runner.launches <= 2


async def test_previous_storage_state_is_seeded_into_the_browser(tmp_path, monkeypatch):
    """The Duo trust cookie only survives if the old state is handed back."""
    sessions = FileSessionStore(tmp_path)
    old = _session()
    sessions.save(old)
    creds_store = FileCredentialStore(tmp_path)
    creds_store.write("jake", Credentials("jakeg", "hunter2"))
    runner = FakeRunner([{"cookies": [], "origins": []}])
    monkeypatch.setattr("ubc_mcp.auth.flow.probe_session", lambda *a, **k: _false())
    surface = FakeSurface(Credentials("a", "b"))

    await ensure_session(
        "jake", CANVAS,
        sessions=sessions,
        credentials=FileCredentialProvider(creds_store, surface),
        surface=surface,
        browser=runner,
    )
    assert runner.seeded_states == [old.storage_state]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_flow.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'ubc_mcp.auth.flow'`

- [ ] **Step 3: Write `flow.py`**

```python
"""Orchestration: probe first, browser only if needed, rotate a stale password
exactly once.

Everything that touches Playwright lives here, behind BrowserRunner, so the
state machine in cwl.py stays browserless and instantly testable.
"""

from datetime import UTC, datetime
from typing import Protocol

import httpx

from .cwl import perform_cwl_login
from .errors import CredentialsRejected, ServiceUnreachable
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
        response = await client.get(
            target.session_probe,
            cookies=session.cookies(),
            follow_redirects=False,
        )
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
        handle: LoginHandle | None,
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
        handle: LoginHandle | None,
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
                await perform_cwl_login(_PlaywrightPage(page), target, creds, handle)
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
    came_from_storage = True

    for attempt in (1, 2):
        creds = await credentials.provide(user_id, reason=f"sign in to {target.name}")
        try:
            state = await browser.run(target, creds, handle, seed)
        except CredentialsRejected:
            # A stored password that CWL refuses is assumed stale, not mistyped:
            # forget it and ask once for a current one. Without this, changing a
            # CWL password would strand the user in a rejection loop.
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
        return session

    raise CredentialsRejected("CWL rejected that username or password.")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_flow.py -v`
Expected: PASS, 9 tests.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest -v`
Expected: PASS, all tests from Tasks 1–9.

- [ ] **Step 6: Commit**

```bash
git add src/ubc_mcp/auth/flow.py tests/test_flow.py
git commit -m "feat: add session probe, browser runner, and password rotation"
```

---

### Task 10: MCP surface and server

**Files:**
- Create: `src/ubc_mcp/auth/elicit.py`
- Create: `src/ubc_mcp/server.py`
- Test: `tests/test_elicit.py`
- Test: `tests/test_server_tools.py`

**Interfaces:**
- Consumes: everything from Tasks 3–9.
- Produces:
  - `McpLoginSurface(ctx, inner)` implementing `LoginSurface`, which elicits the URL via `ctx.elicit_url` and falls back to a plain-text instruction
  - `async login(service, ctx)`, `async auth_status(ctx)`, `async logout(service, forget_password, ctx)` — the three tool bodies, written as plain async functions so they are testable without an MCP client
  - `server: MCPServer` with those three registered, and `main()` running stdio

- [ ] **Step 1: Write the failing tests**

Create `tests/test_elicit.py`:

```python
import pytest

from ubc_mcp.auth.elicit import McpLoginSurface
from ubc_mcp.auth.errors import LoginCancelled
from ubc_mcp.auth.stores import Credentials


class FakeInnerHandle:
    def __init__(self):
        self.statuses = []
        self.finished = None
        self.closed = False

    @property
    def url(self):
        return "http://127.0.0.1:5555/login/tok123"

    async def await_credentials(self):
        return Credentials("jakeg", "hunter2")

    def status(self, msg):
        self.statuses.append(msg)

    def done(self, ok, msg):
        self.finished = (ok, msg)

    async def aclose(self):
        self.closed = True


class FakeInnerSurface:
    def __init__(self):
        self.handle = FakeInnerHandle()

    async def open(self, *, need_password: bool):
        return self.handle


class Result:
    def __init__(self, action):
        self.action = action


class FakeSession:
    def __init__(self):
        self.completed = []

    async def send_elicit_complete(self, elicitation_id):
        self.completed.append(elicitation_id)


class FakeCtx:
    def __init__(self, action="accept", raises=None):
        self._action = action
        self._raises = raises
        self.elicited = []
        self.infos = []
        self.session = FakeSession()

    async def elicit_url(self, message, url, elicitation_id):
        if self._raises:
            raise self._raises
        self.elicited.append({"message": message, "url": url, "id": elicitation_id})
        return Result(self._action)

    async def info(self, data):
        self.infos.append(data)


async def test_accept_returns_a_handle_and_elicits_the_url():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    assert handle is not None
    assert ctx.elicited[0]["url"] == inner.handle.url


async def test_decline_raises_login_cancelled_and_closes_inner():
    ctx = FakeCtx("decline")
    inner = FakeInnerSurface()
    with pytest.raises(LoginCancelled):
        await McpLoginSurface(ctx, inner).open(need_password=True)
    assert inner.handle.closed is True


async def test_cancel_raises_login_cancelled():
    ctx = FakeCtx("cancel")
    with pytest.raises(LoginCancelled):
        await McpLoginSurface(ctx, FakeInnerSurface()).open(need_password=True)


async def test_unsupported_url_mode_falls_back_to_a_text_instruction():
    """A client without URL-mode elicitation must degrade, not break."""
    ctx = FakeCtx(raises=RuntimeError("url mode not supported"))
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    assert handle is not None
    assert any(inner.handle.url in str(m) for m in ctx.infos)


async def test_elicitation_message_never_contains_the_token():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    await McpLoginSurface(ctx, inner).open(need_password=True)
    assert "tok123" not in ctx.elicited[0]["message"]


async def test_send_elicit_complete_on_done():
    ctx = FakeCtx("accept")
    inner = FakeInnerSurface()
    handle = await McpLoginSurface(ctx, inner).open(need_password=True)
    handle.done(True, "Signed in.")
    await handle.aclose()
    assert ctx.session.completed  # the client was told the flow finished
```

Create `tests/test_server_tools.py`:

```python
from datetime import UTC, datetime, timedelta

import pytest

from ubc_mcp.auth.session import Session
from ubc_mcp.auth.stores import Credentials, FileCredentialStore, FileSessionStore
from ubc_mcp.server import auth_status, logout


def _duo_cookie(days):
    return {
        "name": "duo_trust",
        "value": "x",
        "domain": "api-x.duosecurity.com",
        "path": "/",
        "expires": (datetime.now(UTC) + timedelta(days=days)).timestamp(),
    }


def _session(cookies=()):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state={"cookies": list(cookies), "origins": []},
        created_at=datetime.now(UTC),
    )


async def test_auth_status_reports_never_logged_in(tmp_path):
    out = await auth_status(sessions=FileSessionStore(tmp_path))
    assert "canvas" in out
    assert "never signed in" in out.lower()


async def test_auth_status_reports_duo_trust_days(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session([_duo_cookie(12)]))
    out = await auth_status(sessions=sessions)
    assert "12 day" in out or "11 day" in out


async def test_auth_status_never_leaks_a_cookie_value(tmp_path):
    sessions = FileSessionStore(tmp_path)
    s = _session([{"name": "canvas_session", "value": "SUPERSECRET",
                   "domain": "canvas.ubc.ca", "path": "/", "expires": -1}])
    sessions.save(s)
    assert "SUPERSECRET" not in await auth_status(sessions=sessions)


async def test_logout_deletes_the_session(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    out = await logout("canvas", False, sessions=sessions, credentials=creds)
    assert sessions.load("jake", "canvas") is None
    assert "canvas" in out


async def test_logout_keeps_password_unless_asked(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    creds.write("jake", Credentials("jakeg", "hunter2"))
    await logout("canvas", False, sessions=sessions, credentials=creds)
    assert creds.read("jake") is not None


async def test_logout_forget_password_deletes_credentials(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    creds.write("jake", Credentials("jakeg", "hunter2"))
    await logout("canvas", True, sessions=sessions, credentials=creds)
    assert creds.read("jake") is None


async def test_logout_all_services(tmp_path):
    sessions = FileSessionStore(tmp_path)
    sessions.save(_session())
    creds = FileCredentialStore(tmp_path)
    await logout(None, False, sessions=sessions, credentials=creds)
    assert sessions.load("jake", "canvas") is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_elicit.py tests/test_server_tools.py -v`
Expected: FAIL — `ModuleNotFoundError` for `ubc_mcp.auth.elicit` and `ubc_mcp.server`.

- [ ] **Step 3: Write `elicit.py`**

```python
"""Bridges the local login page to the MCP client via URL-mode elicitation.

Form-mode elicitation is forbidden for secrets by the MCP spec, because form
content may be copied into the model's context. URL mode exists precisely for
this: the client opens the page out of band and cannot inspect it.
"""

import secrets

from mcp.server.mcpserver import Context

from .errors import LoginCancelled
from .login_ui import LocalLoginSurface
from .providers import LoginHandle, LoginSurface

_MESSAGE = (
    "Sign in to UBC with your CWL account. This opens a local page on your own "
    "computer; your password is never sent to the assistant."
)


class _ElicitedHandle:
    """Wraps the local handle so completing the flow notifies the client."""

    def __init__(self, inner, ctx: Context, elicitation_id: str) -> None:
        self._inner = inner
        self._ctx = ctx
        self._id = elicitation_id

    @property
    def url(self) -> str:
        return self._inner.url

    async def await_credentials(self):
        return await self._inner.await_credentials()

    def status(self, msg: str) -> None:
        self._inner.status(msg)

    def done(self, ok: bool, msg: str) -> None:
        self._inner.done(ok, msg)

    async def aclose(self) -> None:
        try:
            await self._ctx.session.send_elicit_complete(self._id)
        except Exception:
            pass  # the client may not track this elicitation; not fatal
        await self._inner.aclose()


class McpLoginSurface:
    """LoginSurface that asks the MCP client to open the local page."""

    def __init__(self, ctx: Context, inner: LoginSurface | None = None) -> None:
        self._ctx = ctx
        self._inner = inner or LocalLoginSurface()

    async def open(self, *, need_password: bool) -> LoginHandle:
        handle = await self._inner.open(need_password=need_password)
        elicitation_id = secrets.token_urlsafe(16)
        try:
            result = await self._ctx.elicit_url(
                message=_MESSAGE,
                url=handle.url,
                elicitation_id=elicitation_id,
            )
        except Exception:
            # No URL-mode elicitation on this client. Degrade to telling the
            # user where to go, rather than failing the login outright.
            await self._ctx.info(f"Open this link to sign in to UBC: {handle.url}")
            return _ElicitedHandle(handle, self._ctx, elicitation_id)

        if result.action != "accept":
            await handle.aclose()
            raise LoginCancelled("Sign-in was cancelled, so nothing was changed.")

        return _ElicitedHandle(handle, self._ctx, elicitation_id)
```

- [ ] **Step 4: Write `server.py`**

```python
"""The MCP server. Thin: every tool delegates to ubc_mcp.auth.

No tool return value may contain a password, a cookie value, or a
storage_state. The status tool below reports only names, dates, and counts.
"""

import getpass
from datetime import UTC, datetime

from mcp.server.mcpserver import Context, MCPServer

from .auth.elicit import McpLoginSurface
from .auth.errors import UbcAuthError
from .auth.flow import ensure_session
from .auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from .auth.stores import (
    CredentialStore,
    FileCredentialStore,
    FileSessionStore,
    SessionStore,
)
from .auth.targets import TARGETS, get_target

server = MCPServer(
    name="ubc",
    instructions=(
        "Unofficial access to UBC services behind CWL single sign-on. "
        "Call ubc_login before other UBC tools; it is a no-op when a valid "
        "session already exists."
    ),
)


def current_user_id() -> str:
    """Identifies the local OS user. Multi-user by construction: nothing in
    the auth package assumes a single user, so a hosted deployment supplies
    its own identity here."""
    return getpass.getuser()


def _default_sessions() -> SessionStore:
    return FileSessionStore()


def _default_credentials() -> CredentialStore:
    return FileCredentialStore()


async def login(service: str, ctx: Context) -> str:
    """Tool body, separated from registration so it is testable directly."""
    target = get_target(service)
    user_id = current_user_id()
    surface = McpLoginSurface(ctx)
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(_default_credentials(), surface),
    ])
    await ensure_session(
        user_id,
        target,
        sessions=_default_sessions(),
        credentials=credentials,
        surface=surface,
    )
    return f"Signed in to {service}."


async def auth_status(sessions: SessionStore | None = None) -> str:
    sessions = sessions or _default_sessions()
    user_id = current_user_id()
    lines = []
    for name in sorted(TARGETS):
        session = sessions.load(user_id, name)
        if session is None:
            lines.append(f"{name}: never signed in")
            continue
        expires = session.duo_trust_expires_at()
        if expires is None:
            trust = "Duo trust not established (next sign-in will send a push)"
        else:
            days = max(0, (expires - datetime.now(UTC)).days)
            trust = f"Duo trust valid for {days} day(s)"
        lines.append(f"{name}: session saved {session.created_at:%Y-%m-%d}; {trust}")
    return "\n".join(lines)


async def logout(
    service: str | None = None,
    forget_password: bool = False,
    sessions: SessionStore | None = None,
    credentials: CredentialStore | None = None,
) -> str:
    sessions = sessions or _default_sessions()
    credentials = credentials or _default_credentials()
    user_id = current_user_id()
    names = [service] if service else sorted(TARGETS)
    for name in names:
        sessions.delete(user_id, name)
    message = f"Signed out of {', '.join(names)}."
    if forget_password:
        credentials.delete(user_id)
        message += " Stored CWL password deleted."
    return message


@server.tool(name="ubc_login")
async def ubc_login(service: str = "canvas", ctx: Context = None) -> str:
    """Ensure a valid UBC session, prompting for sign-in only if needed."""
    try:
        return await login(service, ctx)
    except KeyError:
        return f"Unknown service '{service}'. Known: {', '.join(sorted(TARGETS))}."
    except UbcAuthError as exc:
        return str(exc)


@server.tool(name="ubc_auth_status")
async def ubc_auth_status() -> str:
    """Report which UBC services have a saved session and Duo trust window."""
    return await auth_status()


@server.tool(name="ubc_logout")
async def ubc_logout(service: str | None = None, forget_password: bool = False) -> str:
    """Delete saved UBC sessions, and optionally the stored CWL password."""
    return await logout(service, forget_password)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_elicit.py tests/test_server_tools.py -v`
Expected: PASS, 13 tests.

If `@server.tool` rejects the `ctx: Context = None` parameter, check how mcp 2.1.1 injects context (`uv run python -c "import inspect; from mcp.server.mcpserver import MCPServer; print(inspect.getsource(MCPServer.tool))"`) and adjust the registration only. The `login` / `auth_status` / `logout` functions and their tests stay unchanged.

- [ ] **Step 6: Add the console entry point**

Add to `pyproject.toml`:

```toml
[project.scripts]
ubc-mcp = "ubc_mcp.server:main"
```

- [ ] **Step 7: Verify the server starts and lists its tools**

```bash
uv sync --extra dev
uv run python -c "
from ubc_mcp.server import server
import asyncio
print([t.name for t in asyncio.run(server.list_tools())])
"
```

Expected: `['ubc_login', 'ubc_auth_status', 'ubc_logout']`

- [ ] **Step 8: Commit**

```bash
git add src/ubc_mcp/auth/elicit.py src/ubc_mcp/server.py tests/test_elicit.py tests/test_server_tools.py pyproject.toml
git commit -m "feat: expose ubc_login, ubc_auth_status and ubc_logout over MCP"
```

---

### Task 11: Live test and documentation

**Files:**
- Create: `tests/test_live.py`
- Create: `README.md` (replace the existing stub)
- Modify: `_dev/FINDINGS.md`

**Interfaces:**
- Consumes: everything.
- Produces: an opt-in end-to-end test, and install/config documentation.

- [ ] **Step 1: Write the live test**

Create `tests/test_live.py`:

```python
"""End-to-end against real CWL and Duo.

    UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s

Approve the Duo push on your phone when it arrives. Never runs in CI.
"""

import os

import pytest

from ubc_mcp.auth.flow import ensure_session, probe_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS

pytestmark = pytest.mark.skipif(
    os.environ.get("UBC_LIVE_TESTS") != "1",
    reason="set UBC_LIVE_TESTS=1 to run live tests",
)


@pytest.mark.live
async def test_real_canvas_login(tmp_path, capsys):
    sessions = FileSessionStore(tmp_path)
    surface = LocalLoginSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])

    with capsys.disabled():
        print("\nIf a sign-in page URL is printed below, open it.")

    session = await ensure_session(
        "livetest", CANVAS,
        sessions=sessions, credentials=credentials, surface=surface,
    )

    assert session.storage_state["cookies"], "no cookies captured"
    assert await probe_session(session, CANVAS) is True

    trust = session.duo_trust_expires_at()
    with capsys.disabled():
        print(f"Duo trust expires: {trust}")


@pytest.mark.live
async def test_second_login_reuses_the_session(tmp_path):
    """The whole point: the second call must not open a browser."""
    sessions = FileSessionStore(tmp_path)
    surface = LocalLoginSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(tmp_path), surface),
    ])
    first = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface,
    )
    second = await ensure_session(
        "livetest", CANVAS, sessions=sessions,
        credentials=credentials, surface=surface,
    )
    assert first.created_at == second.created_at  # short-circuited, not re-logged-in
```

- [ ] **Step 2: Run it**

```bash
UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s
```

Approve the Duo push. Expected: 2 passed.

If it fails, the likely cause is a selector in `cwl.py` or a URL in `targets.py` that does not match what `_dev/FINDINGS.md` recorded. Fix the constant, update the fixture-derived tests in Tasks 3 and 8 to match, and re-run.

- [ ] **Step 3: Confirm the tests skip by default**

Run: `uv run pytest -v`
Expected: every earlier test passes, and the two live tests report SKIPPED.

- [ ] **Step 4: Write `README.md`**

````markdown
# ubc-mcp

Unofficial MCP servers for UBC services. Not affiliated with or endorsed by
the University of British Columbia.

## What works today

CWL single sign-on with Duo, exposed as three MCP tools:

| Tool | What it does |
|---|---|
| `ubc_login(service="canvas")` | Ensures a valid session. Does nothing if one already exists. |
| `ubc_auth_status()` | Which services have a saved session, and the Duo trust window. |
| `ubc_logout(service=None, forget_password=False)` | Deletes saved sessions, optionally the stored password. |

Canvas is the only service wired up so far. Adding Workday or SSC means
adding a `ServiceTarget` record, not new authentication code.

## Install

```bash
git clone <this repo> && cd ubc-mcp
uv sync
uv run playwright install chromium
```

Register with Claude Code:

```bash
claude mcp add ubc -- uv --directory /absolute/path/to/ubc-mcp run ubc-mcp
```

## Signing in

Call `ubc_login`. What happens depends on what is still valid:

- **Valid session** — nothing. The tool returns immediately.
- **Expired session, CWL still valid** — a silent headless re-login.
- **CWL expired, Duo trust valid** — silent re-login with the stored password.
- **Duo trust expired** — a page opens saying to approve the push on your phone.
- **First run** — that page also asks for your CWL password.

The page is served on `127.0.0.1` on your own machine, at a single-use link
that expires in five minutes. Your password is POSTed to that local page and
never passes through the assistant, the model, or the conversation.

## Where your data lives

| Path | Contents | Mode |
|---|---|---|
| `~/.ubc-mcp/credentials.json` | CWL username and password, **plaintext** | `0600` |
| `~/.ubc-mcp/sessions/<user>/<service>.json` | Session cookies and the Duo trust cookie | `0600` |

**The password is stored in plaintext.** This is deliberate. Without an OS
keystore, a decryption key would have to sit on the same disk as the
ciphertext, so calling it encrypted would misrepresent the protection. What
this means for you: any program running as your user account can read the
file, and it is included in anything that backs up or syncs your home
directory.

If you would rather not have it on disk at all, set
`UBC_CWL_USERNAME` / `UBC_CWL_PASSWORD` in your MCP config (these take
precedence over the file), or run `ubc_logout(forget_password=True)` after
each session to delete it.

## Development

```bash
uv run pytest                                    # unit tests, no network
UBC_LIVE_TESTS=1 uv run pytest tests/test_live.py -v -s   # real CWL + Duo
```

Design: `docs/superpowers/specs/2026-08-31-cwl-auth-design.md`
Discovery notes: `_dev/FINDINGS.md`

## Scope

Read-only authentication. This project never registers for courses, never
drops them, and never submits a form on your behalf.
````

- [ ] **Step 5: Reconcile `_dev/FINDINGS.md`**

Update it with anything the live test taught you that discovery missed — a selector that needed changing, a redirect that only appears on a cold session. This file is what the next service module reads first.

- [ ] **Step 6: Commit**

```bash
git add tests/test_live.py README.md _dev/FINDINGS.md
git commit -m "test: add opt-in live CWL test and document install and storage"
```

---

## Self-Review

**Spec coverage.** Every section maps to a task:

| Spec requirement | Task |
|---|---|
| Python 3.12+, uv, Playwright, httpx | 1 |
| Step-zero discovery, fixtures in `tests/fixtures/` | 2 |
| Error hierarchy | 3 |
| `ServiceTarget`, generic/service split, Canvas record | 3 |
| `Session`, cookie jar, Duo trust expiry | 4 |
| `FileSessionStore`, `0600`/`0700` | 5 |
| Credential storage as plaintext `0600`, documented | 5, 11 |
| `CredentialProvider` with File/Env/Prompt, env precedence | 6 |
| Local page, `127.0.0.1`, single-use token, 5-min expiry, no body logging | 7 |
| Login page as the only human surface, live status | 7 |
| CWL state machine, fast rejection, Duo push + trust click | 8 |
| Duo code variant detected, not handled | 8 |
| Session probe, no redirects, 2xx only | 9 |
| Browser seeded with prior `storage_state` | 9 |
| Password rotation, at most one retry | 9 |
| URL-mode elicitation with text fallback | 10 |
| Three MCP tools, no secrets in return values | 10 |
| Four testing layers | 3–9 (1–2), 7 (3), 11 (4) |
| Nothing sensitive reaches the model | 4, 8, 10 (explicit tests) |

**Two deliberate deviations from the spec**, both noted inline where they occur:
- `ensure_session` lives in `flow.py`, not `cwl.py`, so `cwl.py` imports no Playwright and stays browserless-testable.
- Credential *providers* live in `providers.py`, not `stores.py`, so `stores.py` has no `LoginSurface` dependency.

**One spec correction**, carried in Global Constraints: the spec names `FastMCP`; mcp 2.x renamed it to `MCPServer`. Verified by introspecting the installed package, along with the exact `elicit_url` signature.

**Type consistency.** `Credentials`, `Session`, `ServiceTarget`, `LoginSurface`, `LoginHandle`, `CredentialProvider`, `SessionStore`, `CredentialStore`, `BrowserRunner`, and `PageLike` are each defined in exactly one task and used with matching signatures thereafter. `store.read/write/delete` (credentials) is deliberately distinct from `store.load/save/delete` (sessions); both spellings are used consistently.

**Known risk.** Every selector and URL in Tasks 3 and 8 is a placeholder until Task 2 runs. Task 2 is a hard prerequisite, and Tasks 3 and 8 both instruct the implementer to substitute discovered values before running their tests.
