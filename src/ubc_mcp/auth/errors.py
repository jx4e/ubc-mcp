"""Exception hierarchy. Every message must be a sentence a user can act on,
and must never contain a password, cookie value, or storage_state."""


class UbcAuthError(Exception):
    """Base for every authentication failure in this package."""


class DuoNotApproved(UbcAuthError):
    """The Duo push was ignored, denied, or timed out."""


class LoginCancelled(UbcAuthError):
    """The user closed the sign-in window before finishing."""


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


class BrowserMissing(UbcAuthError):
    """The sign-in browser can't be started: no Chromium, Chrome or Edge is installed, or
    there is no display to open a window on."""
