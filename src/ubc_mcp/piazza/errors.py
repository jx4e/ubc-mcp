"""Piazza failures a user can act on. Messages never carry tokens or cookies."""


class PiazzaError(Exception):
    """Piazza refused a request, or its sign-in pages changed shape."""
