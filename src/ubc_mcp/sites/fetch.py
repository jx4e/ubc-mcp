"""HTTP GET for public course pages. No cookies, no session, no browser."""

import httpx

from ..auth.errors import ServiceUnreachable

REQUEST_TIMEOUT = 15.0
USER_AGENT = "ubc-mcp course-site reader"


class SiteFetcher:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            )
        return self._client

    async def get(self, url: str) -> bytes:
        """Raw bytes, so the parser can let BeautifulSoup pick the charset."""
        try:
            response = await self._http().get(url)
        except httpx.HTTPError as exc:
            raise ServiceUnreachable(
                f"Could not fetch {url}: {exc.__class__.__name__}."
            ) from exc
        if not 200 <= response.status_code < 300:
            raise ServiceUnreachable(f"{url} returned HTTP {response.status_code}.")
        return response.content

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
