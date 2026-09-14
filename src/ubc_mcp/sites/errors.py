"""Course-site failures. Every message is a sentence a user can act on."""


class SiteError(Exception):
    """Base for every course-site failure."""


class SiteLayoutChanged(SiteError):
    """A parser could not find the structure it was written against."""

    def __init__(self, course: str, url: str, expected: str) -> None:
        super().__init__(
            f"The {course} site's layout has changed: {expected} not found at {url}."
        )
        self.course = course
        self.url = url


class UnknownCourse(SiteError):
    """No site is registered for this course."""

    def __init__(self, text: str, known: list[str]) -> None:
        super().__init__(
            f"No course site is known for '{text}'. Known: {', '.join(known)}."
        )
