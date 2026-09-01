"""Exception hierarchy. Every message must be a sentence a user can act on,
and must never contain a password, cookie value, or storage_state."""


class UbcAuthError(Exception):
    """Base for every authentication failure in this package."""


class CredentialsRejected(UbcAuthError):
    """CWL refused the username/password."""


class CredentialsUnavailable(UbcAuthError):
    """A provider has no credentials to offer. Internal control flow: a
    provider chain catches this and tries the next provider."""


class DuoNotApproved(UbcAuthError):
    """The Duo push was ignored, denied, or timed out."""


class DuoCodeVariantUnsupported(UbcAuthError):
    """Duo asked for an on-screen verification code. UBC's configuration is
    push-approve only, so this is unexpected and cannot be handled headlessly."""


class LoginCancelled(UbcAuthError):
    """The user declined the elicitation or closed the login page."""


class SessionExpired(UbcAuthError):
    """A stored session failed its probe and could not be refreshed."""


class ServiceUnreachable(UbcAuthError):
    """Network failure, or the UBC service is down."""
