import pytest

from ubc_mcp.auth.targets import CANVAS, TARGETS, ServiceTarget, get_target


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://canvas.ubc.ca/", True),
        ("https://canvas.ubc.ca/courses/12345", True),
        ("https://canvas.ubc.ca/api/v1/users/self", True),
        ("https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO", False),
        ("https://api-abc123.duosecurity.com/frame/prompt", False),
        ("https://example.com/canvas.ubc.ca", False),
    ],
)
def test_is_authenticated(url, expected):
    assert CANVAS.is_authenticated(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://authentication.ubc.ca/idp/profile/SAML2/Redirect/SSO", True),
        ("https://authentication.ubc.ca/", True),
        ("https://canvas.ubc.ca/", False),
        ("https://api-abc123.duosecurity.com/frame/prompt", False),
    ],
)
def test_is_idp(url, expected):
    assert CANVAS.is_idp(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api-abc123.duosecurity.com/frame/prompt", True),
        ("https://duosecurity.com/", True),
        ("https://canvas.ubc.ca/", False),
        ("https://evil-duosecurity.com.attacker.net/", False),
    ],
)
def test_is_duo(url, expected):
    assert CANVAS.is_duo(url) is expected


def test_host_matching_is_not_substring_matching():
    """A host check must not match a lookalike domain that merely contains it."""
    target = ServiceTarget(
        name="t",
        entry_url="https://good.example/",
        authenticated_host="good.example",
        session_probe="https://good.example/probe",
    )
    assert target.is_authenticated("https://good.example.attacker.net/") is False
    assert target.is_authenticated("https://sub.good.example/x") is True


def test_get_target_known_and_unknown():
    assert get_target("canvas") is CANVAS
    assert "canvas" in TARGETS
    with pytest.raises(KeyError):
        get_target("nope")
