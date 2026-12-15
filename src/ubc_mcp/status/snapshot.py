"""One JSON-safe picture of "what works right now", shared by the status page
(which polls it) and the Claude tools (which print summary_text).

Canvas is the only service we probe over the network, and only when a session
is saved: with nothing saved the answer is "never" and there is nothing to
ask. Piazza hangs off Canvas, so it is only "ready" or "first_use" while
Canvas works. A probe that can't reach Canvas at all reports "unreachable",
never "expired": being offline is not a reason to sign in again. Duo trust comes from the device record, not the session, so it
survives a sign-out. Nothing here reads cookie values into the output; only
dates, states and install facts leave this module.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from ..auth.errors import ServiceUnreachable
from ..auth.flow import probe_session
from ..auth.manual import load_device
from ..auth.stores import SessionStore
from ..auth.targets import CANVAS
from .installs import Installs


def _days_left(expires: datetime | None, now: datetime) -> int | None:
    if expires is None or expires <= now:
        return None
    return max(0, (expires - now).days)


async def build_status(
    user_id: str,
    *,
    sessions: SessionStore,
    root: Path,
    installs: Callable[[], Installs],
    probe=None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict:
    current = now()
    probe = probe or probe_session
    canvas_session = sessions.load(user_id, CANVAS.name)
    if canvas_session is None:
        canvas = {"state": "never", "saved": None}
    else:
        try:
            state = "working" if await probe(canvas_session, CANVAS) else "expired"
        except ServiceUnreachable:
            state = "unreachable"  # offline or Canvas down: not an expiry
        canvas = {
            "state": state,
            "saved": canvas_session.created_at.date().isoformat(),
        }

    if canvas["state"] != "working":
        piazza = "needs_canvas"
    elif sessions.load(user_id, "piazza") is not None:
        piazza = "ready"
    else:
        piazza = "first_use"

    found = installs()
    return {
        "canvas": canvas,
        "piazza": {"state": piazza},
        "duo": {"days_left": _days_left(load_device(root).duo_trust_expires_at, current)},
        "installs": {
            "desktop": found.desktop,
            "code": found.code,
            "code_projects": list(found.code_projects),
        },
        "can_enable_user_scope": found.code == "project",
    }


def summary_text(status: dict) -> str:
    canvas = status["canvas"]
    if canvas["state"] == "working":
        canvas_line = f"working (signed in {canvas['saved']})"
    elif canvas["state"] == "expired":
        canvas_line = f"expired (signed in {canvas['saved']})"
    elif canvas["state"] == "unreachable":
        canvas_line = "can't reach Canvas right now"
    else:
        canvas_line = "not signed in"

    piazza_line = {
        "ready": "ready",
        "first_use": "signs in on first use",
        "needs_canvas": "needs Canvas sign-in",
    }[status["piazza"]["state"]]

    days = status["duo"]["days_left"]
    if days is None:
        duo_line = "will ask next time"
    else:
        duo_line = f"remembers this device for {days} more {'day' if days == 1 else 'days'}"

    installs = status["installs"]
    desktop_line = {
        "yes": "installed",
        "no": "not installed",
        "unknown": "couldn't check",
    }[installs["desktop"]]

    code = installs["code"]
    if code == "user":
        code_line = "everywhere"
    elif code == "plugin":
        code_line = "everywhere (plugin)"
    elif code == "project":
        code_line = "only in " + ", ".join(installs["code_projects"])
    elif code == "no":
        code_line = "not installed"
    else:
        code_line = "couldn't check"

    return "\n".join(
        [
            f"Canvas: {canvas_line}",
            f"Piazza: {piazza_line}",
            f"Duo: {duo_line}",
            f"Claude Desktop: {desktop_line}",
            f"Claude Code: {code_line}",
        ]
    )
