"""User-driven sign-in. Code opens a real browser window at the service's
entry URL and then stays out of the way: the user types their own password and
approves Duo themselves. We only watch for the window to land on the service,
then capture the resulting session.

The window uses a persistent profile so Duo's "remember this device" cookie
survives between sign-ins. Canvas and CWL cookies are cleared from that profile
at the start and end of every sign-in, so it only ever keeps Duo's cookies and
never silently signs the user in. No password, cookie value or storage_state
may appear in any message or log here.
"""

import asyncio
import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from .errors import LoginCancelled, ServiceUnreachable, SignInInProgress
from .flow import CHROMIUM_ARGS, probe_session
from .session import Session
from .stores import SessionStore, _mkdir_private, _write_private
from .targets import ServiceTarget

SIGN_IN_TIMEOUT: float = 600.0  # 10 minutes: enough for a slow Duo push

# Cookie domains cleared around every sign-in. Duo's are deliberately absent.
_CLEARED_DOMAINS = (
    "canvas.ubc.ca",
    ".canvas.ubc.ca",
    "authentication.ubc.ca",
    ".authentication.ubc.ca",
)


class SignInWindow(Protocol):
    async def run(self, target: ServiceTarget, profile_dir: Path, timeout: float) -> dict:
        """Open the window, wait for the user, return the storage_state.
        Raises LoginCancelled if the window is closed or times out."""
        ...


class SignInLock:
    """Cross-process lock: a file holding the owner's pid. A lock whose pid is
    no longer alive is stale and is taken over."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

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

    def held_elsewhere(self) -> bool:
        pid = self._owner()
        return pid is not None and pid != os.getpid() and self._alive(pid)

    def acquire(self) -> None:
        if self.held_elsewhere():
            raise SignInInProgress(
                "A sign-in window is already open. Finish it or close it first."
            )
        _mkdir_private(self.path.parent, self.path.parent)
        self.path.write_text(str(os.getpid()))

    def release(self) -> None:
        if self._owner() == os.getpid():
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
        return Device(datetime.fromisoformat(raw) if raw else None)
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
        save_device(root, Device(session.duo_trust_expires_at()))
        return session
    finally:
        lock.release()


class PlaywrightWindow:
    """Headed Chromium on a persistent profile. Code navigates once; after
    that only the user acts."""

    async def run(self, target: ServiceTarget, profile_dir: Path, timeout: float) -> dict:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import TimeoutError as PlaywrightTimeout
        from playwright.async_api import async_playwright

        async def clear(context) -> None:
            for domain in _CLEARED_DOMAINS:
                await context.clear_cookies(domain=domain)

        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(
                str(profile_dir), headless=False, args=CHROMIUM_ARGS, viewport=None
            )
            try:
                closed: asyncio.Future = asyncio.get_running_loop().create_future()

                def on_close(*_args) -> None:
                    if not closed.done():
                        closed.set_result(None)

                context.on("close", on_close)
                await clear(context)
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

                return await context.storage_state()
            finally:
                # Also runs on cancel/timeout, so a half-finished sign-in
                # never leaves Canvas or CWL cookies in the profile.
                try:
                    await clear(context)
                    await context.close()
                except PlaywrightError:
                    pass
