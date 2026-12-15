"""Session probing and shared browser constants."""

import httpx

from .session import Session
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
        # Built as a request (rather than passing cookies= to client.get, which
        # httpx deprecates) so the jar's own domain matching decides which
        # cookies apply to this host, without mutating the client's cookie jar.
        request = client.build_request("GET", target.session_probe)
        session.cookies().set_cookie_header(request)
        response = await client.send(request, follow_redirects=False)
        return 200 <= response.status_code < 300
    except httpx.HTTPError:
        return False
    finally:
        if owns_client:
            await client.aclose()
