"""Per-service records. Driving CWL and Duo is identical everywhere; only
these four fields differ, so adding Workday or SSC is a new record, not new
code."""

from dataclasses import dataclass
from urllib.parse import urlsplit

IDP_HOST = "authentication.ubc.ca"
DUO_HOST = "duosecurity.com"


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def host_matches(host: str, domain: str) -> bool:
    """True when host is `domain` or a subdomain of it.

    Deliberately not a substring test: `good.example.attacker.net` contains
    `good.example` but must not match it.
    """
    domain = domain.lower()
    return host == domain or host.endswith("." + domain)


@dataclass(frozen=True)
class ServiceTarget:
    name: str
    entry_url: str
    authenticated_host: str
    session_probe: str

    def is_idp(self, url: str) -> bool:
        return host_matches(_host(url), IDP_HOST)

    def is_duo(self, url: str) -> bool:
        return host_matches(_host(url), DUO_HOST)

    def is_authenticated(self, url: str) -> bool:
        """On the service's own host, and not parked on the IdP or Duo."""
        if self.is_idp(url) or self.is_duo(url):
            return False
        return host_matches(_host(url), self.authenticated_host)


CANVAS = ServiceTarget(
    name="canvas",
    entry_url="https://canvas.ubc.ca/",
    authenticated_host="canvas.ubc.ca",
    session_probe="https://canvas.ubc.ca/api/v1/users/self",
)

TARGETS: dict[str, ServiceTarget] = {CANVAS.name: CANVAS}


def get_target(name: str) -> ServiceTarget:
    """Raises KeyError for an unknown service name."""
    return TARGETS[name]
