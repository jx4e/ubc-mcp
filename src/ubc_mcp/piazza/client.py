"""Calls to Piazza's internal JSON API, authenticated by a Piazza session.

Every Piazza call is a POST to one endpoint, reads included, so the Canvas
client's guarantee ("no POST path exists") cannot hold here. Read-only is
enforced by allowlist instead: `call` refuses any method not in
READ_METHODS, and sign-in's `user.lti_login` lives in launch.py.
"""

from typing import Any

import httpx

from ..auth.errors import ServiceUnreachable, SessionExpired
from ..auth.session import Session
from .errors import PiazzaError

API_URL = "https://piazza.com/logic/api"
REQUEST_TIMEOUT = 20.0

READ_METHODS = frozenset({
    "user.status",
    "network.get_my_feed",
    "network.filter_feed",
    "content.get",
    "network.search",
})


def _is_auth_error(message: str) -> bool:
    lowered = message.lower()
    return "authenticate" in lowered or "log in" in lowered or "login" in lowered


class PiazzaClient:
    def __init__(self, session: Session, client: httpx.AsyncClient | None = None) -> None:
        self._session = session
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

    def _csrf(self) -> str:
        # Piazza's web app echoes its session_id cookie as the CSRF header.
        for cookie in self._session.storage_state.get("cookies", []):
            if cookie["name"] == "session_id":
                return cookie["value"]
        return ""

    async def call(self, method: str, **params: Any) -> Any:
        if method not in READ_METHODS:
            raise ValueError(f"{method} is not a read-only Piazza method.")
        client = self._http()
        # Same reasoning as CanvasClient: send exactly the stored cookies,
        # never ones the shared client picked up from an earlier response.
        client.cookies.clear()
        request = client.build_request(
            "POST", API_URL,
            params={"method": method},
            json={"method": method, "params": params},
            headers={"CSRF-Token": self._csrf()},
        )
        self._session.cookies().set_cookie_header(request)
        try:
            response = await client.send(request)
        except httpx.HTTPError as exc:
            raise ServiceUnreachable("Could not reach Piazza. Check your connection.") from exc

        if not 200 <= response.status_code < 300:
            raise ServiceUnreachable(f"Piazza returned {response.status_code} for {method}.")
        try:
            body = response.json()
        except ValueError as exc:
            raise ServiceUnreachable(f"Piazza sent a non-JSON reply to {method}.") from exc

        # Piazza reports failures in the body, with HTTP 200.
        error = body.get("error") if isinstance(body, dict) else None
        if error:
            if _is_auth_error(str(error)):
                raise SessionExpired("The Piazza session is no longer valid.")
            raise PiazzaError(f"Piazza refused {method}: {error}")
        return body.get("result") if isinstance(body, dict) else None
