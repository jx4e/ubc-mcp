"""HTTP access to Canvas, authenticated by the CWL session.

Read-only by construction: `get` and `paginate` are the only verbs, and no
write path exists anywhere in this package. Canvas additionally requires the
`_csrf_token` cookie echoed as an `X-CSRF-Token` header for non-GET requests,
and that machinery is deliberately absent.
"""

from typing import Any

import httpx

from ..auth.errors import ServiceUnreachable, SessionExpired
from ..auth.session import Session

DEFAULT_BASE_URL = "https://canvas.ubc.ca"
REQUEST_TIMEOUT = 20.0
PER_PAGE = 100


class CanvasClient:
    def __init__(
        self,
        session: Session,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT)
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self._base}{path}"

    async def _send(self, url: str, params: dict[str, Any]) -> httpx.Response:
        client = self._http()
        # The stored session is the single source of truth for auth. Canvas
        # sends Set-Cookie on its responses, which httpx accumulates in this
        # reused client's own jar; on the next request httpx pre-fills the
        # Cookie header from that jar, and set_cookie_header will NOT then
        # overwrite an existing header — so canvas_session, the auth cookie,
        # gets silently dropped and every call after the first 401s. Clearing
        # the jar before each request guarantees we send exactly the stored
        # session cookies, while still reusing the connection pool.
        client.cookies.clear()
        # Attach cookies via the jar rather than the deprecated per-request
        # `cookies=`; this is the same mechanism httpx itself uses internally,
        # and it applies per-domain scoping so the identity-provider and Duo
        # cookies in the same storage_state are not sent to Canvas.
        request = client.build_request("GET", url, params=params or None)
        self._session.cookies().set_cookie_header(request)
        try:
            response = await client.send(request, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise ServiceUnreachable(
                "Could not reach Canvas. Check your connection."
            ) from exc

        if response.status_code == 401:
            raise SessionExpired("The Canvas session is no longer valid.")
        if not 200 <= response.status_code < 300:
            raise ServiceUnreachable(
                f"Canvas returned {response.status_code} for {url}."
            )
        return response

    async def get(self, path: str, **params: Any) -> dict | list:
        response = await self._send(self._url(path), params)
        return response.json()

    async def paginate(
        self, path: str, *, max_pages: int = 20, **params: Any
    ) -> list[dict]:
        """Follow Canvas's Link-header pagination and return every item.

        Canvas serves 10 items per page unless asked otherwise and advertises
        more through `Link: <...>; rel="next"`. Ignoring that returns a
        plausible-looking first page, which is why this exists rather than
        callers using `get`.
        """
        params = {**params, "per_page": PER_PAGE}
        url = self._url(path)
        items: list[dict] = []

        for _ in range(max_pages):
            response = await self._send(url, params)
            page = response.json()
            if not isinstance(page, list):
                raise ServiceUnreachable(
                    f"Expected a list from {url}, got {type(page).__name__}."
                )
            items.extend(page)

            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                break
            # The next URL already carries Canvas's own query, cursor included.
            url, params = next_url, {}

        return items
