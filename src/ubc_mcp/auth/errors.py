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


class LoginCancelled(UbcAuthError):
    """The user declined the elicitation or closed the login page."""


class SessionExpired(UbcAuthError):
    """A stored session failed its probe and could not be refreshed."""


class ServiceUnreachable(UbcAuthError):
    """Network failure, or the UBC service is down."""


class SignInRequired(UbcAuthError):
    """No usable session: the user must sign in from the status page.
    `never` is True when no session was ever saved (first run)."""

    def __init__(self, message: str, never: bool = False) -> None:
        super().__init__(message)
        self.never = never


class SignInInProgress(UbcAuthError):
    """Another sign-in window is already open."""
