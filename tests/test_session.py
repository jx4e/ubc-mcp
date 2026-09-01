from datetime import UTC, datetime, timedelta

from ubc_mcp.auth.session import Session


def _state(cookies):
    return {"cookies": cookies, "origins": []}


def _cookie(name, domain, expires=-1, value="v"):
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": "/",
        "expires": expires,
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


def _session(cookies):
    return Session(
        user_id="jake",
        service="canvas",
        storage_state=_state(cookies),
        created_at=datetime(2026, 8, 31, tzinfo=UTC),
    )


def test_cookies_are_exposed_with_domain_and_path():
    s = _session([_cookie("canvas_session", "canvas.ubc.ca", value="abc")])
    jar = s.cookies()
    assert jar.get("canvas_session", domain="canvas.ubc.ca", path="/") == "abc"


def test_cookies_from_multiple_domains_all_present():
    s = _session([
        _cookie("canvas_session", "canvas.ubc.ca", value="a"),
        _cookie("shib_idp_session", "authentication.ubc.ca", value="b"),
    ])
    jar = s.cookies()
    assert jar.get("canvas_session", domain="canvas.ubc.ca", path="/") == "a"
    assert jar.get("shib_idp_session", domain="authentication.ubc.ca", path="/") == "b"


def test_leading_dot_domains_are_normalised():
    """Playwright emits '.example.com'; httpx wants no leading dot."""
    s = _session([_cookie("x", ".canvas.ubc.ca", value="a")])
    assert s.cookies().get("x", domain="canvas.ubc.ca", path="/") == "a"


def test_duo_trust_expiry_is_the_latest_future_duo_cookie():
    soon = (datetime.now(UTC) + timedelta(days=3)).timestamp()
    later = (datetime.now(UTC) + timedelta(days=30)).timestamp()
    s = _session([
        _cookie("a", "api-x.duosecurity.com", expires=soon),
        _cookie("b", "api-x.duosecurity.com", expires=later),
        _cookie("c", "canvas.ubc.ca", expires=later + 99999),
    ])
    got = s.duo_trust_expires_at()
    assert got is not None
    assert abs(got.timestamp() - later) < 1


def test_duo_trust_expiry_ignores_expired_and_session_cookies():
    past = (datetime.now(UTC) - timedelta(days=1)).timestamp()
    s = _session([
        _cookie("a", "api-x.duosecurity.com", expires=past),
        _cookie("b", "api-x.duosecurity.com", expires=-1),
    ])
    assert s.duo_trust_expires_at() is None


def test_duo_trust_expiry_is_none_without_duo_cookies():
    assert _session([_cookie("x", "canvas.ubc.ca")]).duo_trust_expires_at() is None


def test_json_round_trip():
    s = _session([_cookie("x", "canvas.ubc.ca", value="a")])
    back = Session.from_json(s.to_json())
    assert back == s


def test_repr_does_not_leak_cookie_values():
    s = _session([_cookie("x", "canvas.ubc.ca", value="SUPERSECRET")])
    assert "SUPERSECRET" not in repr(s)
