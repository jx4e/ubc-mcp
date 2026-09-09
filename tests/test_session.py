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


def test_duo_trust_expiry_reads_the_browsertrust_cookie():
    """Duo sets several long-lived cookies beside the device-trust one; the
    trust window is browsertrust's, not the longest of them. Real values from
    _dev/FINDINGS.md: browsertrust ~30 days, trc/hac ~13 months."""
    trust = (datetime.now(UTC) + timedelta(days=30)).timestamp()
    much_longer = (datetime.now(UTC) + timedelta(days=400)).timestamp()
    s = _session([
        _cookie("browsertrust|DUOXN76|DAOEJJ", "api-x.duosecurity.com", expires=trust),
        _cookie("trc|DUOXN76|DAOEJJ", "api-x.duosecurity.com", expires=much_longer),
        _cookie("hac|DUOXN76|DAOEJJ", "api-x.duosecurity.com", expires=much_longer),
        _cookie("lam|DIWMG2|DUOXN76", "api-x.duosecurity.com", expires=much_longer),
    ])
    got = s.duo_trust_expires_at()
    assert got is not None
    assert abs(got.timestamp() - trust) < 1, "took a non-trust cookie's expiry"


def test_duo_trust_expiry_is_none_when_only_other_duo_cookies_are_present():
    """Duo cookies without a browsertrust means trust was never established —
    the next sign-in will send a push, however long the others live."""
    much_longer = (datetime.now(UTC) + timedelta(days=400)).timestamp()
    s = _session([
        _cookie("trc|DUOXN76|DAOEJJ", "api-x.duosecurity.com", expires=much_longer),
        _cookie("auth-sid-c", "api-x.duosecurity.com", expires=-1),
    ])
    assert s.duo_trust_expires_at() is None


def test_duo_trust_expiry_ignores_expired_and_session_cookies():
    past = (datetime.now(UTC) - timedelta(days=1)).timestamp()
    s = _session([
        _cookie("browsertrust|A|B", "api-x.duosecurity.com", expires=past),
        _cookie("browsertrust|C|D", "api-x.duosecurity.com", expires=-1),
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
