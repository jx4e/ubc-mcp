"""Session probing and shared browser constants."""

import httpx

from .errors import ServiceUnreachable
from .session import Session
from .targets import ServiceTarget

CHROMIUM_ARGS = ["--disable-blink-features=AutomationControlled"]
PROBE_TIMEOUT = 10.0


def _label(target: ServiceTarget) -> str:
    return target.name.capitalize()


async def probe_session(
    session: Session,
    target: ServiceTarget,
    *,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """True when the stored session still works, False when it doesn't.

    Follows no redirects on purpose: UBC services bounce unauthenticated
    requests to the identity provider rather than returning 401, so a 302 is
    the usual expiry signal and following it would look like success.

    Raises ServiceUnreachable when the answer is unknown (no network, or the
    service itself is failing with a 5xx): that is not an expired sign-in,
    and must not send the user off to sign in again.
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
    except httpx.TransportError:
        raise ServiceUnreachable(
            f"Can't reach {_label(target)} right now. Check your connection and try again."
        ) from None
    except httpx.HTTPError:
        return False
    finally:
        if owns_client:
            await client.aclose()
    if response.status_code >= 500:
        raise ServiceUnreachable(
            f"{_label(target)} isn't responding right now. Try again in a few minutes."
        )
    return 200 <= response.status_code < 300
