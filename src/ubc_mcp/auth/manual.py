"""User-driven sign-in. Code opens a real browser window at the service's
entry URL and then stays out of the way: the user types their own password and
approves Duo themselves. We only watch for the window to land on the service,
then capture the resulting session.

The window uses a persistent profile so Duo's "remember this device" cookie
survives between sign-ins. Every sign-in-chain cookie (Canvas, CWL, CWL's
SSO cookie, Instructure's login service) is cleared from that profile at the
start and end of every sign-in, so it only ever keeps Duo's cookies and
never silently signs the user in. No password, cookie value or storage_state
may appear in any message or log here.
"""

import asyncio
import json
import os
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from .errors import BrowserMissing, LoginCancelled, ServiceUnreachable, SignInInProgress
from .flow import CHROMIUM_ARGS, probe_session
from .session import Session
from .stores import FILE_MODE, SessionStore, _mkdir_private, _write_private
from .targets import ServiceTarget, host_matches

SIGN_IN_TIMEOUT: float = 600.0  # 10 minutes: enough for a slow Duo push

# Every cookie on ubc.ca or a subdomain (Canvas, CWL, and any SSO cookie CWL
# sets on .ubc.ca) is cleared around every sign-in, and so is every cookie of
# Instructure's login service: since late 2026 Canvas signs in through
# <tenant>.login.instructure.com and sets cookies on sso.canvaslms.com, and
# either could sign the user in silently next time. Duo's live on
# duosecurity.com and are deliberately kept. Playwright's clear_cookies
# matches a domain exactly, so the domains actually present are read from
# the profile; the usual ones below are always cleared too.
UBC_DOMAIN = "ubc.ca"
SIGN_IN_COOKIE_DOMAINS = (UBC_DOMAIN, "instructure.com", "canvaslms.com")
_KNOWN_DOMAINS = (
    "ubc.ca",
    ".ubc.ca",
    "canvas.ubc.ca",
    ".canvas.ubc.ca",
    "authentication.ubc.ca",
    ".authentication.ubc.ca",
)


def ubc_cookie_domains(cookies) -> list[str]:
    """The distinct cookie domains, as Playwright spells them, that belong to
    the sign-in chain: ubc.ca, instructure.com or canvaslms.com, or a
    subdomain of one. Never anything else (Duo's are kept)."""
    found: list[str] = []
    for cookie in cookies:
        domain = cookie.get("domain") or ""
        host = domain.lstrip(".").lower()
        if domain not in found and any(
            host_matches(host, family) for family in SIGN_IN_COOKIE_DOMAINS
        ):
            found.append(domain)
    return found


async def clear_ubc_cookies(context) -> None:
    """Clear every sign-in-chain cookie from a browser context, keeping Duo's."""
    domains = list(_KNOWN_DOMAINS)
    for domain in ubc_cookie_domains(await context.cookies()):
        if domain not in domains:
            domains.append(domain)
    for domain in domains:
        await context.clear_cookies(domain=domain)


class SignInWindow(Protocol):
    async def run(self, target: ServiceTarget, profile_dir: Path, timeout: float) -> dict:
        """Open the window, wait for the user, return the storage_state.
        Raises LoginCancelled if the window is closed or times out."""
        ...


# Lock paths held by this process. The pid in the file cannot tell two
# overlapping sign-ins in one process apart, so ownership is tracked here too.
_HELD_HERE: set[str] = set()

# An empty lock file is a writer caught between create and write; it only
# counts as stale once it has been empty this long.
_EMPTY_GRACE = 5.0


class SignInLock:
    """Cross-process lock: a file holding the owner's pid, created with
    O_EXCL so two processes can never both win. A lock whose pid is no longer
    alive is stale and is taken over."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._key = str(self.path.absolute())

    def _owner(self) -> int | None:
        try:
            return int(self.path.read_text().strip())
        except (OSError, ValueError):
            return None

    @staticmethod
    def _alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # exists, owned by someone else
        return True

    def _is_stale(self) -> bool:
        pid = self._owner()
        if pid is None:
            # Empty or unreadable: held, unless it has sat that way a while.
            try:
                return time.time() - self.path.stat().st_mtime > _EMPTY_GRACE
            except OSError:
                return True  # vanished: free
        if pid == os.getpid():
            # Ours but not tracked in _HELD_HERE: left by an earlier crash.
            return self._key not in _HELD_HERE
        return not self._alive(pid)

    def held_elsewhere(self) -> bool:
        pid = self._owner()
        return pid is not None and pid != os.getpid() and self._alive(pid)

    def _create(self) -> None:
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        with os.fdopen(fd, "w") as fh:
            fh.write(str(os.getpid()))

    def acquire(self) -> None:
        busy = SignInInProgress(
            "A sign-in window is already open. Finish it or close it first."
        )
        if self._key in _HELD_HERE:
            raise busy
        _mkdir_private(self.path.parent, self.path.parent)
        try:
            self._create()
        except FileExistsError:
            if not self._is_stale():
                raise busy from None
            self.path.unlink(missing_ok=True)
            try:
                self._create()
            except FileExistsError:
                raise busy from None
        _HELD_HERE.add(self._key)

    def release(self) -> None:
        if self._key in _HELD_HERE:
            _HELD_HERE.discard(self._key)
            self.path.unlink(missing_ok=True)


@dataclass(frozen=True)
class Device:
    """What we know about this device's Duo trust, independent of any session."""

    duo_trust_expires_at: datetime | None


def _device_path(root: Path) -> Path:
    return Path(root) / "device.json"


def load_device(root: Path) -> Device:
    try:
        data = json.loads(_device_path(root).read_text())
        raw = data.get("duo_trust_expires_at")
        expires = datetime.fromisoformat(raw) if raw else None
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)  # hand-edited file: assume UTC
        return Device(expires)
    except (OSError, ValueError, AttributeError, TypeError):
        return Device(None)


def save_device(root: Path, device: Device) -> None:
    expires = device.duo_trust_expires_at
    _write_private(
        _device_path(root),
        {"duo_trust_expires_at": expires.isoformat() if expires else None},
        Path(root),
    )


def forget_device(root: Path) -> None:
    """Drop the browser profile and Duo trust record, so the next sign-in
    starts from a fresh device."""
    shutil.rmtree(Path(root) / "browser-profile", ignore_errors=True)
    _device_path(root).unlink(missing_ok=True)


async def sign_in(
    user_id: str,
    target: ServiceTarget,
    *,
    sessions: SessionStore,
    window: SignInWindow,
    root: Path,
    probe=probe_session,
    timeout: float = SIGN_IN_TIMEOUT,
) -> Session:
    """Run one user-driven sign-in and save the session. Nothing is saved
    unless the captured session passes the probe."""
    root = Path(root)
    lock = SignInLock(root / "sign-in.lock")
    lock.acquire()
    try:
        profile = root / "browser-profile"
        _mkdir_private(profile, root)
        state = await window.run(target, profile, timeout)
        session = Session(
            user_id=user_id,
            service=target.name,
            storage_state=state,
            created_at=datetime.now(UTC),
        )
        if not await probe(session, target):
            raise ServiceUnreachable(
                "Signed in, but Canvas didn't accept the session. Try again."
            )
        sessions.save(session)
        try:
            save_device(root, Device(session.duo_trust_expires_at()))
        except OSError:
            # The session is saved and works; a missing device record only
            # means the page can't say how long Duo remembers this device.
            pass
        return session
    finally:
        lock.release()


async def clear_after_close(launch, clear) -> None:
    """Best-effort: reopen the profile via `launch` and run `clear` on it. Any
    failure (e.g. the dying browser still holds the profile lock) is swallowed
    so it can never replace the sign-in's own result or exception."""
    cleaner = None
    try:
        cleaner = await launch()
        await clear(cleaner)
    except Exception:  # noqa: BLE001 - deliberately silent; nothing sensitive to log
        pass
    finally:
        if cleaner is not None:
            try:
                await cleaner.close()
            except Exception:  # noqa: BLE001
                pass


SESSION_POLL_INTERVAL = 1.0


async def await_working_session(
    capture,
    probe,
    target: ServiceTarget,
    *,
    closed: asyncio.Future,
    deadline: float,
    interval: float = SESSION_POLL_INTERVAL,
) -> dict:
    """Return the window's storage_state once it holds a session the service
    accepts.

    Reaching a Canvas URL is not proof of sign-in: Canvas's login chain passes
    through canvas.ubc.ca/login/saml and back out to Instructure's login
    service before the session works, and a state captured mid-chain 401s.
    So poll: capture, probe, and keep waiting (the user may still be on the
    way) until the probe passes, the window closes, or the deadline passes.
    """
    while True:
        if closed.done():
            raise LoginCancelled("Sign-in cancelled.")
        if time.monotonic() > deadline:
            raise LoginCancelled("Sign-in timed out after 10 minutes.")
        state = await capture()
        session = Session(
            user_id="", service=target.name, storage_state=state,
            created_at=datetime.now(UTC),
        )
        if await probe(session, target):
            return state
        await asyncio.sleep(interval)


BROWSER_NOT_INSTALLED ="The sign-in browser isn't installed. Reinstall ubc-mcp, then try again."
NO_DISPLAY = "Couldn't open a browser window on this computer."

_NO_DISPLAY_MARKERS = ("xserver", "x server", "$display", "cannot open display")


def launch_error(message: str) -> BrowserMissing | None:
    """Map Playwright's launch failure text to a message a student can act on.
    None for anything we don't recognise (the caller re-raises it). The raw
    text is never shown: it carries local paths and terminal commands."""
    lowered = message.lower()
    if "executable doesn't exist" in lowered:
        return BrowserMissing(BROWSER_NOT_INSTALLED)
    if any(marker in lowered for marker in _NO_DISPLAY_MARKERS):
        return BrowserMissing(NO_DISPLAY)
    return None


class PlaywrightWindow:
    """Headed Chromium on a persistent profile. Code navigates once; after
    that only the user acts."""

    async def run(self, target: ServiceTarget, profile_dir: Path, timeout: float) -> dict:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeout
        from playwright.async_api import async_playwright

        deadline = time.monotonic() + timeout
        async with async_playwright() as p:
            try:
                context = await p.chromium.launch_persistent_context(
                    str(profile_dir), headless=False, args=CHROMIUM_ARGS, viewport=None
                )
            except PlaywrightError as exc:
                mapped = launch_error(str(exc))
                if mapped is None:
                    raise
                raise mapped from None
            closed: asyncio.Future = asyncio.get_running_loop().create_future()
            try:
                def on_close(*_args) -> None:
                    if not closed.done():
                        closed.set_result(None)

                context.on("close", on_close)
                await clear_ubc_cookies(context)
                page = context.pages[0] if context.pages else await context.new_page()
                page.on("close", on_close)
                try:
                    await page.goto(target.entry_url)
                except PlaywrightError as exc:
                    if closed.done():
                        raise LoginCancelled("Sign-in cancelled.") from None
                    raise ServiceUnreachable(
                        f"Couldn't reach {target.name}. Check your connection and try again."
                    ) from exc

                waiter = asyncio.ensure_future(
                    page.wait_for_url(
                        lambda u: target.is_authenticated(u),
                        wait_until="load",
                        timeout=timeout * 1000,
                    )
                )
                try:
                    await asyncio.wait({waiter, closed}, return_when=asyncio.FIRST_COMPLETED)
                    if not waiter.done():
                        raise LoginCancelled("Sign-in cancelled.")
                    try:
                        waiter.result()
                    except PlaywrightTimeout:
                        raise LoginCancelled(
                            "Sign-in timed out after 10 minutes."
                        ) from None
                    except PlaywrightError:
                        raise LoginCancelled("Sign-in cancelled.") from None
                finally:
                    if not waiter.done():
                        waiter.cancel()
                        await asyncio.gather(waiter, return_exceptions=True)

                # The URL alone fires mid-chain (see await_working_session).
                try:
                    return await await_working_session(
                        context.storage_state, probe_session, target,
                        closed=closed, deadline=deadline,
                    )
                except PlaywrightError:
                    # storage_state on a context the user just closed.
                    raise LoginCancelled("Sign-in cancelled.") from None
            finally:
                # Runs on success, cancel and timeout alike, so no ubc.ca
                # cookie ever stays in the profile.
                try:
                    try:
                        await clear_ubc_cookies(context)
                    except PlaywrightError:
                        await asyncio.sleep(0)  # let a pending close event land
                        if closed.done():
                            # The user closed the window, so the context is
                            # gone. Chromium already wrote its cookies to the
                            # profile: reopen it headless just to clear them.
                            await clear_after_close(
                                lambda: p.chromium.launch_persistent_context(
                                    str(profile_dir),
                                    headless=True,
                                    args=CHROMIUM_ARGS,
                                    timeout=10_000,
                                ),
                                clear_ubc_cookies,
                            )
                finally:
                    try:
                        await context.close()
                    except PlaywrightError:
                        pass
