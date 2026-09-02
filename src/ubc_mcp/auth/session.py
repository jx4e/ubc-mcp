"""The authenticated session: a Playwright storage_state, plus the two views
of it that consumers actually want — an httpx cookie jar for browserless
requests, and the Duo trust expiry."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from .targets import DUO_HOST, host_matches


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
            if host_matches(c["domain"].lstrip(".").lower(), DUO_HOST)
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
