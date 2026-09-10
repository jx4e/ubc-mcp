"""Capture sanitized real Canvas responses as test fixtures.

    uv run python _dev/capture_canvas.py

Signs in (reusing a stored session if there is one), hits each endpoint the
module uses, strips anything identifying, and writes to
_dev/fixtures/canvas/. Compare these against the documentation-derived
fixtures in tests/canvas/ and correct shape.py wherever they disagree.

Never writes cookies, tokens, names, emails or free-text bodies. Sanitising
happens two ways: known-identifying keys are blanked outright (REDACT_KEYS),
and any string value that is itself a URL carrying a known access-token
query parameter (`verifier=`, `access_token=`, `session_token=`) has just
that parameter's value scrubbed — the key and the rest of the URL survive,
since fixtures exist to verify shape, not to hide which fields are URLs.
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from ubc_mcp.auth.flow import ensure_session
from ubc_mcp.auth.login_ui import LocalLoginSurface
from ubc_mcp.auth.providers import (
    ChainCredentialProvider,
    EnvCredentialProvider,
    FileCredentialProvider,
)
from ubc_mcp.auth.stores import FileCredentialStore, FileSessionStore
from ubc_mcp.auth.targets import CANVAS
from ubc_mcp.canvas.client import CanvasClient

OUT = Path(__file__).parent / "fixtures" / "canvas"

# Anything that could identify a person or authorise a request.
#
# Beyond the brief's original list, Canvas's real object graph uses a few
# alternate key names for the same kinds of values — the assignment
# `description` (an HTML instructions body, same category as `message`/
# `body`), the `display_name`/`avatar_image_url`/`pronouns` trio Canvas puts
# on nested `author` objects (e.g. an announcement's poster) instead of
# `name`/`avatar_url`, an enrollment's `invitation_email`, an assignment's
# `secure_params` (a signed JWT for LTI launches — a token in every sense
# that matters here), and `calendar`/`ics` — a Course object's calendar feed
# URL, which is unauthenticated: anyone holding it can read the course
# calendar with no session at all. These are added defensively since this
# script has never been run against a real tenant to confirm what actually
# comes back.
REDACT_KEYS = {
    "access_token", "avatar_image_url", "avatar_url", "bio", "body",
    "calendar", "computed_current_score", "computed_final_score",
    "description", "display_name", "email", "html_url", "ics",
    "integration_id", "invitation_email", "last_login", "locale",
    "login_id", "message", "name", "primary_email", "pronouns",
    "secure_params", "short_name", "sis_course_id", "sis_user_id",
    "sortable_name", "time_zone", "title", "user_name", "uuid",
}

# Query parameters that grant unauthenticated access on their own — Canvas
# file/attachment URLs carry these under ordinary, structural keys like
# `url`, which REDACT_KEYS cannot blanket-redact without destroying the
# fixture's shape. These are scrubbed by value instead (see _scrub_url).
TOKEN_QUERY_PARAMS = {"verifier", "access_token", "session_token"}


def _scrub_url(value: str) -> str:
    """Strip known access-token query parameters from a URL-shaped string.

    Only touches strings that actually parse as a URL with a scheme and one
    of TOKEN_QUERY_PARAMS present in the query — everything else, including
    ordinary text and URLs with no such parameter, passes through unchanged.
    The key and the rest of the URL survive; only the token's value is
    replaced, so a fixture reader can still see "yes, this is a URL, and it
    was scrubbed" rather than losing the field entirely.
    """
    parts = urlsplit(value)
    if not parts.scheme or not parts.query:
        return value
    query = parse_qsl(parts.query, keep_blank_values=True)
    if not any(k in TOKEN_QUERY_PARAMS for k, _ in query):
        return value
    scrubbed = [
        (k, "<redacted>") if k in TOKEN_QUERY_PARAMS else (k, v)
        for k, v in query
    ]
    return parts._replace(query=urlencode(scrubbed)).geturl()


def sanitize(value):
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if k in REDACT_KEYS and v is not None else sanitize(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, str):
        return _scrub_url(value)
    return value


class LoudSurface:
    def __init__(self):
        self._inner = LocalLoginSurface()

    async def open(self, *, need_password: bool):
        handle = await self._inner.open(need_password=need_password)
        print(f"\n>>> OPEN THIS TO SIGN IN: {handle.url}\n", file=sys.stderr, flush=True)
        return handle


async def main() -> None:
    scratch = tempfile.mkdtemp(prefix="ubc-canvas-capture-")
    surface = LoudSurface()
    credentials = ChainCredentialProvider([
        EnvCredentialProvider(),
        FileCredentialProvider(FileCredentialStore(scratch), surface),
    ])
    print("signing in...", file=sys.stderr, flush=True)
    session = await ensure_session(
        "capture", CANVAS,
        sessions=FileSessionStore(scratch),
        credentials=credentials,
        surface=surface,
    )

    client = CanvasClient(session)
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        courses = await client.paginate(
            "/api/v1/courses", **{"enrollment_state": "active", "include[]": "term"}
        )
        captures = {"courses": courses}
        print(f"{len(courses)} active courses", file=sys.stderr, flush=True)

        if courses:
            cid = courses[0]["id"]
            captures["assignments"] = await client.paginate(
                f"/api/v1/courses/{cid}/assignments", **{"include[]": "submission"}
            )
            captures["enrollments"] = await client.paginate(
                f"/api/v1/courses/{cid}/enrollments", user_id="self"
            )
            captures["modules"] = await client.paginate(
                f"/api/v1/courses/{cid}/modules", **{"include[]": "items"}
            )
            captures["announcements"] = await client.paginate(
                "/api/v1/announcements", **{"context_codes[]": [f"course_{cid}"]}
            )

        for name, payload in captures.items():
            path = OUT / f"{name}.json"
            path.write_text(json.dumps(sanitize(payload), indent=2))
            count = len(payload) if isinstance(payload, list) else 1
            print(f"wrote {path}  ({count} items)", file=sys.stderr, flush=True)
    finally:
        await client.aclose()

    print(
        "\nCompare these against the fixtures in tests/canvas/ and correct "
        "shape.py wherever Canvas disagrees with the documentation.",
        file=sys.stderr, flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
